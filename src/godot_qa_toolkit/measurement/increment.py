"""SEE-1581 方向① — attribution 映射增量重建（探索轮；SEE-1587 行级化）。

按变更分类计算失效面并重跑最小测试集，产出带 provenance 的增量映射
产物（schema 与全量归属产物同形，另附 `increment` 块）：

- 只改测试脚本 → 重跑该脚本、整体替换其全部行事实（test→lines /
  script→lines）与派生边；
- 改生产文件 → 失效面 = 触达该文件的测试（行事实反查）∪ 静态索引直连
  消费者（gdself depth==1），重跑候选脚本并整体替换其行事实；
- 新增生产文件 / recipe_hash 失配 / 校准到期 / 重跑面过大 → 回退全脸
  （内部转调 run_measurement，provenance.mode 标注原因）；
- 删除测试脚本 → 仅删边不重跑；改名 = 旧脚本删边 + 新脚本重跑。
- 删除生产文件（SEE-1610 §SPEC-N1，`prod_removed`）→ 失效面 = 行事实
  反查触达测试 ∪ 静态直连消费者，重跑并整体替换其行事实；旧图该文件
  死边从行事实主真值 purge（派生视图单源重算自动干净）；target 面/
  文件哈希/可插桩面同步剔除；
- 两臂都不认识的删除路径（§SPEC-046c）→ `untracked_removed` 零副作用
  车道；真·归不了类的路径（§SPEC-046d）→ 计划层 A-14 错误档，具名
  fail-loud 拒绝（不静默披露后照跑、不跑任何执行器）。

SEE-1587：行事实是主真值——file/function 视图与 line→tests 反查从合并后
行事实单源重算（`_derive_views_from_line_facts`），不独立拼接。

如实边界：车道事件计数（hit_events/rates/phases/hotspots）不做增量合并，
增量产物标记 `event_counts_stale: true`（结构统计 tests/files/pairs/
function_pairs/line_pairs 由合并后的行事实精确重算）。行为耦合超出圈定面、
单脚本运行与全脸运行的状态差异，都会体现为增量 vs 全量的边差分——差异
逐边披露，不用不一致的数据冒充新鲜（`diff_artifacts` 是差分的唯一出处）。
"""

from __future__ import annotations
from ..digest import sha256_file

import json
import shutil
import sys
import time
from pathlib import Path

from .increment_runner import (
    execute_rerun_scripts,
    prepare_attr_templates,
)
from .attribution import (
    ATTRIBUTION_SCHEMA,
    _assemble_arm_state,
    _assemble_gherkin_arm_state,
    _derive_views_from_line_facts,
    _fid_by_line_from_registry,
    _gherkin_feature_of,
    _line_facts_views,
    _line_pair_counts,
    _probe_surface_lines,
    build_attribution_map,
)
from .shadowio import (
    _read_attr_merged,
    _read_registries,
)
from .orchestrator import (
    _inject_toolchain,
    make_run_uuid,
    run_measurement,
)

# SEE-1610 §SPEC-TH1 实测校准（KOL 824 文件/285 脚本 warm 副本）：增量墙钟
# ≈ 16s + 8.9s×重跑脚本数（S1 1.75%/5 脚本 → 60.5s，S2 37.5%/107 → 966s，
# S3 44.9%/128 → 1162s），暖全脸 223-227s——交叉点 ≈ 23.6 脚本（~8.3% 占比）。
# 0.5 在中位面上让增量比全脸慢 4.3-5.2 倍，故收紧到 0.05（≈14 脚本，帽内
# 增量仍 ≤ ~140s，保住 ≥38% 节省且留出噪声带余量）。
DEFAULT_RERUN_FULL_FACE_RATIO = 0.05


def _full_face_failure_cause(report: dict) -> "str | None":
    """L-A2：从失败全量重建的 report 提取**主测臂**（gut_full）的
    臂门原因——gherkin 臂 invalid 不构成全量失败（其 invalid 态在产物
    中照常披露，消费方按 §SPEC-039/015 容忍）。None = 主测臂健康。"""
    for arm in report.get("arms") or []:
        if isinstance(arm, dict) and arm.get("arm") == "gut_full" \
                and arm.get("state") not in ("valid", "disabled", None):
            return f"gut_full: {arm.get('invalid_reason')}"
    return None
# SEE-1631 §SPEC-016：gherkin 臂自身的重跑比例上限（与 gut_full 同语义的
# 经济性闸——重跑面超过基线 feature 数 × cap 时，整臂全脸回退更便宜）。
# 校准基准待 KOL 复测由 Owner 判定；初值沿用 gut 侧实测口径。
DEFAULT_GHERKIN_RERUN_FULL_FACE_RATIO = 0.05
_FWD_KEYS = ("test_to_files", "test_to_functions",
             "script_to_files", "script_to_functions")
_LINE_KEYS = ("test_to_lines", "script_to_lines")

class IncrementError(Exception):
    """增量入参/基线违例（CLI 转领域 JSON）。"""

def load_baseline(path: str | Path) -> dict:
    try:
        baseline = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise IncrementError(f"baseline load failed: {e}") from e
    if baseline.get("schema_version") != ATTRIBUTION_SCHEMA:
        raise IncrementError(
            f"baseline schema {baseline.get('schema_version')!r} != "
            f"{ATTRIBUTION_SCHEMA!r}")
    arm = (baseline.get("arms") or {}).get("gut_full")
    if not isinstance(arm, dict) or "test_to_files" not in arm:
        raise IncrementError("baseline missing arms.gut_full edge maps")
    return baseline

def _script_name_of(identity: str) -> str:
    """测试身份 → 脚本 basename。C3-R21（D2）：真建图身份的脚本段是
    完整 res:// 路径（§SPEC-030 同名保留），合成夹具仍是裸 basename——
    失效面/rerun 匹配统一按 basename 口径，两形态在此归一。"""
    return Path(identity.split("::", 1)[0]).name

def _baseline_script_names(baseline: dict) -> set[str]:
    arm = baseline["arms"]["gut_full"]
    names = {_script_name_of(i) for i in (arm.get("test_to_files") or {})}
    names |= {Path(k).name for k in (arm.get("script_to_files") or {})}
    return names

def _fid_file_of(fid: str) -> str:
    return fid.split("::", 1)[0]

def _prod_classify_index(arm: dict) -> tuple:
    """生产文件分类索引（SEE-1610 §SPEC-N1）：file/fn 边全集。"""
    edge_files = (set(arm.get("file_to_tests") or {})
                  | set(arm.get("file_to_scripts") or {}))
    known_fids = {fid for ids in (arm.get("test_to_functions") or {}).values()
                  for fid in ids}
    known_fids |= {fid for ids in (arm.get("script_to_functions") or {})
                   .values() for fid in ids}
    return edge_files, known_fids


def _known_test_names(arm: dict, baseline: dict) -> "set[str]":
    """测试删除的 known 判定：身份全集 ∪ 基线测试面脚本名。

    SEE-1610：行事实是主真值，身份全集须并入行事实身份；C3-R8：还须认
    基线测试面（tests_face）——零归属边的测试（只 assert 自足的填充脚本）
    删除时无身份可查，此前被判 unknown 触发全量重建；因素表第 6 行要求
    按 test_removed 增量剔除。"""
    idents = set(arm.get("test_to_functions") or {}) | set(
        arm.get("script_to_functions") or {})
    idents |= set(arm.get("test_to_lines") or {})
    idents |= set(arm.get("script_to_lines") or {})
    names = {_script_name_of(i) for i in idents}
    names |= {Path(rel).name
              for rel in (baseline.get("tests_face") or {})}
    return names


def classify_changes(root: Path, changed: list[str],
                     baseline: dict) -> dict[str, list[str]]:
    """变更分类（各类返回相对 root 的路径列表）。

    - test：GUT 会当测试执行的脚本（§SPEC-052：gutconfig dirs × prefix，
      判据单源 classify）——存在且在基线=changed、存在不在基线=new、
      不在盘上且在基线=removed；`tests_face` 里 GUT 不执行的脚本
      （辅助 / mock / 探针 / CI）修改 / 新增 = `test_face_changed`
      （仅刷新绑定，零重跑）、删除 = `test_removed` 剔除（零重跑）；
    - prod：目标面内 .gd 且有基线边（file 边或 fn 边前缀）=changed，
      无基线边=new（触发全脸回退——不猜失效面），不在盘上且在基线目标
      面（file_sha256）或有边=prod_removed（SEE-1610 §SPEC-N1 +
      §SPEC-046b：无边但已登记的生产 .gd 删除同样走增量——清死边 +
      触达面重跑，可为空）；
    - content（§SPEC-046a）：非脚本生产内容——在盘且不在指纹、且属生产
      内容宇宙 = content_new（第 2 行具名全量回退）；不在盘且在指纹
      = content_removed；
    - feature（SEE-1631）：`addons/gqt_gherkin/features/*.feature` 按
      normalize stem 对基线 gherkin 臂 feature key——在基线且在盘
      =feature_changed、不在基线=feature_new、在基线不在盘=feature_removed；
    - untracked_removed（§SPEC-046c）：不在盘上、两臂都不认识（不在任何
      指纹/面）的删除路径——零副作用车道（不跑、不剔、不报错）；
    - 其余路径拒绝（unknown，fail-loud 不静默）。"""
    arm = baseline["arms"]["gut_full"]
    edge_files, known_fids = _prod_classify_index(arm)
    known_test_names = _known_test_names(arm, baseline)
    feature_keys = _baseline_gherkin_feature_keys(baseline)
    target_rels = set(baseline.get("file_sha256") or {})
    face_rels = set(baseline.get("tests_face") or {})
    content_universe = _content_universe(root)
    gut_face, gut_excluded = _gut_selection(root)
    out: dict[str, list[str]] = {"test_changed": [], "test_new": [],
                                 "test_removed": [], "test_face_changed": [],
                                 "prod_changed": [],
                                 "prod_new": [], "prod_removed": [],
                                 "content_changed": [], "content_new": [],
                                 "content_removed": [],
                                 "feature_changed": [], "feature_new": [],
                                 "feature_removed": [],
                                 "untracked_removed": [],
                                 "unknown": []}
    content_fingerprints = dict(baseline.get("production_content_sha256")
                                or {})
    for raw in changed:
        p = Path(raw)
        if not p.is_absolute():
            p = root / p
        try:
            rel = str(p.resolve().relative_to(root))
        except ValueError:
            rel = str(raw)
        verdict = _classify_one(root, raw, edge_files, known_fids,
                                known_test_names, feature_keys,
                                content_fingerprints, target_rels,
                                content_universe, face_rels,
                                _is_gut_executed(rel, gut_face, gut_excluded))
        out[verdict[0]].append(verdict[1])
    return out


def _gut_selection(root: Path) -> "tuple[dict, list[dict]]":
    """GUT 选面判据单源（§SPEC-052）：gutconfig 的 dirs / include_subdirs /
    prefix 与 tests.exclude 目录——`measurement.classify` 的同一实现
    （`discover_scope` 的测试类由它派生），不另起一份。"""
    from .classify import _gutconfig_face, tests_exclude_entries

    face = _gutconfig_face(root)
    excluded_dirs, _feats = tests_exclude_entries(root)
    return face, excluded_dirs


def _is_gut_executed(rel: str, gut_face: dict,
                     gut_excluded: "list[dict]") -> bool:
    """rel 是否 GUT 会当测试执行的脚本（§SPEC-052 测试车道成员资格）。
    未配 gutconfig（dirs 空）→ 沿用既有零配置默认判据（`tests/` 树
    `test_` 前缀；决策 9 零配置默认行为不变）。"""
    # L-R：只收 `.gd` 脚本——gut 目录下 `test_` 开头的非脚本文件
    # （如 `test_x.tscn`）不是 GUT 会执行的测试。
    if rel.rsplit(".", 1)[-1] != "gd":
        return False
    if not gut_face.get("dirs"):
        return rel.startswith("tests/") and Path(rel).name.startswith(
            gut_face.get("prefix") or "test_")
    from .classify import _classify_in_gut_dir

    return _classify_in_gut_dir(rel, gut_face, gut_excluded) == "test"


def _content_universe(root: Path) -> "set[str] | None":
    """生产内容宇宙（rel 集；§SPEC-046a 的新增归类判据）。范围规则不可
    闭合 → None（调用方按无宇宙知识处理，范围面失败由 recipe 因素具名）。"""
    from .classify import ScopeError, production_content_files

    try:
        return set(production_content_files(root))
    except ScopeError:
        return None


_FEATURES_REL_PREFIX = "addons/gqt_gherkin/features/"


def _baseline_gherkin_feature_keys(baseline: dict) -> set[str]:
    """feature 分类键集（C3-R32/I9：= `arms.gherkin` 的 feature 键 ∪
    `feature_sha256` 的键——臂不在时指纹是唯一记录，X53.a/X53.b：否则
    不可继承/无臂基线上的 feature 删除被判成不可定位变更走两臂全量，
    违反决策 20）。行事实身份前缀反推兜底（旧增量产物可能缺 feature
    视图）。"""
    from .attribution import _gherkin_feature_of

    garm = ((baseline.get("arms") or {}).get("gherkin") or {})
    keys = set(garm.get("feature_to_lines") or {})
    for ident in (garm.get("test_to_lines") or {}):
        k = _gherkin_feature_of(str(ident))
        if k:
            keys.add(k)
    keys |= set(baseline.get("feature_sha256") or {})
    return keys


def _path_lifecycle(p: Path, rel: str, raw: str, known: bool,
                    changed: str, new: str, removed: str) -> "tuple[str, str]":
    """盘上存在性与已知集合成对的通用生命周期分类（feature/test 车道
    共用）：盘上+已知=changed、盘上+未知=new、已删+已知=removed、
    其余=unknown。"""
    if p.is_file():
        return (changed if known else new), rel
    if known:
        return removed, rel
    return "unknown", raw


def _classify_one(root: Path, raw: str, edge_files: set[str],
                  known_fids: set[str],
                  known_test_names: set[str],
                  feature_keys: "set[str] | None" = None,
                  content_fingerprints: "set[str] | None" = None,
                  target_rels: "set[str] | None" = None,
                  content_universe: "set[str] | None" = None,
                  face_rels: "set[str] | None" = None,
                  test_executed: bool = False
                  ) -> tuple[str, str]:
    p = Path(raw)
    if not p.is_absolute():
        p = root / p
    p = p.resolve()
    try:
        rel = str(p.relative_to(root))
    except ValueError:
        # §SPEC-046d：项目根之外的路径两臂都不认识 → 真·归不了类
        return "unknown", raw
    # SEE-1631：gherkin feature 单根（addons/gqt_gherkin/features/*.feature）
    if rel.startswith(_FEATURES_REL_PREFIX) and p.suffix == ".feature":
        from ..gherkin.addon import normalize_feature_key

        key = normalize_feature_key(p.stem)
        known = key in (feature_keys or set())
        return _path_lifecycle(p, rel, raw, known,
                               "feature_changed", "feature_new",
                               "feature_removed")
    name = p.name
    # 测试车道（§SPEC-052）：进重跑面的必须是 GUT 会当测试执行的脚本
    # （gutconfig dirs × prefix，判据单源 classify）。`tests_face` 里 GUT
    # 不执行的脚本（辅助 / mock / 探针 / CI——current_tests_face 扫
    # `tests/` 树全部 .gd）不进重跑面：修改 / 新增 = 仅刷新面绑定
    # （`test_face_changed`，零重跑）；删除 = 按完整路径 `test_removed`
    # 剔除（零重跑）。`tests/` 根口径与 `current_tests_face` 的扫描根
    # 一致（新增面侧文件的检出前提）。
    if test_executed:
        known = name in known_test_names
        return _path_lifecycle(p, rel, raw, known,
                               "test_changed", "test_new", "test_removed")
    face = _classify_test_face_entry(p, rel, face_rels)
    if face is not None:
        return face
    # 生产 .gd 删除不在此列（下方 prod 分支 = prod_removed，触达面重跑）
    if p.suffix != ".gd":
        return _classify_content_entry(p, rel, raw, content_fingerprints,
                                       content_universe)
    prod = _classify_prod_entry(p, rel, edge_files, known_fids,
                                target_rels)
    if prod is not None:
        return prod
    return "unknown", raw


def _classify_test_face_entry(p: Path, rel: str,
                              face_rels: "set[str] | None"
                              ) -> "tuple[str, str] | None":
    """`tests_face` 车道（§SPEC-052）：face 成员或 `tests/` 树 `.gd`——
    GUT 不执行的辅助 / mock / 探针 / CI 脚本：在盘 = `test_face_changed`
    （仅刷新绑定，零重跑）、已删 = `test_removed` 剔除（零重跑）。
    非 face 成员返回 None（由调用方继续分车）。"""
    if rel not in (face_rels or set()) and \
            not (rel.startswith("tests/") and p.suffix == ".gd"):
        return None
    if p.is_file():
        return "test_face_changed", rel
    return "test_removed", rel


def _classify_content_entry(p: Path, rel: str, raw: str,
                            content_fingerprints: "set[str] | None",
                            content_universe: "set[str] | None"
                            ) -> "tuple[str, str]":
    """非脚本生产内容分类（C3-R9 退回1 + Owner 裁定，因素表第 1 行
    "与脚本同一套逻辑"）：在盘且在指纹：哈希变 = content_changed（增
    量重跑静态引用触达面）、哈希同 = content_new；已删 = content_removed
    （第 3 行：剔除指纹与死边，不重跑）。在盘且**不在**指纹 =
    content_new（§SPEC-046a 归位：第 2 行具名全量回退，生产内容宇宙
    成员）；宇宙外的在盘非脚本文件与根外路径同归 unknown（§SPEC-046d）。
    不在盘且不在指纹 = 两臂都不认识的删除（§SPEC-046c 零副作用车道）。"""
    fingerprints = content_fingerprints or {}
    if rel in fingerprints:
        if not p.is_file():
            return "content_removed", rel
        import hashlib as _hl

        have = _hl.sha256(p.read_bytes()).hexdigest()
        return ("content_changed"
                if have != fingerprints[rel] else "content_new"), rel
    if not p.is_file():
        return "untracked_removed", raw
    if content_universe is None or rel in content_universe:
        return "content_new", rel
    return "unknown", raw

def _classify_prod_entry(p: Path, rel: str, edge_files: set[str],
                         known_fids: set[str],
                         target_rels: "set[str] | None" = None
                         ) -> "tuple[str, str] | None":
    """生产文件分类（SEE-1610 §SPEC-N1 + §SPEC-046b/c）：盘上+基线边
    =changed、盘上无边=new、已删且（有边或在基线目标面 file_sha256）
    =prod_removed；已删且两臂都不认识 = untracked_removed（§SPEC-046c
    零副作用车道）；非 .gd 返回 None（由调用方的 content 车道归类）。"""
    if p.suffix != ".gd":
        return None
    has_edges = rel in edge_files or any(
        _fid_file_of(fid) == rel for fid in known_fids)
    if p.is_file():
        return ("prod_changed" if has_edges else "prod_new"), rel
    if has_edges or rel in (target_rels or set()):
        return "prod_removed", rel
    return "untracked_removed", rel

def _static_candidates(root: Path, rel: str,
                       index: dict | None) -> set[str]:
    from ..mutation.gdself import build_index, query_consumers
    idx = index if index is not None else build_index(str(root))
    out = query_consumers(str(root), "res://" + rel,
                          Path(root) / "tests", index=idx)
    names = set()
    for c in out["consumers"]:
        if not c["res"].startswith("res://tests/") or c.get("depth") != 1:
            continue
        names.add(c["res"].rsplit("/", 1)[-1])
    return names

def _line_fact_touchers(arm: dict, rel: str) -> set[str]:
    """行事实反查：触达 rel 的脚本 basename 集（test 车道身份 ∪ script
    车道）。SEE-1610 §SPEC-N1 prod_removed 失效面的主来源——文件已删，
    fn/file 视图不可信，行事实是唯一反查面。"""
    touch: set[str] = set()
    for identity, by_rel in (arm.get("test_to_lines") or {}).items():
        if rel in by_rel:
            touch.add(_script_name_of(identity))
    for script, by_rel in (arm.get("script_to_lines") or {}).items():
        if rel in by_rel:
            touch.add(Path(script).name)
    return touch


def compute_invalidation(root: Path, baseline: dict,
                         classes: dict[str, list[str]],
                         index: dict | None) -> dict:
    """失效面 → {rerun, dropped, feature_rerun, sources}（sources 记录每个
    候选的来源）。SEE-1631：feature_rerun = gherkin 臂失效面（feature
    变更键 ∪ 行事实触达生产变更的 feature 键）——非空即触发具名全脸
    回退（gherkin 行事实重绑，不交付半成品）。"""
    arm = baseline["arms"]["gut_full"]
    rerun: set[str] = set()
    dropped: set[str] = set()
    sources: dict[str, list[str]] = {}
    fid_to_tests: dict[str, set[str]] = {}
    for identity, fids in (arm.get("test_to_functions") or {}).items():
        for fid in fids:
            fid_to_tests.setdefault(_fid_file_of(fid), set()).add(
                _script_name_of(identity))
    explicit_rerun: set[str] = set()
    for rel in classes["test_changed"] + classes["test_new"]:
        name = Path(rel).name
        rerun.add(name)
        explicit_rerun.add(name)
        sources.setdefault(name, []).append(f"test_changed:{rel}")
    for rel in classes["test_removed"]:
        # C3-R24（N1/决策 16）：删除面必须是完整路径身份——收 basename
        # 会在同名碰撞下把幸存脚本的边与判定一并清掉
        dropped.add(rel)
        sources.setdefault(Path(rel).name, []).append(f"test_removed:{rel}")
    for rel in classes["prod_changed"]:
        touch = set(fid_to_tests.get(rel, set()))
        for name in touch:
            sources.setdefault(name, []).append(f"fn_edges:{rel}")
        rerun |= touch
        static = _static_candidates(root, rel, index)
        for name in static:
            sources.setdefault(name, []).append(f"static:{rel}")
        rerun |= static
    for rel in classes.get("prod_removed", []):
        # SEE-1610 §SPEC-N1：删除文件不可信 fn/file 视图，失效面走行事实
        # 反查（test 车道 ∪ script 车道）∪ 静态直连消费者。
        touch = _line_fact_touchers(arm, rel)
        for name in touch:
            sources.setdefault(name, []).append(f"prod_removed_lines:{rel}")
        rerun |= touch
        static = _static_candidates(root, rel, index)
        for name in static:
            sources.setdefault(name, []).append(f"static:{rel}")
        rerun |= static
    # C3-R9 Owner 裁定（因素表第 1 行）：非脚本内容**修改**与脚本同一套
    # 逻辑——重跑面与 gherkin 触达 feature 见 _content_changed_face。
    content_feature_keys: set[str] = set()
    for rel in classes.get("content_changed", []):
        rerun |= _content_changed_rerun(root, rel, arm, index, sources)
        content_feature_keys |= _content_feature_keys(root, baseline, rel,
                                                      index)
    feature_rerun = _gherkin_invalidation_surface(baseline, classes)
    # C3-R9：非脚本内容修改的生产消费者 .gd 触达的 feature 键并入
    feature_rerun |= content_feature_keys
    return {"rerun": rerun, "dropped": dropped, "sources": sources,
            "explicit_rerun": explicit_rerun, "feature_rerun": feature_rerun}


def _content_changed_rerun(root: Path, rel: str, arm: dict,
                           index: dict | None,
                           sources: dict) -> "set[str]":
    """C3-R9 Owner 裁定（因素表第 1 行）：非脚本内容**修改**与脚本同一套
    逻辑——重跑面 = 静态直连消费者测试 ∪ 消费该内容的生产 .gd 的触达
    测试。无引用者 → 具名警告、零重跑。"""
    rerun: set[str] = set()
    static = _static_candidates(root, rel, index)
    for name in static:
        sources.setdefault(name, []).append(f"content_static:{rel}")
    rerun |= static
    from ..mutation.gdself import query_consumers as _qc

    out_q = _qc(str(root), "res://" + rel, Path(root), index=index)
    prod_gds = {c["res"].removeprefix("res://")
                for c in out_q.get("consumers") or []
                if str(c.get("res", "")).endswith(".gd")
                and not str(c["res"]).startswith("res://tests/")}
    for gd in prod_gds:
        # C3-R26（D1/因素表第 1 行）：触达反查按**行事实双车道**（与
        # prod_removed 的 _line_fact_touchers 同源：test 车道 + script
        # 车道，basename 归一）——真实建图里 script 车道通常为空
        # （KOL 真图 script_to_lines 0 : test_to_lines 208），单查
        # file_to_scripts 会漏掉主流形态（test 体内消费）的触达测试。
        touch = _line_fact_touchers(arm, gd)
        for name in touch:
            sources.setdefault(name, []).append(f"content_prod:{gd}")
        rerun |= touch
    return rerun


def _content_feature_keys(root: Path, baseline: dict, rel: str,
                          index: dict | None) -> "set[str]":
    """content_changed 的 gherkin 触达 feature 键 = 消费该内容的生产 .gd
    行事实所在的 feature 键。"""
    from ..mutation.gdself import query_consumers as _qc

    out_q = _qc(str(root), "res://" + rel, Path(root), index=index)
    prod_gds = {c["res"].removeprefix("res://")
                for c in out_q.get("consumers") or []
                if str(c.get("res", "")).endswith(".gd")
                and not str(c["res"]).startswith("res://tests/")}
    garm = (baseline.get("arms") or {}).get("gherkin") or {}
    out: set[str] = set()
    for key, by_rel in (garm.get("feature_to_lines") or {}).items():
        if prod_gds & set(by_rel or {}):
            out.add(key)
    return out


def _gherkin_toucher_feature_keys(garm: dict,
                                  changed_rels: set[str]) -> set[str]:
    """基线 gherkin 臂中行事实触达 changed_rels 的 feature 键集。

    feature 视图在场 → 按视图逐 key 判定；视图缺席（旧产物兜底）→
    按行事实身份前缀反推。"""
    out: set[str] = set()
    f2l = garm.get("feature_to_lines") or {}
    for key, by_rel in f2l.items():
        if changed_rels & set(by_rel or {}):
            out.add(key)
    if not f2l:
        from .attribution import _gherkin_feature_of

        for ident, by_rel in (garm.get("test_to_lines") or {}).items():
            if changed_rels & set(by_rel or {}):
                k = _gherkin_feature_of(str(ident))
                if k:
                    out.add(k)
    return out


def _gherkin_invalidation_surface(baseline: dict,
                                  classes: dict[str, list[str]]
                                  ) -> set[str]:
    """SEE-1631 §SPEC-016（Owner 裁决：增量对齐 gut_full）：gherkin 臂
    重跑 feature 键集 = feature 变更键 ∪ 新增 feature 键 ∪ 基线 gherkin
    行事实触达 prod_changed/prod_removed 的 feature 键。非空 → 只重跑
    这些 feature（其余原样继承）；超比例上限才整臂具名回退。"""
    from ..gherkin.addon import normalize_feature_key

    out: set[str] = set()
    for rel in classes.get("feature_changed", []):
        out.add(normalize_feature_key(Path(rel).stem))
    for rel in classes.get("feature_new", []):
        out.add(normalize_feature_key(Path(rel).stem))
    garm = (baseline.get("arms") or {}).get("gherkin")
    if not isinstance(garm, dict) or not garm:
        return out
    changed_rels = set(classes.get("prod_changed") or []) | set(
        classes.get("prod_removed") or [])
    out |= _gherkin_toucher_feature_keys(garm, changed_rels)
    return out


def _baseline_gherkin_dropped(baseline: dict,
                              classes: dict[str, list[str]]) -> set[str]:
    """SEE-1631 §SPEC-016：删除 feature 键集（边剔除、无重跑）。"""
    from ..gherkin.addon import normalize_feature_key

    out: set[str] = set()
    for rel in classes.get("feature_removed", []):
        out.add(normalize_feature_key(Path(rel).stem))
    return out

def _gherkin_facts_by_identity(facts: "dict | None",
                               skip_feature_keys: set[str]) -> dict:
    """按 feature key 过滤拷贝行事实（身份 → {rel: [lines] } 浅拷贝，
    行列表独立复制；skip 命中身份所属 feature 的整身份剔除）。"""
    from .attribution import _gherkin_feature_of

    out: dict = {}
    for i, by_rel in (facts or {}).items():
        if _gherkin_feature_of(str(i)) in skip_feature_keys:
            continue
        out[i] = {r: list(ls) for r, ls in by_rel.items()}
    return out


def _merged_line_facts(sources: "list[dict]",
                       removed_rels: set[str]) -> "dict[str, dict[str, set]]":
    """多源行事实同键合并（先到先建槽位，removed_rels 的边剔除）。"""
    merged: dict[str, dict[str, set]] = {}
    for src in sources:
        for i, by_rel in src.items():
            slot = merged.setdefault(i, {})
            for r, ls in by_rel.items():
                if r in removed_rels:
                    continue
                slot.setdefault(r, set()).update(ls)
    return merged


def _gherkin_scenarios_of_kept(scenarios: "dict | None",
                               skip_feature_keys: set[str]) -> dict:
    """按 feature key 过滤 scenario 视图（skip 命中身份所属 feature 的
    整条剔除；值原样保留引用——与全量产物同口径）。"""
    from .attribution import _gherkin_feature_of

    return {i: v for i, v in (scenarios or {}).items()
            if _gherkin_feature_of(str(i)) not in skip_feature_keys}


def _merge_gherkin_arm(baseline_gherkin: "dict | None",
                       fresh: "dict | None",
                       rerun_keys: set[str],
                       dropped_keys: set[str],
                       removed_rels: set[str]) -> "dict | None":
    """SEE-1631 §SPEC-016：gherkin 臂增量合并（与 gut_full 同口径）。

    重跑 feature 的身份整体替换为 fresh；删除 feature 与被删除生产文件
    触达的边剔除；其余 feature 原样继承（行事实逐位不变）。行事实是主
    真值——feature/scenario 视图与计数从合并后行事实单源重算。基线无
    gherkin 臂 → fresh 原样（无重跑键时 None）。"""
    keep_skip = rerun_keys | dropped_keys
    base_facts = _gherkin_facts_by_identity(
        (baseline_gherkin or {}).get("test_to_lines"), keep_skip)
    base_script_facts = _gherkin_facts_by_identity(
        (baseline_gherkin or {}).get("script_to_lines"), keep_skip)
    fresh_facts = _gherkin_facts_by_identity(
        (fresh or {}).get("test_to_lines"), set())
    fresh_script_facts = _gherkin_facts_by_identity(
        (fresh or {}).get("script_to_lines"), set())
    test_to_lines = _merged_line_facts([base_facts, fresh_facts],
                                       removed_rels)
    script_to_lines = _merged_line_facts([base_script_facts,
                                          fresh_script_facts], removed_rels)
    if not test_to_lines and not script_to_lines:
        return None
    from .attribution import (
        _derive_views_from_line_facts,
        _line_pair_counts,
    )

    derived = _derive_views_from_line_facts(test_to_lines, script_to_lines,
                                            None)
    scenarios = _gherkin_scenarios_of_kept(
        (baseline_gherkin or {}).get("gherkin_scenarios"), keep_skip)
    scenarios.update({i: v for i, v in ((fresh or {}).get(
        "gherkin_scenarios") or {}).items()})
    line_pairs, script_line_pairs = _line_pair_counts(test_to_lines,
                                                      script_to_lines)
    unmapped = int(((fresh if fresh is not None else baseline_gherkin)
                    or {}).get("gherkin_unmapped_identities") or 0)
    return _gherkin_arm_out(derived, test_to_lines, script_to_lines,
                            scenarios, unmapped, line_pairs,
                            script_line_pairs)


def _gherkin_arm_out(derived: dict, test_to_lines: dict, script_to_lines: dict,
                     scenarios: dict, unmapped: int, line_pairs: int,
                     script_line_pairs: int) -> dict:
    """合并后派生数据 → gherkin 臂 payload（与全量相同的序列化出口：
    derived 内是 set 形态，直接落盘会 JSON 爆炸——SEE-1587 口径：视图
    永不裸奔）。"""
    from .attribution import (
        _attribution_view_block,
        _line_facts_views,
    )

    return {
        **_attribution_view_block(derived),
        **_line_facts_views(test_to_lines, script_to_lines,
                            derived["line_to_tests"]),
        "feature_to_lines": _gherkin_views_from_lines(test_to_lines),
        "line_to_features": _line_to_features_view(test_to_lines),
        "gherkin_scenarios": scenarios,
        "gherkin_unmapped_identities": unmapped,
        "tests": len(derived["test_to_files"]),
        "scripts": len(derived["script_to_files"]),
        "files": len(derived["file_to_tests"]),
        "pairs": sum(len(v) for v in derived["test_to_files"].values()),
        "script_pairs": sum(len(v) for v in derived["script_to_files"]
                            .values()),
        "function_pairs": sum(len(v) for v in derived["test_to_functions"]
                              .values()),
        "line_pairs": line_pairs,
        "script_line_pairs": script_line_pairs,
    }


def _gherkin_views_from_lines(test_to_lines: dict) -> dict:
    """合并后行事实 → feature_to_lines（单源重算，与全量口径一致）。"""
    from .attribution import _gherkin_views

    return _gherkin_views(test_to_lines)["feature_to_lines"]


def _line_to_features_view(test_to_lines: dict) -> dict:
    from .attribution import _gherkin_views

    return _gherkin_views(test_to_lines)["line_to_features"]


def _identity_script_segment(identity) -> str:
    """身份 → 脚本段（test 身份取 `::` 前段；script 车道键无 `::` 时取
    整键）。"""
    return str(identity).partition("::")[0]


def _legacy_family_state(dropped_rels: "set[str] | None",
                         tests_face: "dict | None") -> dict:
    """C3-R24（N1/§SPEC-038⑤）：删除面的升级过渡家族态——basename →
    (族是否全删, 幸存 rel 列表)。旧 basename 形态身份无法按路径定向：
    唯一幸存者可改写规范形态，多幸存者无法消歧只能披露，整族全删才可
    剔除。`tests_face` 兼容基线面与删除后合并面两种口径（幸存者按
    `rel not in dropped_rels` 判定，两口径同结果）。"""
    out: dict[str, tuple] = {}
    for rel in dropped_rels or ():
        base = Path(rel).name
        if base in out:
            continue
        survivors = [r for r in (tests_face or {})
                     if Path(r).name == base and r not in dropped_rels]
        out[base] = (not survivors, survivors)
    return out


def _merged_identities(key: str, arm: dict, fresh: dict, dropped: set[str],
                       replace_segments: set[str], replace_bases: set[str],
                       legacy_dead_bases: "set[str] | None") -> dict:
    """同语义合并：dropped 删边（完整路径身份精确匹配；升级过渡旧
    basename 键仅整族已删才剔除）+ replace 整体替换（规范键按完整路径、
    旧键按 basename——D4 升级过渡语义不回退）+ 其余身份原样保留 +
    fresh 注入。C3-R24（N1/决策 16）：basename 只是「选哪些脚本来跑」
    的入口，不得反向放大到边面。"""
    base = {}
    for identity, value in (arm.get(key) or {}).items():
        sc = _identity_script_segment(identity)
        if sc.startswith("res://"):
            if sc[len("res://"):] in dropped or sc in replace_segments:
                continue
        elif Path(sc).name in replace_bases \
                or (legacy_dead_bases
                    and Path(sc).name in legacy_dead_bases):
            continue
        base[identity] = value
    for identity, value in (fresh.get(key) or {}).items():
        base[identity] = value
    return base


def _canonicalize_one_family_entry(merged: dict, ident: str, nm: str,
                                   fam: tuple, collisions:
                                   "list[dict] | None") -> None:
    """单个旧 basename 条目的删除家族处置（原样搬动的三分支）——唯一
    幸存者改写规范形态（幸存者判定保留、产物单一形态）；多幸存者无法
    消歧原样保留 + 具名披露；整族已删兜底剔除。"""
    _dead, survivors = fam
    full_survivors = [f"res://{r}" for r in survivors]
    if len(full_survivors) == 1:
        canon = f"{full_survivors[0]}::{nm}"
        if canon not in merged and ident in merged:
            merged[canon] = merged.pop(ident)
            if collisions is not None:
                collisions.append({
                    "basename_key": ident,
                    "candidates": sorted({ident, canon}),
                    "resolved": canon,
                    "reason": "legacy_basename_identity_"
                              "canonicalized_after_delete",
                })
    elif len(full_survivors) > 1:
        if collisions is not None:
            collisions.append({
                "basename_key": ident,
                "candidates": sorted(full_survivors),
                "resolved": "",
                "reason": "legacy_basename_identity_ambiguous_after_delete",
            })
    elif ident in merged:
        merged.pop(ident, None)
        if collisions is not None:
            collisions.append({
                "basename_key": ident,
                "candidates": sorted({ident}),
                "resolved": "",
                "reason": "legacy_basename_identity_dropped_with_family",
            })


def _canonicalize_deleted_families(merged: dict, families: dict,
                                   collisions: "list[dict] | None") -> None:
    """C3-R24（N1/§SPEC-038⑤）：删除家族的旧 basename 条目处置——唯一
    幸存者改写规范形态（幸存者判定保留、产物单一形态）；多幸存者无法
    消歧原样保留 + 具名披露；整族已删兜底剔除（_verdict_drop_removed
    已删时此处为空转）。"""
    for ident in list(merged):
        sc, _, nm = str(ident).partition("::")
        if not nm or sc.startswith("res://") \
                or sc.startswith("gherkin://"):
            continue
        fam = families.get(Path(sc).name)
        if fam is None:
            continue
        _canonicalize_one_family_entry(merged, ident, nm, fam, collisions)


def _disclose_unresolvable_legacy(merged: dict, tests_by_base: dict,
                                  collisions: "list[dict] | None") -> None:
    """tests_face/宇宙都恢复不出规范路径的旧 basename 条目原样保留并具名
    披露（不静默丢证据，C3-R22 D4/QA-R2）。C3-R25（N8）：gherkin://
    身份不属于旧 basename 形态，不得进披露。"""
    for ident in list(merged):
        sc, _, nm = str(ident).partition("::")
        if not nm or sc.startswith("res://") \
                or sc.startswith("gherkin://"):
            continue
        if not (tests_by_base.get(Path(sc).name) or []):
            if collisions is not None:
                collisions.append({
                    "basename_key": ident,
                    "candidates": [],
                    "resolved": "",
                    "reason": "legacy_basename_identity_kept_no_canonical_path",
                })


def _canonical_verdict_dedup(merged: dict, tests_face: "dict[str, str] | None",
                             arm_identities: "list[str] | None",
                             collisions: "list[dict] | None",
                             legacy_families: "dict | None" = None) -> None:
    """C3-R22（D4/QA-R2）：按规范身份（完整 res:// 路径）去重——升级
    过渡（旧 basename 形态基线 × 新 res:// 形态钩子）的增量合并会把同
    一物理测试的两种身份键并存。同 basename::name 的旧 basename 条目
    在规范条目在场时剔除（守恒：重跑重算应替换）；tests_face/宇宙都
    恢复不出规范路径的旧条目原样保留并具名披露（不静默丢证据）。
    两目录同名测试的规范身份互异，不受影响（D2 不回退）。
    C3-R24（N1/§SPEC-038⑤）：删除家族——唯一幸存者的旧 basename 条目
    改写规范形态（幸存者判定保留、产物单一形态）；多幸存者无法消歧
    原样保留 + 具名披露；整族已删兜底剔除。"""
    tests_by_base, _idents_by_base = _verdict_identity_index(tests_face,
                                                             arm_identities)
    replaced: list[tuple[str, str]] = []
    for ident in list(merged):
        sc, _, nm = str(ident).partition("::")
        if not nm or sc.startswith("res://") \
                or sc.startswith("gherkin://"):
            continue  # 已是规范形态 / gherkin 身份
        base = Path(sc).name
        twin = next((f"{full}::{nm}" for full in tests_by_base.get(base, [])
                     if f"{full}::{nm}" in merged and full != sc), None)
        if twin is not None:
            merged.pop(ident, None)
            replaced.append((ident, twin))
    if collisions is not None:
        for legacy, twin in replaced:
            collisions.append({
                "basename_key": legacy,
                "candidates": sorted({legacy, twin}),
                "resolved": twin,
                "reason": "legacy_basename_identity_replaced_by_canonical",
            })
        _disclose_unresolvable_legacy(merged, tests_by_base, collisions)
    _canonicalize_deleted_families(merged,
                                   legacy_families
                                   if legacy_families is not None else {},
                                   collisions)

def _purge_removed_rels(test_to_lines: dict, script_to_lines: dict,
                        removed_rels: set[str]) -> tuple[dict, dict]:
    """SEE-1610 §SPEC-N1：从合并后行事实剔除已删除生产文件的全部边
    （触达身份已整体替换，purge 是死边兜底）。"""
    def strip(by_ident: dict) -> dict:
        return {i: {r: ls for r, ls in by_rel.items()
                    if r not in removed_rels}
                for i, by_rel in by_ident.items()}
    return strip(test_to_lines), strip(script_to_lines)

def _replace_surface_and_dead(fresh: dict,
                              legacy_families: "dict | None"
                              ) -> "tuple[set[str], set[str], set[str] | None]":
    """替换面与升级过渡死族（C3-R24/N1/决策 16）：规范 res:// 键按完整
    路径替换；旧 basename 键沿用 basename 口径——D4 升级过渡语义不回退；
    整族已删的 basename 集来自删除家族态（basename 只是「选哪些脚本」
    入口，不得反向放大到边面）。"""
    replace_segments = {_identity_script_segment(i) for i in
                        (fresh.get("test_to_files") or {})}
    replace_segments |= {_identity_script_segment(k) for k in
                         (fresh.get("script_to_files") or {})}
    replace_bases = {Path(s).name for s in replace_segments}
    dead_bases = {base for base, (dead, _surv)
                  in (legacy_families or {}).items() if dead} or None
    return replace_segments, replace_bases, dead_bases


def _merge_arm(arm: dict, fresh: dict, dropped: set[str],
               fid_by_line_by_rel: "dict[str, dict[int, str]] | None" = None,
               removed_rels: "set[str] | None" = None,
               legacy_families: "dict | None" = None) -> dict:
    """按身份替换/删边合并一张臂级映射；行事实同语义合并（重跑脚本
    整体替换、删除脚本删边、其余身份原样保留），file/function 视图与
    line→tests 反查从合并后行事实单源重算（SEE-1587：视图永不独立拼接）。
    `removed_rels`（SEE-1610 §SPEC-N1）＝已删除生产文件：从合并后行事实
    purge 该文件的全部边（触达身份已整体替换，purge 是死边兜底）。
    `legacy_families`（C3-R24/§SPEC-038⑤）＝删除面升级过渡家族态。
    结构性统计精确重算。"""
    replace_segments, replace_bases, dead_bases = \
        _replace_surface_and_dead(fresh, legacy_families)
    test_to_lines = _merged_identities(
        "test_to_lines", arm, fresh, dropped, replace_segments,
        replace_bases, dead_bases)
    script_to_lines = _merged_identities(
        "script_to_lines", arm, fresh, dropped, replace_segments,
        replace_bases, dead_bases)
    if removed_rels:
        test_to_lines, script_to_lines = _purge_removed_rels(
            test_to_lines, script_to_lines, removed_rels)
    # file/function 边不再独立合并：从合并后行事实派生（行事实是主真值）。
    derived = _derive_views_from_line_facts(test_to_lines, script_to_lines,
                                            fid_by_line_by_rel)
    test_to_files = derived["test_to_files"]
    script_to_files = derived["script_to_files"]
    test_to_functions = derived["test_to_functions"]
    script_to_functions = derived["script_to_functions"]
    file_to_tests = derived["file_to_tests"]
    file_to_scripts = derived["file_to_scripts"]
    line_to_tests = derived["line_to_tests"]
    line_pairs, script_line_pairs = _line_pair_counts(test_to_lines,
                                                      script_to_lines)
    return {
        "tests": len(test_to_files),
        "scripts": len(script_to_files),
        "files": len(file_to_tests),
        "pairs": sum(len(v) for v in test_to_files.values()),
        "script_pairs": sum(len(v) for v in script_to_files.values()),
        "function_pairs": sum(len(v) for v in test_to_functions.values()),
        "line_pairs": line_pairs,
        "script_line_pairs": script_line_pairs,
        "test_to_files": {k: sorted(v)
                          for k, v in sorted(test_to_files.items())},
        "test_to_functions": {k: sorted(v)
                              for k, v in sorted(test_to_functions.items())},
        "script_to_files": {k: sorted(v)
                            for k, v in sorted(script_to_files.items())},
        "script_to_functions": {k: sorted(v)
                                for k, v in sorted(script_to_functions.items())},
        "file_to_tests": {k: sorted(v)
                          for k, v in sorted(file_to_tests.items())},
        "file_to_scripts": {k: sorted(v)
                            for k, v in sorted(file_to_scripts.items())},
        **_line_facts_views(test_to_lines, script_to_lines, line_to_tests),
    }
def _gut_fallback_factor(reason: str, renewal_due: bool) -> "object | None":
    """GUT 侧回退候选因素（先算齐再仲裁，§1.4；类内顺序沿现值）。
    校准到期仅在续新确实到期时算候选（`renewal_due`）。"""
    from ..mutation.map_plan import Factor

    if reason != "incremental" and (reason != "calibration_due_fallback"
                                    or renewal_due):
        return Factor("pipeline", "gut", f"fallback: {reason}", code=reason)
    return None


def _gherkin_overflow_factor(baseline: dict, invalidation: dict) -> "object | None":
    """feature 重跑面超自身比例上限的因素（§1.4 feature 侧）。"""
    from ..mutation.map_plan import GHERKIN_OVERFLOW_FULL, Factor

    feature_rerun = tuple(sorted(invalidation.get("feature_rerun") or ()))
    gherkin_known = len(_baseline_gherkin_feature_keys(baseline))
    if gherkin_known and \
            len(feature_rerun) > gherkin_known * \
            DEFAULT_GHERKIN_RERUN_FULL_FACE_RATIO:
        return Factor("feature", "feature",
                      "feature_sha256: rerun surface above cap",
                      code=GHERKIN_OVERFLOW_FULL)
    return None


def _plan_inputs(baseline: dict, classes: dict, invalidation: dict,
                 rerun: "set[str]", since_full: int) -> "object":
    """PlanInputs 装配（重跑面与可继承性，map_plan 类型的增量侧输入）。"""
    from ..mutation.map_plan import PlanInputs

    garm = (baseline.get("arms") or {}).get("gherkin")
    gh_state = (baseline.get("arms_state") or {}).get("gherkin") or {}
    inheritable = isinstance(garm, dict) and bool(garm) and \
        gh_state.get("state") == "valid"
    return PlanInputs(
        gut_rerun=tuple(sorted(rerun)),
        gut_dropped=tuple(sorted(invalidation.get("dropped") or ())),
        gut_sources=dict(invalidation.get("sources") or {}),
        classes=classes, since_full=since_full,
        feature_rerun=tuple(sorted(invalidation.get("feature_rerun") or ())),
        # 仅删除键 = normalize 后的 feature 键（与 `_baseline_gherkin_
        # dropped` 同一口径；classes 存的是 rel 形态）
        feature_dropped=tuple(sorted(
            {_feature_key_of_rel(rel)
             for rel in classes.get("feature_removed") or ()})),
        feature_inheritable=inheritable)


def build_increment_plan(root: Path, injected_recipe: dict, baseline: dict,
                         changed_files: "list[str]", since_full: int,
                         renewal_due: bool = True,
                         calibration_every: int = 5,
                         rerun_full_face_ratio: float
                         = DEFAULT_RERUN_FULL_FACE_RATIO
                         ) -> "tuple[object, list]":
    """计划输入构建（C3-R32 同源核心：`_increment_decision` + feature 面
    因素探测 → `map_plan` 类型）。map_contract 收集器与直调入口共用
    本实现——决策只此一处；腿只执行。返回 (PlanInputs, 附加因素)。"""
    from ..mutation.map_plan import Factor, PlanInputs

    classes, invalidation, rerun, reason = _increment_decision(
        root, injected_recipe, baseline, sorted(changed_files),
        since_full, calibration_every, rerun_full_face_ratio)
    unk = classes.get("unknown") or ()
    if unk:
        # A-14（§1.4 / §SPEC-046d）：不可定位变更由因素探测直接给出——
        # 分类结果经返回值直达计划层，不经异常与字符串匹配取得；错误档
        # 两臂 action=error、零执行器、地图字节不变。
        sample = ", ".join(sorted(unk)[:8])
        more = f" (+{len(unk) - 8} more)" if len(unk) > 8 else ""
        text = (f"unknown_changed_paths: {len(unk)} changed path(s) cannot "
                f"be classified as test/prod change (non-.gd or no baseline "
                f"edges) — failing loud per module contract: {sample}{more}")
        return PlanInputs(since_full=since_full), [Factor(
            "pipeline", "gut", f"increment_not_eligible: {text}")]
    extra: "list" = []
    gut_factor = _gut_fallback_factor(reason, renewal_due)
    if gut_factor is not None:
        extra.append(gut_factor)
    gherkin_factor = _gherkin_overflow_factor(baseline, invalidation)
    if gherkin_factor is not None:
        extra.append(gherkin_factor)
    return _plan_inputs(baseline, classes, invalidation, rerun,
                        since_full), extra


def _feature_key_of_rel(rel: str) -> str:
    """feature rel → normalize 后的 feature 键（与分类车道同一实现）。"""
    from ..gherkin.addon import normalize_feature_key

    return normalize_feature_key(Path(rel).stem)


def _filter_prod_new_by_universe(root: Path, classes: dict) -> None:
    """§SPEC-029 表 #4（C3-R32 同源口径）：宇宙外目标不构成生产新增——
    范围规则排除的显式目标以「地图新鲜但不绑定」形态命中选面门
    （target_not_in_map_universe），不得判 prod_new 触发全量重建。"""
    from ..measurement.classify import ScopeError, gd_universe

    try:
        universe = {u.removeprefix("res://") for u in gd_universe(root)}
    except ScopeError:
        universe = None
    if universe is not None:
        classes["prod_new"] = [rel for rel in classes["prod_new"]
                               if rel in universe]


def _rerun_and_ratio(baseline: dict, invalidation: dict) -> "tuple[set, float]":
    """重跑面与 gut 比例（known 闸：分类来源不过闸——新脚本天然不在
    基线；静态候选可能指向基线外的脚本，必须过滤防止凭空圈定）。"""
    known = _baseline_script_names(baseline)
    explicit = set(invalidation.get("explicit_rerun") or ())
    rerun = explicit | {n for n in invalidation["rerun"] if n in known}
    ratio = (len(rerun & known) / len(known)) if known else 0.0
    return rerun, ratio


def _increment_decision(root: Path, recipe: dict, baseline: dict,
                        changed_files: list[str], since_full: int,
                        calibration_every: int,
                        rerun_full_face_ratio: float) -> tuple:
    """增量资格判定（C3-R32：GUT 侧链——hash 守恒 + 变更分类 + 失效
    计算 + GUT 回退候选）。feature 面的仲裁已移入 `map_plan.decide`
    （腿不再决策）；`recipe` 是已注入 toolchain 的配方（hash 判据用）。
    返回 (classes, invalidation, rerun, reason)。"""
    classes = classify_changes(root, changed_files, baseline)
    if classes["unknown"]:
        # §SPEC-046d（SEE-1610 §SPEC-N1 的现行落地形态）：真·归不了类的
        # 路径不静默照跑，也不再上抛——unknown 经返回值交计划层构造
        # A-14 因素（错误档：不跑任何执行器、地图字节不变）；此后的
        # invalidation / reason 不被消费（计划层先分流 unknown）。
        return classes, {"rerun": set(), "dropped": set(),
                         "sources": {}}, set(), ""
    invalidation = {"rerun": set(), "dropped": set(), "sources": {}}
    _filter_prod_new_by_universe(root, classes)
    # C3-R32（同源口径）：存储工具链哈希缺席 → 与 run 侧
    # `_assert_report_recipe_hash` 同一谓词（跳过，磁盘树面由 pristine
    # 门把守）——不得按失配判 hash_mismatch 全量。
    stored_hash = baseline.get("report_recipe_hash")
    hash_ok = (not (isinstance(stored_hash, str) and stored_hash)
               or stored_hash == recipe["recipe_hash"])
    if hash_ok and not classes["prod_new"]:
        from ..mutation.gdself import build_index
        invalidation = compute_invalidation(
            root, baseline, classes, build_index(str(root)))
    rerun, ratio = _rerun_and_ratio(baseline, invalidation)
    reason = _fallback_reason(hash_ok, classes, since_full,
                              calibration_every, ratio,
                              rerun_full_face_ratio)
    return classes, invalidation, rerun, reason

def _increment_emit(root: Path, out_path, artifact: dict, merged: dict,
                    classes: dict, rerun: set, invalidation: dict,
                    arm_exec_s, t0: float) -> dict:
    """产物落盘（父目录自建）+ 增量报告组装（provenance/merged_stats）。"""
    out_p = Path(out_path)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    out_p.write_text(json.dumps(artifact, ensure_ascii=False, indent=2),
                     encoding="utf-8")
    return {
        "mode": "incremental",
        "artifact": str(out_p),
        "changed": classes,
        "rerun_scripts": sorted(rerun),
        "dropped": sorted(invalidation["dropped"]),
        "rerun_sources": {k: v for k, v in
                          invalidation["sources"].items()
                          if k in set(rerun)},
        "merged_stats": {k: merged[k] for k in
                         ("tests", "scripts", "files", "pairs",
                          "function_pairs")},
        "event_counts_stale": True,
        "wall_s": round(time.monotonic() - t0, 3),
        "arm_exec_s": arm_exec_s,
    }


def _deleted_family_state(baseline: dict, dropped_rels: "set[str]") -> dict:
    """删除面升级过渡家族态（C3-R24/N1）：从**基线**测试面现算（基线面
    含被删 rel，幸存者判定不受合并面新增同名脚本干扰）。"""
    return _legacy_family_state(dropped_rels,
                                baseline.get("tests_face") or {})


def run_attribution_increment(project_root: "str | Path",
                              target_files: list[str], recipe: dict,
                              baseline_path: str | Path,
                              changed_files: list[str],
                              out_path: "str | Path",
                              *, timeout_s: int = 180,
                              attribution_causal: bool = False,
                              calibration_every: int = 5,
                              rerun_full_face_ratio: float
                              = DEFAULT_RERUN_FULL_FACE_RATIO,
                              plan: "object" = None) -> dict:
    """C3-R14（§SPEC-032③）插桩互斥外壳：增量腿同样把插桩文本写进源
    树，与测量臂共用 `<root>/.qa-cache/probe-rw.lock` 串行化。
    `plan`（C3-R32）：`map_plan.RefreshPlan`——两臂各自的动作与整份失效
    面随计划传入，腿只执行、不再决策（`_arm_full_gate` /
    `gherkin_arm_full_reason` 形参删除）。"""
    from .backup import probe_rw_lock

    if plan is None:
        # 直调兼容（C3-R32）：无计划入参时按同一决策核心现场构建——
        # 锁内流程仍只执行计划。
        from ..mutation.map_plan import FactorReport, decide

        _root = Path(project_root).resolve()
        _baseline = load_baseline(baseline_path)
        _since = int((_baseline.get("increment") or {})
                     .get("increments_since_full") or 0)
        _inputs, _extra = build_increment_plan(
            _root, _inject_toolchain(_root, dict(recipe)), _baseline,
            changed_files, _since, calibration_every=calibration_every,
            rerun_full_face_ratio=rerun_full_face_ratio)
        plan = decide(FactorReport(True, tuple(_extra)), _inputs)
        if plan.gut.action == "error":
            # §SPEC-046d：真·归不了类的变更 → 具名失败（直调入口与四入口
            # 同一语义；锁外早退，零 Godot 进程）
            raise IncrementError(plan.reason)

    with probe_rw_lock(project_root):
        return _run_attribution_increment_locked(
            project_root, target_files, recipe, baseline_path,
            changed_files, out_path, timeout_s=timeout_s,
            attribution_causal=attribution_causal,
            calibration_every=calibration_every,
            rerun_full_face_ratio=rerun_full_face_ratio,
            plan=plan)


def _load_baseline_with_conservation(baseline_path: str | Path) -> dict:
    """C3-R14（§SPEC-025）表守恒入口检查：基线缺 `test_verdicts` 键 →
    增量会补出空表冒充守恒（MapView 的"表在场"检查反而通过）。
    具名拒绝，走全量。（C3-R32 决策表 §3 的「两处入口预检」核对结论：
    两处文案各有既有测试钉住（test_c3r14），按派单约束两处都保留。）"""
    baseline = load_baseline(baseline_path)
    if "test_verdicts" not in (baseline or {}):
        raise IncrementError(
            "incremental rebuild refused: baseline map is missing "
            "`test_verdicts` (§SPEC-025 table conservation) — rebuild "
            "the attribution map from scratch")
    return baseline


def _gherkin_rerun_surface(root: Path, invalidation: dict,
                           arm_full_reason: "str | None") -> "set[str]":
    """gherkin 重跑面（零行为拆分）：失效面；臂级全量 = 全部盘上
    feature（同一盘上检测源）。"""
    if not arm_full_reason:
        return set(invalidation.get("feature_rerun") or [])
    from ..mutation.verdict_source import _features_disk_sha256

    return set(_features_disk_sha256(root))


def _gherkin_leg_run(root: Path, gherkin_rerun: "set[str]", templates: dict,
                     recipe: dict, causal: bool, timeout_s: int
                     ) -> "tuple[dict | None, list[dict], float, str | None, dict | None]":
    """gherkin 腿调用。C3-R31（决策 25/§SPEC-039）：腿失败（预检 / 编译 /
    适配器 / suite 一族——全量重建会记该臂 invalid 的同一族；
    C3-R32/C-4：补 `MeasurementError`）不抛出、不降级——返回该臂
    invalid 的具名原因，由调用方把 feature 臂记为 invalid + 原因
    （GUT 臂原样继承、命令成功、地图回到新鲜）；其余异常原样抛出
    （fail-loud）。"""
    if not gherkin_rerun:
        return None, [], 0.0, None, None
    from .increment_runner import run_gherkin_increment_leg
    from ..coverage.evidence import make_run_uuid
    from ..gherkin.addon import AddonError
    from ..gherkin.run import GherkinRunError
    from ..gherkin.suite import SuiteError
    from .backup import MeasurementError

    t_gh = time.monotonic()
    try:
        fresh_gherkin, gh_executions, gh_comparison = \
            run_gherkin_increment_leg(
                root, sorted(gherkin_rerun), templates, recipe, causal,
                make_run_uuid(), timeout_s)
    except (GherkinRunError, SuiteError, AddonError, MeasurementError) as e:
        reason = f"feature arm rebuild failed: {type(e).__name__}: {e}"
        print(f"measure: feature arm invalid — {reason}; GUT arm "
              f"results kept (decision 25: arms decoupled)", file=sys.stderr)
        return None, [], 0.0, reason, None
    if gh_comparison is not None:
        # 台账/产物 JSON 可序列化：对照集合转排序列表（成员判定 `in`
        # 语义不变）
        gh_comparison = {k: (sorted(v) if isinstance(v, (set, frozenset))
                             else v)
                         for k, v in gh_comparison.items()}
    return fresh_gherkin, gh_executions, \
        round(time.monotonic() - t_gh, 3), None, gh_comparison


def _gherkin_renewal_section(
        baseline: dict, root: Path, arm_targets: "list[str]",
        recipe: dict, classes: dict, invalidation: dict,
        removed: "set[str]", plan: "object",
        timeout_s: int, causal: bool
        ) -> "tuple[dict, set[str], set[str], dict | None, list[dict], float, dict | None, str | None, dict | None]":
    """gherkin 臂段（C3-R32：按计划执行 feature 臂动作）：

    - full：整臂替换——重跑面 = 全部盘上 feature（腿成功即整臂替换，
      I8 键集 = 盘上键集；基线有盘上无的键补记 dropped，O-8）
    - rerun：按计划重跑面部分合并
    - clean：零进程只清（删除键剔除，R9/O-3(a)）
    - keep：零进程原样继承
    腿失败（L2）仍返回计划重跑面（C-11：失败轮台账不丢审计面）与臂
    invalid 具名原因。"""
    action = plan.feature.action
    if action == "full":
        gherkin_rerun = _gherkin_rerun_surface(root, invalidation,
                                               plan.feature.reason)
        from ..mutation.verdict_source import _features_disk_sha256

        gherkin_dropped = sorted(
            set(_baseline_gherkin_feature_keys(baseline))
            - set(_features_disk_sha256(root)))
    elif action == "clean":
        gherkin_rerun = set()
        gherkin_dropped = set(plan.inputs.feature_dropped)
    elif action == "rerun":
        gherkin_rerun = set(plan.inputs.feature_rerun)
        gherkin_dropped = _baseline_gherkin_dropped(baseline, classes)
    else:
        gherkin_rerun = set()
        gherkin_dropped = _baseline_gherkin_dropped(baseline, classes)
    templates = prepare_attr_templates(root, arm_targets, recipe, causal)
    fresh_gherkin, gh_executions, gh_exec_s, arm_invalid_reason, \
        gh_comparison = _gherkin_leg_run(
            root, gherkin_rerun, templates, recipe, causal, timeout_s)
    if arm_invalid_reason:
        # C-11：失败轮台账记计划键（`gherkin_rerun` 原样返回）。
        # §SPEC-059e（FR-5）：早退前同样把两个计划键并进 `invalidation`
        # ——`_increment_ledger` 从 invalidation 取
        # `gherkin_rerun` / `gherkin_dropped`（此前只在成功路径并键，
        # 失败轮的落盘台账是 `[]`，C-11 的审计面只在返回值上成立）。
        invalidation = {**invalidation,
                        "gherkin_rerun": sorted(gherkin_rerun),
                        "gherkin_dropped": sorted(gherkin_dropped)}
        return (invalidation, gherkin_rerun, gherkin_dropped, None, [],
                0.0, None, arm_invalid_reason, gh_comparison)
    baseline_gherkin = (baseline.get("arms") or {}).get("gherkin")
    if action == "full" and fresh_gherkin is not None:
        # I8：整臂替换——产物 feature 键集 = 盘上键集（腿账逐名重算的
        # 行事实整臂进场，基线键不残留）
        merged_gherkin = fresh_gherkin
    elif isinstance(baseline_gherkin, dict) and baseline_gherkin or \
            fresh_gherkin:
        merged_gherkin = _merge_gherkin_arm(
            baseline_gherkin, fresh_gherkin,
            rerun_keys=gherkin_rerun, dropped_keys=gherkin_dropped,
            removed_rels=removed)
    else:
        merged_gherkin = None
    invalidation = {**invalidation,
                    "gherkin_rerun": sorted(gherkin_rerun),
                    "gherkin_dropped": sorted(gherkin_dropped)}
    return (invalidation, gherkin_rerun, gherkin_dropped, fresh_gherkin,
            gh_executions, gh_exec_s, merged_gherkin, None, gh_comparison)


def _merge_plan_verdicts(baseline: dict, root: Path, classes: dict,
                         executions: "list[dict] | None", rerun: set,
                         dropped: set, removed: set,
                         fresh_gherkin: "dict | None",
                         gh_executions: "list[dict] | None",
                         gherkin_rerun: set, gherkin_dropped: set,
                         merged: dict, merged_gherkin: "dict | None",
                         legacy_families: dict,
                         arm_invalid_reason: "str | None",
                         gh_comparison: "dict | None" = None
                         ) -> "tuple[dict | None, list, dict]":
    """§SPEC-025 verdict 合并（零行为搬动）：重跑身份按新执行结果重算
    （脚本级执行账 out 解析失败名），未重跑身份原样继承，删除剔除。
    C3-R6：新测试身份补表需要**合并后**的 tests_face（新文件的完整
    路径只在合并面里——基线面没有新文件）。返回 (merged_verdicts,
    merge_collisions)。"""
    face_after = _merged_tests_face(root, baseline, classes)
    merge_collisions: list = []
    gh_disclosure: dict = {}
    merged_verdicts = _merged_test_verdicts(
        baseline, executions or [], rerun, dropped, removed,
        _gherkin_leg_exec_source(fresh_gherkin, gh_executions),
        gherkin_rerun, gherkin_dropped,
        tests_face=face_after,
        arm_identities=sorted((merged.get("test_to_lines") or {}).keys()),
        collisions=merge_collisions,
        legacy_families=legacy_families,
        gherkin_identities=sorted(
            k for k in ((merged_gherkin or {}).get("test_to_lines") or {})
            if _gherkin_feature_of(str(k)) in gherkin_rerun),
        gh_comparison=gh_comparison, gh_disclosure_out=gh_disclosure)
    if arm_invalid_reason:
        # C3-R31（决策 25/§SPEC-039）：feature 臂 invalid——其判定行
        # 不出场（GUT 臂判定与 arms_state 原样继承）。
        merged_verdicts = {
            k: v for k, v in (merged_verdicts or {}).items()
            if not str(k).startswith("gherkin://")}
    return merged_verdicts, merge_collisions, gh_disclosure


def _run_attribution_increment_locked(
        project_root: str | Path, target_files: list[str],
        recipe: dict, baseline_path: str | Path,
        changed_files: list[str], out_path: str | Path,
        *, timeout_s: int = 180,
        attribution_causal: bool = False,
        calibration_every: int = 5,
        rerun_full_face_ratio: float
        = DEFAULT_RERUN_FULL_FACE_RATIO,
        plan: "object" = None) -> dict:
    """增量重建主入口（含产物落盘与 provenance）。C3-R14：插桩互斥
    外壳。C3-R32：两臂动作与失效面随计划传入（`plan.inputs`），本函数
    只执行——GUT 臂重跑 `plan.gut.rerun`，feature 臂按 `plan.feature`
    分派；GUT 侧回退全量直达 `_fallback_full_face`。"""
    root = Path(project_root).resolve()
    baseline = _load_baseline_with_conservation(baseline_path)
    t0 = time.monotonic()
    # D1：先存 raw recipe（toolchain 注入前）。回退全脸重建必须用它——
    # run_measurement 自行注入并据此计算 pristine hash；若传已注入配方，
    # pristine 会被写成注入域 hash → 映射永久"不新鲜"自锁。
    raw_recipe = dict(recipe)
    recipe = _inject_toolchain(root, dict(recipe))
    inputs = plan.inputs
    since_full = int(inputs.since_full or 0)
    classes = dict(inputs.classes or {})
    if plan.gut.action == "full":
        # GUT 侧回退全量必须传 **raw recipe**（run_measurement 自行注入
        # 并计算 pristine hash；传已注入配方会把 pristine 写成注入
        # hash → 映射永久"不新鲜"自锁）
        return _fallback_full_face(root, target_files, raw_recipe, out_path,
                                   classes, plan.gut.reason,
                                   attribution_causal, timeout_s, t0)
    rerun = set(inputs.gut_rerun)
    removed = set(classes.get("prod_removed") or [])
    invalidation = {"rerun": rerun,
                    "dropped": set(inputs.gut_dropped),
                    "sources": dict(inputs.gut_sources or {})}
    # 删除文件不进插桩臂（无源码可模板化）；其边由合并侧 purge。
    arm_targets = [t for t in target_files if Path(t).is_file()]
    arm_exec_s, fresh, executions, fid_by_line_by_rel = _run_increment_arm(
        root, arm_targets, recipe, rerun, timeout_s, attribution_causal)
    # §SPEC-047：重跑账三分离——「没跑成」（拉起失败 / rc 缺失 / rc≠0 无
    # 失败名 / rc=0 零执行证据）= 这一轮续新不算数：具名失败、地图字节
    # 不变（修复后下一次命令自动重做）；超时 = 该脚本按名排除（旧行事
    # 实与判定原样继承，partial 披露）；跑成了但失败照旧逐名记红。
    ran, timed_out, not_run = _partition_rerun_executions(executions)
    if not_run:
        detail = "; ".join(f"script={e['script']} shape={e['shape']} "
                           f"detail={e['detail']}" for e in not_run)
        raise IncrementError(
            "gut rerun script did not run (arm=gut_full) — incremental "
            f"renewal voided (§SPEC-047: not-run is not red): {detail}")
    gut_excluded = sorted(set(timed_out))
    fresh = _strip_fresh_for_excluded(fresh, set(timed_out))
    # C3-R24（N1/§SPEC-038⑤）：升级过渡家族态从**基线**测试面现算
    # （基线面含被删 rel，幸存者判定不受合并面新增同名脚本干扰）。
    legacy_families = _deleted_family_state(baseline,
                                            set(invalidation["dropped"]))
    merged = _merge_arm(baseline["arms"]["gut_full"], fresh,
                        invalidation["dropped"], fid_by_line_by_rel,
                        removed_rels=removed,
                        legacy_families=legacy_families)
    # §SPEC-018（工作项 J-R8 / SEE-1733 §SPEC-004）：报错面按测试合并——
    # 重跑的测试换新（跑干净的清掉）、没重跑的保留、被删/被丢的清掉
    # （与 test_verdicts 同口径）；基线无报错面时续新只补上重跑部分、
    # 面残缺 = 不可得（merge 原语侧返回 None → 变异侧退回披露）。
    # SEE-1738：落键块提取为 `_land_gut_error_map`（零行为搬动）——管线层
    # 三态用例经同一产品函数真实执行落键，不在用例里重写。
    _land_gut_error_map(merged, baseline, fresh,
                        dropped_scripts=set(invalidation["dropped"]),
                        removed_scripts=removed, ran=ran)
    # SEE-1631 §SPEC-016：gherkin 臂增量腿——只重跑失效 feature（与
    # gut_full 同粒度），其余 feature 原样继承；templates 为 attr 模板
    # （与 gut 重跑同一插桩文本单源）。
    invalidation, gherkin_rerun, gherkin_dropped, fresh_gherkin, \
        gh_executions, gh_exec_s, merged_gherkin, arm_invalid_reason, \
        gh_comparison = _gherkin_renewal_section(
            baseline, root, arm_targets, recipe, classes, invalidation,
            removed, plan, timeout_s, attribution_causal)
    # SEE-1631 §SPEC-025：verdict 表守恒——重跑身份按新执行结果重算
    # （脚本级执行账 out 解析失败名），未重跑身份原样继承，删除剔除。
    merged_verdicts, merge_collisions, gh_disclosure = _merge_plan_verdicts(
        baseline, root, classes, ran, rerun, invalidation["dropped"],
        removed, fresh_gherkin, gh_executions, gherkin_rerun,
        gherkin_dropped, merged, merged_gherkin, legacy_families,
        arm_invalid_reason, gh_comparison=gh_comparison)
    # §SPEC-050 GUT 腿对照：基线绿、本轮红的脚本多跑一次不插桩 GUT
    # （无新红零额外进程）；对照结果路由 + 台账随产物。
    gut_cmp, gut_cmp_draft = _gut_leg_uninstrumented(
        root, recipe, merged_verdicts, baseline, rerun, timeout_s)
    # §SPEC-057：feature 腿对照绿的声明草稿经 `_verdict_gherkin_rerun`
    # 的 disclosure 接上（此前调用点丢弃返回值 → 草稿缺席）；两腿同轮
    # 都有草稿时合在同一 `suspected_intolerance_draft` 键下。
    suspected_draft = list(gut_cmp_draft or []) + \
        list(gh_disclosure.get("draft") or [])
    artifact = _build_increment_artifact(
        baseline, merged, recipe, root, classes,
        sorted(rerun), invalidation, since_full, arm_exec_s,
        executions, merged_gherkin=merged_gherkin,
        gh_exec_s=gh_exec_s, gh_executions=gh_executions,
        merged_verdicts=merged_verdicts, merge_collisions=merge_collisions,
        gherkin_arm_full_reason=plan.feature_arm_full_reason,
        gherkin_arm_invalid_reason=arm_invalid_reason,
        gut_excluded_tests=gut_excluded,
        gh_uninstrumented=gh_comparison, gut_uninstrumented=gut_cmp,
        suspected_draft=suspected_draft)
    return _increment_emit(root, out_path, artifact, merged, classes, rerun,
                           invalidation, arm_exec_s, t0)
def _fallback_reason(hash_ok: bool, classes: dict, since_full: int,
                     calibration_every: int, ratio: float,
                     ratio_cap: float) -> str:
    """GUT 侧回退候选链（C3-R32 §1.4：类内顺序沿现值 hash > 新增生产
    文件 > 校准 > gut 上限；feature 侧仲裁在 `map_plan.decide`——早退
    链删除，「校准到期 + feature 超限」现在能拿到校准原因，C-8）。"""
    if not hash_ok:
        return "hash_mismatch_fallback"
    if classes["prod_new"] or classes.get("content_new"):
        # 因素表第 2 行：生产内容新增（含非脚本内容）无基线边、不猜失效面
        # → 具名全量回退（C3-R9 Owner 裁定：修改走增量、新增仍全量）
        return "new_prod_file_fallback"
    if since_full >= calibration_every:
        return "calibration_due_fallback"
    if ratio > ratio_cap:
        return "rerun_surface_too_large_fallback"
    return "incremental"

def _run_increment_arm(root: Path, target_files: list[str], recipe: dict,
                       rerun: set[str], timeout_s: int,
                       causal: bool) -> tuple[float, dict, list[dict],
                                              dict[str, dict[int, str]]]:
    """在插桩副本上只跑 rerun 脚本，读回归属证据并聚合成臂级映射。
    返回 (读回+聚合秒数, fresh 边/行事实集, 逐脚本执行结果, fid_by_line_by_rel)
    ——fid 行映射覆盖全部目标文件（模板面），供合并侧派生视图单源重算。"""
    templates = prepare_attr_templates(root, target_files, recipe, causal)
    gut_dirs = list(recipe["gut_face"].get("dirs") or [])
    run_uuid = make_run_uuid()
    results, xdg_homes = execute_rerun_scripts(
        root, gut_dirs, sorted(rerun), timeout_s, templates, causal,
        run_uuid)
    t0 = time.monotonic()
    attr_by_rel = {
        rel: _read_attr_merged(root, run_uuid, rel, xdg_homes)
        for rel in templates}
    registries = _read_registries(root, run_uuid, xdg_homes)
    # §SPEC-018（工作项 J-R8）：续新腿的报错记录（重跑测试的报错面增量；
    # attr/registry 已消费各自文件，error sink 不同名不受影响；xdg 将被
    # 本函数清理，必须在此读）。
    from .shadowio import _read_error_sinks
    gut_err_recs = _read_error_sinks(root, run_uuid, xdg_homes,
                                     consume=False)
    fid_by_line_by_rel = {rel: _fid_by_line_from_registry(it["registry"])
                          for rel, it in templates.items()}
    arm_map = build_attribution_map(
        "increment", attr_by_rel, registries,
        probe_lines_by_rel={rel: it["probe_lines"]
                            for rel, it in templates.items()},
        block_map_by_rel={rel: it["block_map"]
                          for rel, it in templates.items()},
        fid_by_line_by_rel=fid_by_line_by_rel)
    from .shadowio import force_rmtree

    for xdg in xdg_homes:
        force_rmtree(Path(xdg), "increment gut xdg")
    arm_map["gut_errors_records"] = gut_err_recs
    return (round(time.monotonic() - t0, 3), _group_fresh_edges(arm_map),
            results, fid_by_line_by_rel)

def _group_fresh_edges(inc_arm: dict) -> dict:
    out = {}
    for key in _FWD_KEYS + _LINE_KEYS:
        out[key] = {k: {r: list(ls) for r, ls in v.items()}
                    if key in _LINE_KEYS else list(v)
                    for k, v in (inc_arm.get(key) or {}).items()}
    # §SPEC-018（J-R8 / SEE-1733 ①g DEF-5 / SEE-1738）：续新腿的报错记录
    # 随 fresh 边事实集上行，**三态原样**——None（sink 缺席/解析不出 =
    # 不可得）不得折成已知空集 []（J-R14 假击杀方向：缺掉的预期报错会被
    # 当成「跑干净」清掉）；[] = 已知空集；有记录 = 记录列表原样上行。
    recs = inc_arm.get("gut_errors_records")
    out["gut_errors_records"] = None if recs is None else list(recs)
    return out


def _land_gut_error_map(merged: dict, baseline: dict, fresh: dict, *,
                        dropped_scripts: "set[str]",
                        removed_scripts: "set[str]",
                        ran: "list[dict]") -> None:
    """§SPEC-018（J-R8）/ DEF-5 / SEE-1738：合并后的报错面落到 gut_full
    臂（增量续新的落键点单源）。

    合并结果 None（不可得）时**不写键**并清掉旧键——契约只有两种合法
    形态（字典（含已知空集 {}）/ 键缺席（不可得）），null 是未定义第三
    态；带 null 的旧图续新后也清掉，读侧一律按「键缺席 = 不可得」退回。
    其余情形写字典（含已知空集 {}）。"""
    from ..mutation.error_diff import merge_gut_error_map
    merged_gut_errors = merge_gut_error_map(
        baseline.get("arms", {}).get("gut_full", {}).get("gut_errors"),
        fresh.get("gut_errors_records"),
        dropped_scripts=dropped_scripts,
        removed_scripts=removed_scripts,
        rerun_scripts={e.get("script") for e in ran if e.get("script")})
    if merged_gut_errors is None:
        merged.pop("gut_errors", None)
    else:
        merged["gut_errors"] = merged_gut_errors

def _strip_lines_by_rel(by_ident: "dict | None",
                        removed_rels: set[str]) -> dict:
    """行事实剔除已删除生产文件的边（行列表 sorted 拷贝，身份原序保留）。"""
    return {i: {r: sorted(ls) for r, ls in by_rel.items()
                if r not in removed_rels}
            for i, by_rel in (by_ident or {}).items()}


def _strip_fids_by_rel(by_ident: "dict | None",
                       removed_rels: set[str]) -> dict:
    """fn 视图剔除已删除生产文件的 fid（fid 列表 sorted 拷贝）。"""
    return {i: sorted(f for f in (fids or [])
                      if _fid_file_of(f) not in removed_rels)
            for i, fids in (by_ident or {}).items()}


def _dropping_empty(mapping: dict) -> dict:
    """丢弃空值条目（列表/字典视图共用的收尾过滤，顺序保留）。"""
    return {k: v for k, v in mapping.items() if v}


def _file_lists_dropping_empty(by_ident: "dict | None",
                               removed_rels: set[str]) -> dict:
    """file 列表剔除已删除生产文件并丢弃空列表身份（与既有全量口径一致）。"""
    stripped = {i: sorted(f for f in (files or [])
                          if f not in removed_rels)
                for i, files in (by_ident or {}).items()}
    return _dropping_empty(stripped)


def _rel_keyed_dropping_removed(mapping: "dict | None",
                                removed_rels: set[str]) -> dict:
    """rel 键视图（file_to_* / line_to_*）剔除已删除生产文件的键。"""
    return {r: v for r, v in (mapping or {}).items()
            if r not in removed_rels}


def _carried_gherkin_arm(baseline: dict,
                         removed_rels: set[str]) -> "dict | None":
    """SEE-1631 §SPEC-004：增量产物的 gherkin 臂继承（无 feature 失效面）。

    身份稳定原样继承；已删除生产文件的边全视图剔除（行事实/file 反查/
    fn 视图/feature 视图/计数），不残留死边。基线无 gherkin 臂 → None
    （arms.gherkin 键不出场，X56：不凭空造臂）；基线 disabled 占位
    （空 dict）→ {} 原样保留（R8c：E+ 但为 {}，状态保持 disabled 9 键）。"""
    garm = (baseline.get("arms") or {}).get("gherkin")
    if not isinstance(garm, dict):
        return None
    if not garm:
        # R8c/X24：disabled 占位臂原样保留空 dict（不做剔除加工）
        return {}
    out = {k: v for k, v in garm.items()
           if k not in ("test_to_lines", "script_to_lines", "line_to_tests",
                        "test_to_files", "script_to_files", "file_to_tests",
                        "file_to_scripts", "test_to_functions",
                        "script_to_functions", "feature_to_lines",
                        "line_to_features")}

    test_to_lines = _strip_lines_by_rel(garm.get("test_to_lines"),
                                        removed_rels)
    script_to_lines = _strip_lines_by_rel(garm.get("script_to_lines"),
                                          removed_rels)
    test_to_files = _file_lists_dropping_empty(garm.get("test_to_files"),
                                               removed_rels)
    script_to_files = _file_lists_dropping_empty(garm.get("script_to_files"),
                                                 removed_rels)
    file_to_tests = _rel_keyed_dropping_removed(garm.get("file_to_tests"),
                                                removed_rels)
    file_to_scripts = _rel_keyed_dropping_removed(garm.get("file_to_scripts"),
                                                  removed_rels)
    test_to_functions = _dropping_empty(
        _strip_fids_by_rel(garm.get("test_to_functions"), removed_rels))
    script_to_functions = _dropping_empty(
        _strip_fids_by_rel(garm.get("script_to_functions"), removed_rels))
    line_to_tests = _rel_keyed_dropping_removed(garm.get("line_to_tests"),
                                                removed_rels)
    feature_to_lines = _dropping_empty(
        _strip_lines_by_rel(garm.get("feature_to_lines"), removed_rels))
    line_to_features = _rel_keyed_dropping_removed(
        garm.get("line_to_features"), removed_rels)
    out.update({
        "test_to_lines": test_to_lines, "script_to_lines": script_to_lines,
        "line_to_tests": line_to_tests,
        "test_to_files": test_to_files, "script_to_files": script_to_files,
        "file_to_tests": file_to_tests, "file_to_scripts": file_to_scripts,
        "test_to_functions": test_to_functions,
        "script_to_functions": script_to_functions,
        "feature_to_lines": feature_to_lines,
        "line_to_features": line_to_features,
        "pairs": sum(len(v) for v in test_to_files.values()),
        "script_pairs": sum(len(v) for v in script_to_files.values()),
        "function_pairs": sum(len(v) for v in test_to_functions.values()),
        "line_pairs": sum(len(ls) for by_rel in test_to_lines.values()
                          for ls in by_rel.values()),
        "script_line_pairs": sum(len(ls) for by_rel in script_to_lines.values()
                                 for ls in by_rel.values()),
    })
    return out


def _effective_targets(baseline: dict, root: Path,
                       removed: set[str]) -> list[str]:
    """SEE-1610 §SPEC-N1：target 面剔除已删除文件（abs/rel 双形态匹配——
    target_files 存储格式随入口不同）。"""
    removed_abs = {str((root / r).resolve()) for r in removed}
    return [t for t in (baseline.get("target_files")
                        or sorted((baseline.get("file_sha256") or {})))
            if t not in removed and str(Path(t).resolve()) not in removed_abs]


def _increment_arms_block(baseline: dict, merged: dict, classes: dict,
                          carried_gherkin: "dict | None") -> dict:
    """arms 块：gut_full 保守并集 + gherkin 臂按存在性出场。

    SEE-1610 D1：增量产物无法重测未归属事件——保守并集（基线名单
    ∪ 本轮变更/新增文件）供 test 筛选闭包整文件面判定。
    SEE-1631 §SPEC-016：gherkin 臂 feature 粒度增量——重跑键整体替换、
    其余原样继承（不因增量被静默清空）；超比例上限才具名整臂回退
    （行事实由全脸重建重绑）。"""
    arms: dict = {"gut_full": {
        **merged,
        "unattributed_files": sorted(
            set((baseline.get("arms", {}).get("gut_full") or {})
                .get("unattributed_files") or [])
            | set(classes.get("prod_changed") or [])
            | set(classes.get("prod_new") or []))}}
    if carried_gherkin is not None:
        # C3-R32（R8c/X24）：disabled 占位臂 = 空 dict 原样出场（None =
        # 基线无臂，键不出场）；部分合并/整臂替换/纯继承按各自档出场。
        arms["gherkin"] = carried_gherkin
    return arms

def _drop_removed_test_identities(merged: dict, dropped_rels: set,
                                  dead_bases: "set[str] | None") -> None:
    """C3-R24（N1）：删除测试脚本按完整路径身份剔除；升级过渡旧 basename
    键仅整族已删才剔除（幸存在场保留，改写/披露归
    _canonical_verdict_dedup）。"""
    for ident in list(merged):
        sc = str(ident).partition("::")[0]
        if sc.startswith("gherkin://"):
            continue
        if sc.startswith("res://"):
            if sc[len("res://"):] in dropped_rels:
                del merged[ident]
        elif dead_bases and Path(sc).name in dead_bases:
            del merged[ident]


def _verdict_drop_removed(merged: dict, dropped_scripts: set,
                          removed_rels: set,
                          legacy_families: "dict | None" = None) -> None:
    """§SPEC-025：删除剔除——删除测试脚本按**完整路径身份**精确生效
    （C3-R24/N1：同名幸存者不受牵连）；删除生产文件（res:// rel）触达
    的身份从表中删除。"""
    dropped_rels = set(dropped_scripts or set())
    dead_bases = {base for base, (dead, _surv)
                  in (legacy_families or {}).items() if dead} or None
    _drop_removed_test_identities(merged, dropped_rels, dead_bases)
    for rel in removed_rels or set():
        for ident in list(merged):
            sc = str(ident).split("::", 1)[0]
            if sc.startswith("res://") and sc[len("res://"):] == rel:
                del merged[ident]


def _is_rerun_timeout(r: dict) -> bool:
    """§SPEC-047：超时是另一种语义（按名排除、旧行判定继承），与「没
    跑成」分流。L-P：只看结构化 `error_kind`（产品内唯一生产者
    `_rerun_one`）；「error 文本含 timed out」的旧分支无产品生产者，
    已清理。"""
    return r.get("error_kind") == "timeout"


def _rerun_launch_failure(r: dict) -> "dict | None":
    """「没跑成」形态 (i)：引擎拉起失败 / rc 缺失 / 执行异常（超时除外
    ——已在调用方按名排除）。None = 不是拉起失败。"""
    err = r.get("error")
    if err or r.get("rc") is None:
        return {"shape": "launch_or_rc_missing",
                "detail": str(err or "rc missing")}
    return None


def _rerun_evidence(r: dict) -> "tuple[set, set, set]":
    """执行证据三元组 (failing, pairs, executed)：新形态账读 `evidence`
    键；旧形态账（无 evidence 键）与 `_verdict_per_script` 同源，从完
    整输出尾部解析。"""
    ev = r.get("evidence")
    if isinstance(ev, dict):
        return ({str(x) for x in ev.get("failing") or []},
                {(str(s), str(n)) for s, n in (ev.get("pairs") or [])},
                {str(x) for x in ev.get("executed") or []})
    from ..gutexec.parse import (
        _parse_failing_tests,
        executed_script_headers,
        parse_failures_with_scripts,
    )

    text = r.get("out") or ""
    return (_parse_failing_tests(text), parse_failures_with_scripts(text),
            executed_script_headers(text))


# 「没跑成」形态 (ii)/(iii) 的披露文案（键 = shape 值）
_RERUN_NOT_RUN_DETAIL = {
    "rc_nonzero_no_failing_names":
        "rc!=0 with no parsable failing names",
    "zero_execution_evidence":
        "rc=0 with no execution evidence",
}


def _rerun_not_run_shape(rc: int, failing: set, pairs: set,
                         executed: set) -> "str | None":
    """「没跑成」形态 (ii)/(iii) 判定：rc≠0 且解析不出任何失败名、rc=0
    且零执行证据（无脚本头、无失败对、无失败名）。None = 跑成了（rc=0
    有证据，或 rc≠0 且有失败名——照旧逐名记红、分类沿基线）。"""
    if rc != 0 and not failing:
        return "rc_nonzero_no_failing_names"
    if rc == 0 and not executed and not pairs and not failing:
        return "zero_execution_evidence"
    return None


def _partition_rerun_executions(
        executions: "list[dict] | None") -> "tuple[list[dict], list[str], list[dict]]":
    """§SPEC-047：重跑脚本执行账三分离类——(ran, 超时脚本名, 没跑成账)。

    「没跑成」（续新作废）三种形态：
    - (i) launch_or_rc_missing：引擎拉起失败 / rc 缺失 / 执行异常（超时
      除外——超时是另一种语义，按名排除）；
    - (ii) rc_nonzero_no_failing_names：rc≠0 且解析不出任何失败名（含
      `Failed to load script … Parse error`）；
    - (iii) zero_execution_evidence：rc=0 且零执行证据（无脚本头、无
      失败对、无失败名）。
    「跑成了」（ran）= 其余：rc=0 有证据，或 rc≠0 且有失败名（照旧逐名
    记红、分类沿基线）。超时 → 按名排除（旧行事实与判定原样继承、
    `partial` + `excluded_tests` 披露、命令成功）。
    「没跑成」不出判定行——调用方在合并前把整轮续新作废（具名失败、
    地图字节不变）。"""
    ran: list[dict] = []
    timed_out: list[str] = []
    not_run: list[dict] = []
    for r in executions or []:
        script = str(r.get("script") or "")
        if not script:
            continue
        if _is_rerun_timeout(r):
            timed_out.append(Path(script).name)
            continue
        launch = _rerun_launch_failure(r)
        if launch is not None:
            not_run.append({"script": script, **launch})
            continue
        rc = int(r.get("rc"))
        failing, pairs, executed = _rerun_evidence(r)
        shape = _rerun_not_run_shape(rc, failing, pairs, executed)
        if shape is not None:
            not_run.append({"script": script, "shape": shape,
                            "detail": _RERUN_NOT_RUN_DETAIL[shape]})
            continue
        ran.append(r)
    return ran, timed_out, not_run


def _strip_fresh_for_excluded(fresh: dict,
                              excluded_bases: "set[str]") -> dict:
    """超时脚本（按 basename）的 fresh 身份不参与合并——旧行事实与判定
    原样继承（§SPEC-047）。`-gselect` 按名可能选中多个物理脚本：超时账
    覆盖该名的全部物理脚本，同名身份一并剥离。"""
    if not excluded_bases:
        return fresh
    out: dict = {}
    for key, view in (fresh or {}).items():
        if isinstance(view, dict):
            out[key] = {i: v for i, v in view.items()
                        if Path(str(i).split("::", 1)[0]).name
                        not in excluded_bases}
        else:
            out[key] = view
    return out


def _verdict_per_script(executions: list[dict]) -> dict:
    """重跑脚本执行账：脚本 basename → (rc, 解析失败名集, 脚本限定失败对,
    实际执行脚本头集)。C3-R23（V1）：同名碰撞下 `-gselect` 按 basename
    可能选中多个物理脚本——账必须携带脚本级证据（失败对 + 执行头）才能
    逐脚本归因，不能只按名字并集。C3-R24（N2/§SPEC-038⑥）：证据在
    截断之前从完整输出提取并随执行账保存（evidence 键），此处优先消费；
    out 允许截断只作披露，不再从尾部重解析——部分截断不得把本轮转红
    的同名前脚本记成绿。旧形态账（无 evidence 键）回退解析 out。
    §SPEC-047 前置条件：入参只含「跑成了」的账（没跑成/超时已在
    `_partition_rerun_executions` 分离——超时按名排除继承、没跑成整轮
    作废；不再把 rc 缺失/异常折成 1 保守记红）。"""
    from ..gutexec.parse import (
        _parse_failing_tests,
        executed_script_headers,
        parse_failures_with_scripts,
    )

    per_script: dict[str, tuple] = {}
    for r in executions or []:
        script = str(r.get("script") or "")
        if not script:
            continue
        b = Path(script).name
        ev = r.get("evidence")
        if isinstance(ev, dict):
            failing = {str(x) for x in ev.get("failing") or []}
            pairs = {(str(s), str(n)) for s, n in (ev.get("pairs") or [])}
            executed = {str(x) for x in ev.get("executed") or []}
        else:
            out = r.get("out") or ""
            failing = _parse_failing_tests(out)
            pairs = parse_failures_with_scripts(out)
            executed = executed_script_headers(out)
        rc_raw = r.get("rc")
        rc = int(rc_raw) if rc_raw is not None else 1
        per_script[b] = (rc, failing, pairs, executed)
    return per_script


def _script_scoped_failed(script: str, name: str, rc: int,
                          failing: "set[str]", pairs: set,
                          executed: set) -> bool:
    """C3-R23（V1）：单身份失败判定按脚本级证据归因。

    §SPEC-047 前置条件：只消费「跑成了」的账（没跑成三形态与超时已在
    `_partition_rerun_executions` 分离——没跑成整轮续新作废、不出判定
    行；超时按名排除继承原判定）。原 N6 保守判红落点（第五形态 rc=0
    零执行证据、rc≠0 无失败名的 `(rc != 0)` 兜底）随该语义退役。

    - script 是完整 `res://` 路径且运行流带脚本头：只有它自己的失败对
      判红；Run Summary 通配仅在无任何具体脚本证据时按失败名集判红
      （摘要段是运行流的复制，具体证据在场时不得外溢到同名脚本）；有
      失败对但该名字无任何失败对时取保守方向——失败名集在场即红
      （C3-R24/N4：两套解析器不一致不得记绿）；其余 → 绿；
    - 无脚本头（旧形态/输出截断只剩摘要）或裸 basename 身份（升级过渡
      无法定向）：按失败名集判定（跑成了的账必有失败名或 rc=0）。"""
    if script.startswith("res://") and executed:
        if (script, name) in pairs:
            return True
        if ("*", name) in pairs:
            concrete = {n for (s, n) in pairs if s != "*"}
            return name not in concrete
        if pairs:
            return name in failing
        return name in failing
    return name in failing


def _verdict_recompute_rerun(merged: dict, per_script: dict) -> None:
    """重跑身份按脚本执行账**逐测试**重算（§SPEC-025/D8，R4）：
    失败名可解析时按名判定——通过的测试不得随脚本级 rc 整体标红；
    失败名空且 rc!=0 = 不可归因（输出不可解析/崩溃）保守整脚本红
    （不得无证据放绿）；red 分类沿基线（pre_existing 不被无依据改写
    为 new）；基线绿而本轮失败 = new。
    C3-R23（V1）：同名碰撞下按脚本头证据逐脚本归因——重跑腿未执行的
    物理脚本基线判定原样继承，不被同名脚本的执行账改写。"""
    for ident in list(merged):
        sc = str(ident).split("::", 1)[0]
        b = Path(sc).name
        acct = per_script.get(b)
        if acct is None:
            continue
        rc, failing, pairs, executed = acct
        if executed and sc.startswith("res://") and sc not in executed:
            continue
        name = str(ident).split("::", 1)[1]
        failed = _script_scoped_failed(sc, name, rc, failing, pairs,
                                       executed)
        if not failed:
            merged[ident] = {"verdict": "green"}
            continue
        prior = merged.get(ident) or {}
        cls = (prior.get("classification")
               if prior.get("verdict") == "red" else None) \
            or "new"
        merged[ident] = {"verdict": "red", "classification": cls,
                         "script": prior.get("script") or sc}


def _drop_gherkin_dropped(merged: dict, gherkin_dropped: set) -> None:
    """§SPEC-028：gherkin_dropped 的 feature 身份从表剔除（零行为拆分）。"""
    if not gherkin_dropped:
        return
    from .attribution import _gherkin_feature_of

    for ident in list(merged):
        if _gherkin_feature_of(str(ident)) in gherkin_dropped:
            del merged[ident]


def _gherkin_rerun_all_passed(fresh_gherkin: dict) -> bool:
    """§SPEC-028：重跑腿**全部**执行账判定——任一 rc!=0 都算失败
    （多分片/多 rep 各算一账）；零执行账 = 失败（不落 green）。
    C3-R26（D2）第五形态：rc=0 且零 scenario 执行证据（执行脚本头
    空集——GUT 空收集/解析失败零测试执行）= 不可归因，不得按 rc==0
    放绿；缺 `executed_scripts` 键的旧形态账按既有 rc 口径（不回溯）。"""
    execs = fresh_gherkin.get("executions") or []
    # rc=0 是合法成功值——falsy 陷阱（`0 or 1`）会把成功当失败
    return bool(execs) and all(
        int(r.get("rc") if r.get("rc") is not None else 1) == 0
        for r in execs) and all(
        r.get("executed_scripts") is None or r.get("executed_scripts")
        for r in execs)


def _gherkin_failing_tests(fresh_gherkin: dict) -> "set[str] | None":
    """§SPEC-025/D8（R4）·C3-R27（D3）：重跑腿逐名失败名集合——与规范
    身份第二段**同一命名空间**（编译测试名；全部执行账并集——多分片/
    多 rep 任一失败都算）。执行账带 `failing_tests`（截断前
    `_parse_failing_tests` 提取）时返回该集合；缺席（旧形态账）返回
    None = 无法归因，调用方保守整键处理。执行账的 `failing_scenarios`
    是 scenario 名（`scenario_of_test` 桥回写），与身份段不同命名空间
    ——不得在此比对（D3 根因：两空间永不相等，失败场景被强制 green
    且增量路径无法恢复）。"""
    failing: set[str] = set()
    seen = False
    for r in (fresh_gherkin.get("executions") or []):
        ft = r.get("failing_tests")
        if ft is None:
            continue
        seen = True
        failing |= {str(x) for x in ft}
    return failing if seen else None


def _gherkin_leg_exec_source(fresh_gherkin: "dict | None",
                             gh_executions: "list[dict] | None"
                             ) -> "dict | None":
    """§SPEC-028/D14（R5）：gherkin 腿执行账来源（failing_scenarios 所在
    ——fresh_gherkin 臂字典无 executions 键，真实 map-update 路径此前整
    腿保守红）。"""
    gh_leg_execs = list(gh_executions or [])
    if fresh_gherkin is not None and not gh_leg_execs:
        gh_leg_execs = list(fresh_gherkin.get("executions") or [])
    if gh_leg_execs or fresh_gherkin is not None:
        return {"executions": gh_leg_execs}
    return None

def _verdict_gherkin_rerun(merged: dict, fresh_gherkin: dict,
                           gherkin_rerun: set,
                           identities: "list[str] | None" = None,
                           comparison: "dict | None" = None
                           ) -> "dict | None":
    """gherkin 重跑键（feature_changed/new）：**逐名**按重跑腿**全部**
    执行账判定（多分片/多 rep 任一失败都算失败）——失败名与身份第二段
    **同一命名空间**（编译测试名 `failing_tests`，C3-R27/D3；执行账的
    `failing_scenarios` 是 scenario 名命名空间，不在此比对）：通过身份
    green（不得随 feature 级 rc 整体标红）；失败或不一致 → red，分类沿
    基线（pre_existing/suspected_intolerant 保持 §SPEC-017 车道，基线绿
    而失败 = new）。失败名缺失（旧形态账）**或空集**（腿失败但零可归因
    名——不可归因）保守整键红（N6）。`gherkin_dropped` 的剔除由
    `_merged_test_verdicts` 无条件消费（D9）。`identities`（C3-R28/D5）：
    重跑臂的规范身份清单——新 feature 的身份不在基线表，按腿账补表
    （§SPEC-025 语义完备性：新增 feature 的判定必须进表）。"""
    from .attribution import _gherkin_feature_of

    gh_ok = _gherkin_rerun_all_passed(fresh_gherkin)
    failing_tests = _gherkin_failing_tests(fresh_gherkin)
    # §SPEC-050：对照结果三路路由——green → suspected_intolerant +
    # 声明草稿；red → 保持红、分类沿基线；no_evidence → 保持红 + 具名披露
    cmp_green, cmp_no_ev = _gherkin_comparison_sets(comparison)
    disclosure: dict = {"draft": [], "no_evidence": sorted(cmp_no_ev)}
    idents = [i for i in (identities or []) if i not in merged] \
        + list(merged)
    for ident in idents:
        key = _gherkin_feature_of(str(ident))
        if key is None or key not in gherkin_rerun:
            continue
        if gh_ok:
            merged[ident] = {"verdict": "green"}
            continue
        # 失败腿：编译测试名（身份第二段，`failing_tests` 同命名空间）
        # 逐名判定（通过的测试名不标红）；失败名缺失（旧形态账）**或
        # 空集**（腿失败但零可归因名——不可归因）都保守整键红（C3-R25/N6：
        # 不得按空集逐名放绿，与 gut 腿「rc!=0 无失败名 = 保守红」对齐）。
        test_name = str(ident).split("::", 1)[1] \
            if "::" in str(ident) else ""
        failed = (not failing_tests) or test_name in failing_tests
        if not failed:
            merged[ident] = {"verdict": "green"}
            continue
        prior = merged.get(ident) or {}
        merged[ident] = _gherkin_rerun_red_record(
            str(ident), test_name, prior, key, cmp_green, disclosure)
    return disclosure


def _gherkin_comparison_sets(comparison: "dict | None") -> "tuple[set, set]":
    """§SPEC-050 对照结果集——green（疑似不耐受）与 no_evidence（具名
    披露）；对照账缺席/键缺席按空集。"""
    return (set((comparison or {}).get("green") or ()),
            set((comparison or {}).get("no_evidence") or ()))


def _gherkin_rerun_red_record(ident: str, test_name: str, prior: dict,
                              key: str, cmp_green: set,
                              disclosure: dict) -> dict:
    """失败身份的判定行构造（`_verdict_gherkin_rerun` 的红档单源）：
    对照绿 → `suspected_intolerant` + 声明草稿（§SPEC-050：不插桩对照
    绿 = 疑似插桩不耐受，具名车道）；其余分类沿基线（pre_existing /
    suspected_intolerant 保持既有车道，基线绿而失败 = new）。"""
    script = prior.get("script") or str(ident).split("::", 1)[0]
    if key in cmp_green:
        disclosure["draft"].append({
            "script": str(ident).split("::", 1)[0], "name": test_name,
            "reason": "uninstrumented comparison green while "
                      "attribution-instrumented red (feature "
                      "increment leg)"})
        return {"verdict": "red",
                "classification": "suspected_intolerant",
                "script": script}
    cls = (prior.get("classification")
           if prior.get("verdict") == "red" else None) or "new"
    return {"verdict": "red", "classification": cls, "script": script}


def _verdict_identity_index(
        tests_face: "dict[str, str] | None",
        arm_identities: "list[str] | None") -> "tuple[dict, dict]":
    """脚本 basename → res:// 完整路径表 与 basename → 宇宙身份表。"""
    tests_by_base: dict[str, list[str]] = {}
    for rel in (tests_face or {}):
        base = Path(rel).name
        tests_by_base.setdefault(base, []).append("res://" + rel)
    idents_by_base: dict[str, list[str]] = {}
    for ident in arm_identities or []:
        sc, _, nm = str(ident).partition("::")
        if nm:
            idents_by_base.setdefault(Path(sc).name,
                                      []).append(str(ident))
    return tests_by_base, idents_by_base


def _verdict_case_a_concrete(merged: dict, full_paths: "list[str]",
                             pairs: set) -> "set[str]":
    """Case A 具体归因腿：脚本头证据在场时按 (script, name) 建规范形态
    red；摘要通配（无具体证据的失败名）保守全路径红。返回已归因名集。"""
    concrete = sorted({(s, n) for (s, n) in pairs if s != "*"})
    concrete_names = {n for _s, n in concrete}
    wild = sorted({n for (s, n) in pairs if s == "*"} - concrete_names)
    for (s, n) in concrete:
        ident = f"{s}::{n}"
        if ident not in merged:
            merged[ident] = {"verdict": "red", "classification": "new",
                             "script": s}
    for n in wild:
        for fp in full_paths:
            ident = f"{Path(fp).name}::{n}"
            if ident not in merged:
                merged[ident] = {"verdict": "red", "classification": "new",
                                 "script": fp}
    return concrete_names | set(wild)


def _verdict_case_a_failures(merged: dict, full_paths: "list[str]",
                             failing: "set[str]", pairs: set,
                             executed: set) -> None:
    """Case A：执行账失败名（宇宙外身份）→ red 进表。C3-R23（V1）：有
    脚本头证据按 (script, name) 具体归因——同名碰撞下不再给未失败的
    另一目录同名脚本凭空建红；Run Summary 通配（无具体证据）与无头
    （旧输出形态）失败名保守全路径红。"""
    if executed and pairs:
        attributed = _verdict_case_a_concrete(merged, full_paths, pairs)
        residual = [n for n in sorted(failing) if n not in attributed]
    else:
        residual = sorted(failing)
    for fp in full_paths:
        base = Path(fp).name
        for name in residual:
            ident = f"{base}::{name}"
            if ident not in merged:
                merged[ident] = {"verdict": "red",
                                 "classification": "new",
                                 "script": fp}


def _verdict_add_new_identities(merged: dict, per_script: dict,
                                rerun_scripts: "set[str]",
                                tests_face: "dict[str, str] | None",
                                arm_identities: "list[str] | None") -> None:
    """重跑脚本里的新身份进判定表（§SPEC-025 宇宙覆盖 + C3-R6 Case A/B）。

    绿：行事实宇宙（merged.test_to_lines）里基线表没有的新身份 →
    `{"verdict": "green"}`（C3-R7：判定表必须覆盖行事实宇宙——通过测试
    不得从产物消失；51de7e3 行为恢复）。红：执行账（per_script 解析的
    失败名）→ red——不触达产品代码的测试没有归属事实（Case A）也要进表；
    `script` 字段 = `res://` 完整路径（`tests_face` 按 basename 反查——
    与全量建图条目同形态，物理跳过按完整路径命中；C3-R6 Case B）。"""
    tests_by_base, idents_by_base = _verdict_identity_index(
        tests_face, arm_identities)

    for script_base, (rc, failing, pairs, executed) in per_script.items():
        if script_base not in rerun_scripts:
            continue
        full_paths = tests_by_base.get(script_base, [])
        full = full_paths[0] if full_paths else None
        # 宇宙新身份：逐测试判定（与 _verdict_recompute_rerun 同口径——
        # 失败名可解析时只看 name in failing，脚本内其余通过测试记 green；
        # 全部不可解析（无失败名且 rc!=0）才整脚本保守红。C3-R8 退回2：
        # 此前 rc!=0 把同脚本其余新身份全记红 → mutation 把可杀的 mutant
        # 报成存活。C3-R23（V1）：同名碰撞按脚本级证据归因；重跑腿未
        # 执行的物理脚本不凭空补表（基线继承面负责）
        for ident in idents_by_base.get(script_base, []):
            if ident in merged:
                continue
            sc = str(ident).partition("::")[0]
            name = str(ident).partition("::")[2]
            if executed and sc.startswith("res://") and sc not in executed:
                continue
            failed = _script_scoped_failed(sc, name, rc, failing, pairs,
                                           executed)
            if not failed:
                merged[ident] = {"verdict": "green"}
            else:
                # script 字段 = 身份自己的完整路径（V1：同名碰撞下
                # full_paths[0] 是另一个目录的脚本，不得张冠李戴）
                merged[ident] = {"verdict": "red",
                                 "classification": "new",
                                 "script": (sc if sc.startswith("res://")
                                            else (full or sc))}
        # 执行账失败名（宇宙外身份，Case A）→ red（归因见
        # _verdict_case_a_failures）
        _verdict_case_a_failures(merged, full_paths, failing, pairs,
                                 executed)


def _merged_test_verdicts(baseline: dict, executions: list[dict],
                          rerun_scripts: set[str],
                          dropped_scripts: set[str],
                          removed_rels: set[str],
                          fresh_gherkin: "dict | None",
                          gherkin_rerun: set[str],
                          gherkin_dropped: set[str],
                          tests_face: "dict[str, str] | None" = None,
                          arm_identities: "list[str] | None" = None,
                          collisions: "list[dict] | None" = None,
                          legacy_families: "dict | None" = None,
                          gherkin_identities: "list[str] | None" = None,
                          gh_comparison: "dict | None" = None,
                          gh_disclosure_out: "dict | None" = None
                          ) -> "dict | None":
    """§SPEC-025：增量 verdict 表合并（重跑重算 / 未重跑继承 / 删除剔除）。

    - 基线表原样继承（未重跑身份逐位不变）；
    - 重跑脚本的身份按脚本执行账重算：rc==0 且无解析失败名 → green；
      有失败名 → red/new（增量形态新树的失败如实记 new）；
    - gherkin 重跑键（feature_changed/new）随重跑腿执行账逐名重算
      （C3-R27/D3：按与身份段同命名空间的编译测试名 `failing_tests`——
      通过 green，失败 red 分类沿基线，失败名缺失或空集保守整键红 N6）；
    - 删除测试脚本（完整路径身份，C3-R24/N1）与删除生产文件触达的
      身份剔除。
    C3-R22（D4）：规范身份去重——升级过渡（旧 basename 形态基线 × 新
    res:// 形态身份）的同物理测试双键并存剔除（删旧留新 + 具名披露）。
    `legacy_families`（C3-R24/§SPEC-038⑤）＝删除面升级过渡家族态；
    缺省时按 (dropped_scripts, tests_face) 现算。
    基线无表（旧产物）→ None（消费方按缺表具名 fail-loud）。"""
    base = baseline.get("test_verdicts")
    if not isinstance(base, dict):
        return None
    families = legacy_families
    if families is None:
        families = _legacy_family_state(dropped_scripts, tests_face)
    merged = dict(base)
    _verdict_drop_removed(merged, dropped_scripts, removed_rels, families)
    # §SPEC-028/D9（R4）：gherkin_dropped 剔除无条件消费——只删不重跑的
    # 轮次（fresh_gherkin=None）同样必须剔除（C2-R3 曾把它锁在
    # fresh_gherkin 门内，真实 map-update 端到端未生效）。
    _drop_gherkin_dropped(merged, gherkin_dropped)
    per_script = _verdict_per_script(executions)
    _verdict_recompute_rerun(merged, per_script)
    _verdict_add_new_identities(merged, per_script, rerun_scripts,
                               tests_face, arm_identities)
    if fresh_gherkin is not None:
        gh_disclosure = _verdict_gherkin_rerun(
            merged, fresh_gherkin, gherkin_rerun,
            identities=gherkin_identities, comparison=gh_comparison)
        if gh_disclosure_out is not None:
            # §SPEC-057：对照绿 feature 的红场景声明草稿经此接上产物
            # （此前调用点丢弃返回值 → suspected_intolerance_draft 缺席）
            gh_disclosure_out.update(gh_disclosure)
    _canonical_verdict_dedup(merged, tests_face, arm_identities, collisions,
                             legacy_families=families)
    return merged


def _rerun_error_disclosure(executions: "list[dict] | None") -> "list[dict]":
    """C3-R25（N6）/C3-R26（D2）披露键：执行异常与不可归因账的具名披露
    （超时 / 拉起失败 / rc 缺失 / rc=0 且零执行证据）。§SPEC-047 起对应
    脚本的处置是「没跑成 = 续新作废（不出判定行）」与「超时 = 按名排除
    （判定原样继承）」——本列表只作执行证据披露，不再承载判定语义。"""
    out: "list[dict]" = []
    for r in executions or []:
        script = str(r.get("script") or "")
        err = r.get("error")
        if err or r.get("rc") is None:
            out.append({"script": script,
                        "error": str(err or "rc missing")})
            continue
        ev = r.get("evidence")
        if (int(r.get("rc") or 0) == 0 and isinstance(ev, dict)
                and not (ev.get("executed") or ev.get("pairs")
                         or ev.get("failing"))):
            out.append({"script": script,
                        "error": "unattributable: rc=0 with zero "
                                 "execution evidence (no script headers, "
                                 "no failure pairs, no failing names)"})
    return out


def _resolve_merged_none_arm(baseline: dict, removed: set,
                             gherkin_dropped: "set | None"
                             ) -> "dict | None":
    """§SPEC-059f（FR-6）：merged_gherkin 为 None 时的继承解析（tidy 先例
    的零行为拆分——`_gherkin_carry_and_state` 的合并为空分支独立成函数）。

    基线有真值臂而合并结果为空时，回落与否由「删除键是否触及基线臂
    feature 键」判定——触及（删光全部 feature 等）= 合并已判定臂出场
    （决策表 R9：删除键移除、0 行），不得回落继承基线臂（已删 feature
    的幽灵臂会留到下一次全量重建）；未触及（纯重跑/继承轮腿未产出行
    事实——重跑键的旧行事实全被换出面）→ §SPEC-004 原样继承不变。
    基线无臂 / disabled 占位（真值 dict 之外）回落语义照旧（X56 不凭空
    造臂 / R8c 占位原样保留）。"""
    base_arm = (baseline.get("arms") or {}).get("gherkin")
    if not (isinstance(base_arm, dict) and base_arm):
        return _carried_gherkin_arm(baseline, removed)
    dropped = set(gherkin_dropped or ())
    arm_keys = set(base_arm.get("feature_to_lines") or {})
    if dropped & arm_keys:
        return None
    return _carried_gherkin_arm(baseline, removed)


def _gherkin_carry_and_state(baseline: dict, removed: set,
                             merged_gherkin: "dict | None",
                             merged_verdicts: "dict | None",
                             gherkin_arm_full_reason: "str | None",
                             gherkin_arm_invalid_reason: "str | None",
                             gherkin_dropped: "set | None" = None
                             ) -> "tuple[dict | None, dict | None, dict]":
    """feature 臂继承解析 + arms_state 单源装配（原样搬动的三段）：
    carried 解析（invalid 臂行事实不出场）、判定表 gherkin 行剥离、
    I1 四档装配（整臂替换的证据键从腿账取出——`leg_evidence` 由腿内
    同一读回函数现算，随整臂进场、装配期剥离，不进产物 arms 块）。"""
    # SEE-1631 §SPEC-016：gherkin 臂继承（merged_gherkin None = 基线无
    # gherkin 臂，arms.gherkin 键不出场）；删除生产文件触达的 gherkin 边
    # 同步 purge。
    # C3-R31（决策 25/§SPEC-039）：feature 臂本轮 invalid → 行事实不出场
    # （arms.gherkin 缺省、判定表无 gherkin:// 行），GUT 臂原样继承。
    # §SPEC-059f（FR-6）：合并为空的回落解析单点在
    # `_resolve_merged_none_arm`（删除键触及基线臂 → 臂出场不回落；
    # 未触及 → §SPEC-004 原样继承；基线无臂/占位照旧）。
    carried_gherkin = merged_gherkin
    if carried_gherkin is None:
        carried_gherkin = _resolve_merged_none_arm(baseline, removed,
                                                   gherkin_dropped)
    if gherkin_arm_invalid_reason:
        carried_gherkin = None
    # C3-R31（§SPEC-039）：判定表无 gherkin:// 行——invalid 臂的判定
    # 不出场（装配点保证产物形态，任一调用方一致）。
    merged_verdicts = merged_verdicts if merged_verdicts is not None else \
        dict(baseline.get("test_verdicts") or {})
    if gherkin_arm_invalid_reason:
        merged_verdicts = {k: v for k, v in merged_verdicts.items()
                           if not str(k).startswith("gherkin://")}
    # C3-R32（I1/C-3）：arms_state.gherkin 单源装配（§2.4 四档）。
    leg_evidence = None
    if gherkin_arm_full_reason and not gherkin_arm_invalid_reason and \
            isinstance(carried_gherkin, dict):
        leg_evidence = carried_gherkin.pop("leg_evidence", None)
    gh_state_out = _assemble_gherkin_arm_state(
        baseline, carried_gherkin, invalid_reason=gherkin_arm_invalid_reason,
        leg_evidence=leg_evidence,
        whole_arm=bool(gherkin_arm_full_reason and not gherkin_arm_invalid_reason
                       and carried_gherkin))
    return carried_gherkin, merged_verdicts, gh_state_out


def _gut_leg_uninstrumented(root: Path, recipe: dict, merged_verdicts: dict,
                            baseline: dict, rerun: set, timeout_s: int
                            ) -> "tuple[dict, list]":
    """§SPEC-050 GUT 增量腿对照：重跑后出现「基线绿、本轮红」的测试的
    脚本，多跑一次不插桩 GUT；不插桩通过的新红测试记
    `suspected_intolerant`（附声明草稿），其余沿基线或记 new；没有新红的
    脚本零额外 GUT 进程。返回 (对照结果, 声明草稿)。

    §SPEC-056（QA-R13b HIGH-N1）：候选只取本轮 GUT 重跑面里的 **GUT
    脚本身份**（决策 16：完整 `res://` 路径）——`gherkin://` 等其他车道的
    红行不进对照、也不被对照结果改写（feature 腿的判定与声明草稿在
    GUT 对照之后保持不变）。"""
    from .increment_runner import (
        _apply_gut_uninstrumented, run_uninstrumented_gut_scripts,
    )

    baseline_verdicts = baseline.get("test_verdicts") or {}
    new_red_scripts: set[str] = set()
    for ident, entry in (merged_verdicts or {}).items():
        script = str(ident).split("::", 1)[0]
        if not script.startswith("res://"):
            continue  # 非 GUT 车道（feature 等）——不进 GUT 对照
        if Path(script).name not in (rerun or set()):
            continue  # 不在本轮 GUT 重跑面内
        if entry.get("verdict") != "red":
            continue
        base = baseline_verdicts.get(ident) or {}
        if base.get("verdict") == "red":
            continue
        new_red_scripts.add(Path(script).name)
    if not new_red_scripts:
        return {}, []
    gut_dirs = list(recipe.get("gut_face", {}).get("dirs") or [])
    scripts = sorted(new_red_scripts)
    comparison = run_uninstrumented_gut_scripts(root, gut_dirs, scripts,
                                                timeout_s)
    applied = _apply_gut_uninstrumented(merged_verdicts, baseline_verdicts,
                                        comparison)
    comparison["suspected"] = applied["suspected"]
    comparison["no_execution_evidence"] = applied["no_execution_evidence"]
    return comparison, applied["draft"]


def _build_increment_artifact(baseline: dict, merged: dict, recipe: dict,
                              root: Path, classes: dict, rerun_list: list[str],
                              invalidation: dict, since_full: int,
                              arm_exec_s: float,
                              executions: list[dict] | None = None,
                              merged_gherkin: "dict | None" = None,
                              gh_exec_s: float = 0.0,
                              gh_executions: "list[dict] | None" = None,
                              merged_verdicts: "dict | None" = None,
                              merge_collisions: "list[dict] | None" = None,
                              gherkin_arm_full_reason: "str | None" = None,
                              gherkin_arm_invalid_reason: "str | None" = None,
                              gut_excluded_tests: "list[str] | None" = None,
                              gh_uninstrumented: "dict | None" = None,
                              gut_uninstrumented: "dict | None" = None,
                              suspected_draft: "list | None" = None
                              ) -> dict:
    removed = set(classes.get("prod_removed") or [])
    carried_gherkin, merged_verdicts, gh_state_out = \
        _gherkin_carry_and_state(baseline, removed, merged_gherkin,
                                 merged_verdicts, gherkin_arm_full_reason,
                                 gherkin_arm_invalid_reason,
                                 gherkin_dropped=invalidation.get(
                                     "gherkin_dropped"))
    # §SPEC-048：两臂臂状态块按同一张表取值——GUT 增量（部分合并/纯
    # 继承档）= 继承基线（缺键补 None）+ `pairs` 按合并后行事实重算 +
    # 超时排除披露（§SPEC-047）。
    gut_state_out = _assemble_arm_state(
        (baseline.get("arms_state") or {}).get("gut_full"),
        pairs=int(merged.get("pairs") or 0),
        excluded_tests=(sorted(gut_excluded_tests)
                        if gut_excluded_tests else None))
    targets = _effective_targets(baseline, root, removed)
    return {
        "schema_version": ATTRIBUTION_SCHEMA,
        "report_recipe_hash": recipe["recipe_hash"],
        "recipe_hash_pristine": baseline.get("recipe_hash_pristine"),
        # C3-R28（D4）：建图时事实沿基线继承（配置面可构建性由全量重建
        # 重新写入；增量不改写）
        "recipe_buildable": baseline.get("recipe_buildable"),
        # C3-R15（定案 4/§SPEC-016）：feature 内容指纹随增量产物前进，
        # 供 status/增量的 feature 失效面对账（per-feature 重跑通道）。
        "feature_sha256": (recipe.get("gherkin_face") or {})
        .get("feature_sha256") or {},
        "project_root": str(root),
        "identity": baseline.get("identity"),
        "causal": baseline.get("causal"),
        "file_sha256": _merged_file_sha(root, baseline, classes),
        "target_files": targets,
        "tests_face": _merged_tests_face(root, baseline, classes),
        "instrumentable_lines": _merged_instrumentable_lines(root, baseline,
                                                             classes),
        # §SPEC-029 表 #5/#6（C3-R5 项1）：生产内容指纹——场景/资源/数据
        # 文本与生产 .gd 同类，增量产物必须携带（否则续新后第一条命令即
        # 报"116 new universe files"）。按当前树现算（内容变更/新增/删除
        # 同一套逻辑）。
        "production_content_sha256": _merged_production_content(
            root, baseline, classes),
        # SEE-1631 §SPEC-021/025：arms 块（tidy 拆分 _increment_arms_block）
        # + verdict 表守恒（未重跑身份原样继承、重跑身份按新执行结果重算、
        # 删除剔除；缺表 = 消费方具名 fail-loud，不得当空红集）。
        "arms": _increment_arms_block(baseline, merged, classes,
                                      carried_gherkin),
        "test_verdicts": merged_verdicts if merged_verdicts is not None
        else dict(baseline.get("test_verdicts") or {}),
        # C3-R22（D4）：升级过渡的规范身份去重披露（旧 basename 条目被
        # 规范条目替换 / 无法恢复的旧条目保留）——与全量建图的
        # identity_collisions 同键（空列表常态键在场）。
        "identity_collisions": list(merge_collisions or []),
        "arms_state": {**dict(baseline.get("arms_state") or {}),
                       "gut_full": gut_state_out,
                       **({"gherkin": gh_state_out}
                          if (carried_gherkin or gherkin_arm_invalid_reason)
                          else {})},
        "baseline_failures_meta": baseline.get("baseline_failures_meta"),
        # §SPEC-050：声明草稿随产物出报告块（空 = 键缺席，与全量路径
        # suspected_intolerance_draft 同构）
        **({"suspected_intolerance_draft": suspected_draft}
           if suspected_draft else {}),
        "notes": list(baseline.get("notes") or []),
        "increment": _increment_ledger(
            baseline, classes, rerun_list, invalidation, since_full,
            arm_exec_s, gh_exec_s, gh_executions, executions,
            gherkin_arm_full_reason,
            gh_uninstrumented=gh_uninstrumented,
            gut_uninstrumented=gut_uninstrumented),
    }


def _increment_ledger(baseline: dict, classes: dict, rerun_list: list[str],
                      invalidation: dict, since_full: int, arm_exec_s: float,
                      gh_exec_s: float, gh_executions: "list[dict] | None",
                      executions: "list[dict] | None",
                      feature_full_code: "str | None" = None,
                      gh_uninstrumented: "dict | None" = None,
                      gut_uninstrumented: "dict | None" = None) -> dict:
    """增量台账块（C3-R28 零行为拆分）。D5：臂级全量时 mode/reason 携带
    具名原因（feature 臂重建；对外响应 mode 仍取 status 预言的
    full/increment）。C3-R32（I6/O-7/C-7）：两臂全量归零（
    `_fallback_full_face` 自写 0）；增量管线一律 +1——含臂级全量
    （清零会让 GUT 校准被无限推迟，X5/X15）。"""
    return {
        "mode": feature_full_code or "incremental",
        "reason": feature_full_code,
        "base_recipe_hash": baseline.get("report_recipe_hash"),
        "changed_files": classes,
        "rerun_scripts": rerun_list,
        "dropped_scripts": sorted(invalidation["dropped"]),
        "rerun_sources": invalidation["sources"],
        "gherkin_rerun_features": sorted(
            invalidation.get("gherkin_rerun") or []),
        "gherkin_dropped_features": sorted(
            invalidation.get("gherkin_dropped") or []),
        "increments_since_full": since_full + 1,
        "calibration_policy": ("full face every N increments or on "
                               "hash mismatch / new prod file / "
                               "oversized rerun surface (deleted prod "
                               "files stay incremental: edge purge + "
                               "toucher rerun, SEE-1610 §SPEC-N1); "
                               "gherkin features rerun per invalidation "
                               "surface, own ratio cap (SEE-1631 "
                               "§SPEC-016)"),
        "event_counts_stale": True,
        "arm_exec_s": arm_exec_s,
        "gherkin_leg_exec_s": gh_exec_s,
        "gherkin_leg_executions": gh_executions or [],
        "rerun_executions": executions or [],
        # C3-R25（N6）披露键保留：§SPEC-047 起这些账的处置是「没跑成 =
        # 续新作废 / 超时 = 按名排除」，不再是保守记红——披露仅作执行
        # 证据（对应脚本不出判定行或原样继承）
        "rerun_execution_errors": _rerun_error_disclosure(executions),
        # §SPEC-050：不插桩对照进两条增量腿（键名 Bachi 定；空对照键缺席）
        **({"gherkin_uninstrumented": gh_uninstrumented}
           if gh_uninstrumented else {}),
        **({"gut_uninstrumented": gut_uninstrumented}
           if gut_uninstrumented else {}),
    }

def _merged_production_content(root: Path, baseline: dict,
                               classes: dict) -> "dict[str, str]":
    """生产内容指纹继承（§SPEC-029 表 #5/#6）：基线指纹 + 变更/新增
    重算 + 删除剔除；范围不可闭合时继承基线（不归零）。"""
    import hashlib

    from .classify import production_content_files, ScopeError

    face = dict(baseline.get("production_content_sha256") or {})
    try:
        content = production_content_files(root)
    except ScopeError:
        return face
    for rel in content:
        p = Path(root) / rel
        if not p.is_file():
            face.pop(rel, None)
            continue
        face[rel] = hashlib.sha256(p.read_bytes()).hexdigest()
    for rel in classes.get("prod_removed", []):
        face.pop(rel, None)
    # C3-R9 退回1：已删除的非脚本内容文件不再在盘上（上面的重算循环扫
    # 不到它们）——陈旧指纹条目必须剔除，否则装填后复检永不过期
    on_disk = set(content)
    for rel in list(face):
        if rel not in on_disk:
            face.pop(rel, None)
    return face


def _merged_tests_face(root: Path, baseline: dict,
                       classes: dict) -> dict:
    """测试面内容绑定继承 + 变更/新增测试脚本按当前内容重算、删除剔除。
    §SPEC-052：面内非 GUT 执行脚本（辅助 / mock）的修改 / 新增走
    `test_face_changed`——只刷新绑定（零重跑），删除走 `test_removed`。"""
    face = dict(baseline.get("tests_face") or {})
    for rel in (classes.get("test_changed", []) + classes.get("test_new", [])
                + classes.get("test_face_changed", [])):
        p = Path(root) / rel
        if p.is_file():
            face[rel] = sha256_file(p)
    for rel in classes.get("test_removed", []):
        face.pop(rel, None)
    return face

def _merged_file_sha(root: Path, baseline: dict,
                     classes: dict) -> dict:
    """基线文件哈希继承 + 变更生产文件按当前内容重算、删除文件剔除
    （增量新鲜绑定）。"""
    shas = dict(baseline.get("file_sha256") or {})
    for rel in classes.get("prod_changed", []) + classes.get("prod_new", []):
        p = Path(root) / rel
        if p.is_file():
            shas[rel] = sha256_file(p)
    for rel in classes.get("prod_removed", []):
        shas.pop(rel, None)
    return shas

def _merged_instrumentable_lines(root: Path, baseline: dict,
                                 classes: dict) -> dict:
    """探针面（可插桩行全集）继承 + 变更生产文件按当前源码重算——
    与模板构建同源（_instrument_blocks），行级主真值的测量宇宙随之更新。"""
    surface = dict(baseline.get("instrumentable_lines") or {})
    from ..coverage.runner import _instrument_blocks
    for rel in classes.get("prod_changed", []) + classes.get("prod_new", []):
        p = Path(root) / rel
        if not p.is_file():
            surface.pop(rel, None)
            continue
        src = p.read_text(encoding="utf-8")
        _tpl, probe_lines, block_map = _instrument_blocks(
            src, "gqt-surface-computation.txt", runtime_sink=False)
        surface[rel] = _probe_surface_lines(probe_lines, block_map)
    for rel in classes.get("prod_removed", []):
        surface.pop(rel, None)
    return surface

def _fallback_full_face(root: Path, target_files: list[str], recipe: dict,
                        out_path: str | Path, classes: dict, reason: str,
                        causal: bool, timeout_s: int, t0: float, *,
                        renew_deadline: "float | None" = None,
                        renew_budget_s: "int | float | None" = None,
                        renew_budget_source: str = "") -> dict:
    # D1：新增生产文件必须并入重建 target 面——否则 brand_new.gd 永远
    # 不进图（回退仅重建基线 targets 时新文件被静默漏测）。
    # SEE-1610 §SPEC-N1：已删除文件从重建 target 面剔除（基线继承的
    # target 列表可能仍含删除 rel——auto 续新路径以基线 target_files 为入参）。
    targets = [t for t in target_files if Path(t).is_file()]
    for rel in classes.get("prod_new") or []:
        abs_path = str((Path(root) / rel).resolve())
        if abs_path not in targets:
            targets.append(abs_path)
    report = run_measurement(root, targets, recipe,
                           timeout_s=timeout_s, test_attribution=True,
                           attribution_causal=causal,
                           attribution_out=str(out_path),
                           renew_deadline=renew_deadline,
                           renew_budget_s=renew_budget_s,
                           renew_budget_source=renew_budget_source)
    # L-A2：失败全量重建（坏脚本 / 超时分片等）→ 具名错误指向臂门原因，
    # 不再落成下游 `attribution map missing arms.gut_full` 的文案错位
    # （report ok=False 或产物缺有效臂 = 重建没成立，fail-loud、旧图不变）。
    from ..mutation.truth_select import MutationSelectionError

    cause = _full_face_failure_cause(report)
    if cause is not None:
        raise MutationSelectionError(
            f"fallback full-face rebuild failed: {cause}")
    artifact_path = Path(out_path)
    if artifact_path.is_file():
        artifact = json.loads(artifact_path.read_text(encoding="utf-8"))
        # SEE-1666 §SPEC-006（SEE-1660 原 #4）：GUT 侧全量回退的
        # `mode` 只装形态值 `full`，原因码只在 `reason`（消费方
        # truth_select 续新台账事件随契约同步，披露不变少）。
        artifact["increment"] = {
            "mode": "full",
            "base_recipe_hash": None,
            "changed_files": classes,
            "increments_since_full": 0,
            "reason": reason,
        }
        artifact_path.write_text(
            json.dumps(artifact, ensure_ascii=False, indent=2),
            encoding="utf-8")
    return {
        "mode": "full",
        "reason": reason,
        "artifact": str(artifact_path),
        "changed": classes,
        "canonical_ok": bool(report.get("ok")),
        "wall_s": round(time.monotonic() - t0, 3),
    }

def diff_artifacts(a_doc: dict, b_doc: dict) -> dict:
    """两张归属产物的逐边差分（file/function 边 + 行事实三元组）。

    返回每张边的 {added_count, removed_count, added_edges(截断 200),
    removed_edges(截断 200)}——added = 仅 b 有，removed = 仅 a 有。
    行事实边按 (identity, rel, line) 三元组粒度差分。"""
    def edges(doc: dict, key: str) -> dict[str, set[str]]:
        arm = (doc.get("arms") or {}).get("gut_full") or {}
        return {k: set(v) for k, v in (arm.get(key) or {}).items()}

    def line_edges(doc: dict, key: str) -> dict[str, set[str]]:
        arm = (doc.get("arms") or {}).get("gut_full") or {}
        out: dict[str, set[str]] = {}
        for identity, by_rel in (arm.get(key) or {}).items():
            for rel, lines in by_rel.items():
                edge = f"{identity} -> {rel}"
                out.setdefault(edge, set()).update(
                    str(ln) for ln in lines)
        return out

    def _diff(a: dict, b: dict) -> dict:
        added = sorted(f"{k} -> {x}" for k, v in b.items()
                       for x in v - a.get(k, set()))
        removed = sorted(f"{k} -> {x}" for k, v in a.items()
                         for x in v - b.get(k, set()))
        return {
            "added_count": len(added), "removed_count": len(removed),
            "added_edges": added[:200], "removed_edges": removed[:200],
        }

    out = {}
    for key in _FWD_KEYS:
        out[key] = _diff(edges(a_doc, key), edges(b_doc, key))
    for key in _LINE_KEYS:
        out[key] = _diff(line_edges(a_doc, key), line_edges(b_doc, key))
    return out

