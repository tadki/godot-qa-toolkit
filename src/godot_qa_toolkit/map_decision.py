"""地图增量决策中立面（SEE-1771 §SPEC-005 P2a / 路线 r2 §3-P2）。

公开核心入口（跨域只经公共名消费）：`classify_changes`、
`compute_invalidation`、`baseline_gherkin_feature_keys`、
`fid_file_of`、`script_name_of`（P2a 收尾补遗转正）。

`classify_changes` / `compute_invalidation` 及其下游纯分类、失效面
helpers（21 函数决策闭包）自 measurement/increment.py 归位本顶层模块：
increment 经公开委托消费（同对象委托，分类与失效面全等），status 与
执行腿共用同一决策对象而不再进入执行模块。

依赖边界（路线 r2 §3-P2 允许集，无回接能力）：
- `measurement.classify` 公开面与 `gutexec.face` 公共名（选面判据叶）；
- `map_plan` / `map_facts` / `gdself` / `gherkin.addon`（懒导入）；
- 禁止 import attrmap 或 measurement 执行模块（AST 禁边与运行时身份
  钉见 tests/unit/test_see1771_p1b_helpers.py / test_see1771_scc_guard.py）。
"""
from __future__ import annotations

import hashlib  # noqa: F401 — _classify_content_entry 内使用
from pathlib import Path

from .gutexec.face import classify_in_gut_dir, gutconfig_face
from .map_facts import FEATURES_REL_PREFIX, gherkin_feature_of


def baseline_gherkin_feature_keys(baseline: dict) -> set[str]:
    """feature 分类键集（C3-R32/I9：= `arms.gherkin` 的 feature 键 ∪
    `feature_sha256` 的键——臂不在时指纹是唯一记录，X53.a/X53.b：否则
    不可继承/无臂基线上的 feature 删除被判成不可定位变更走两臂全量，
    违反决策 20）。行事实身份前缀反推兜底（旧增量产物可能缺 feature
    视图）。"""
    from .map_facts import gherkin_feature_of

    garm = ((baseline.get("arms") or {}).get("gherkin") or {})
    keys = set(garm.get("feature_to_lines") or {})
    for ident in (garm.get("test_to_lines") or {}):
        k = gherkin_feature_of(str(ident))
        if k:
            keys.add(k)
    keys |= set(baseline.get("feature_sha256") or {})
    return keys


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
    if rel.startswith(FEATURES_REL_PREFIX) and p.suffix == ".feature":
        from .gherkin.addon import normalize_feature_key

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
        fid_file_of(fid) == rel for fid in known_fids)
    if p.is_file():
        return ("prod_changed" if has_edges else "prod_new"), rel
    if has_edges or rel in (target_rels or set()):
        return "prod_removed", rel
    return "untracked_removed", rel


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
    from .gdself import query_consumers as _qc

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
    from .gdself import query_consumers as _qc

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


def _content_universe(root: Path) -> "set[str] | None":
    """生产内容宇宙（rel 集；§SPEC-046a 的新增归类判据）。范围规则不可
    闭合 → None（调用方按无宇宙知识处理，范围面失败由 recipe 因素具名）。"""
    from .measurement.classify import ScopeError, production_content_files

    try:
        return set(production_content_files(root))
    except ScopeError:
        return None


def fid_file_of(fid: str) -> str:
    return fid.split("::", 1)[0]


def _gherkin_invalidation_surface(baseline: dict,
                                  classes: dict[str, list[str]]
                                  ) -> set[str]:
    """SEE-1631 §SPEC-016（Owner 裁决：增量对齐 gut_full）：gherkin 臂
    重跑 feature 键集 = feature 变更键 ∪ 新增 feature 键 ∪ 基线 gherkin
    行事实触达 prod_changed/prod_removed 的 feature 键。非空 → 只重跑
    这些 feature（其余原样继承）；超比例上限才整臂具名回退。"""
    from .gherkin.addon import normalize_feature_key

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
        from .map_facts import gherkin_feature_of

        for ident, by_rel in (garm.get("test_to_lines") or {}).items():
            if changed_rels & set(by_rel or {}):
                k = gherkin_feature_of(str(ident))
                if k:
                    out.add(k)
    return out


def _gut_selection(root: Path) -> "tuple[dict, list[dict]]":
    """GUT 选面判据单源（§SPEC-052）：gutconfig 的 dirs / include_subdirs /
    prefix 与 tests.exclude 目录——`measurement.classify` 的同一实现
    （`discover_scope` 的测试类由它派生），不另起一份。"""
    from .measurement.classify import tests_exclude_entries
    from .gutexec.face import gutconfig_face

    face = gutconfig_face(root)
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
    from .gutexec.face import classify_in_gut_dir

    return classify_in_gut_dir(rel, gut_face, gut_excluded) == "test"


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
    names = {script_name_of(i) for i in idents}
    names |= {Path(rel).name
              for rel in (baseline.get("tests_face") or {})}
    return names


def _line_fact_touchers(arm: dict, rel: str) -> set[str]:
    """行事实反查：触达 rel 的脚本 basename 集（test 车道身份 ∪ script
    车道）。SEE-1610 §SPEC-N1 prod_removed 失效面的主来源——文件已删，
    fn/file 视图不可信，行事实是唯一反查面。"""
    touch: set[str] = set()
    for identity, by_rel in (arm.get("test_to_lines") or {}).items():
        if rel in by_rel:
            touch.add(script_name_of(identity))
    for script, by_rel in (arm.get("script_to_lines") or {}).items():
        if rel in by_rel:
            touch.add(Path(script).name)
    return touch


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


def _prod_classify_index(arm: dict) -> tuple:
    """生产文件分类索引（SEE-1610 §SPEC-N1）：file/fn 边全集。"""
    edge_files = (set(arm.get("file_to_tests") or {})
                  | set(arm.get("file_to_scripts") or {}))
    known_fids = {fid for ids in (arm.get("test_to_functions") or {}).values()
                  for fid in ids}
    known_fids |= {fid for ids in (arm.get("script_to_functions") or {})
                   .values() for fid in ids}
    return edge_files, known_fids


def script_name_of(identity: str) -> str:
    """测试身份 → 脚本 basename。C3-R21（D2）：真建图身份的脚本段是
    完整 res:// 路径（§SPEC-030 同名保留），合成夹具仍是裸 basename——
    失效面/rerun 匹配统一按 basename 口径，两形态在此归一。"""
    return Path(identity.split("::", 1)[0]).name


def _static_candidates(root: Path, rel: str,
                       index: dict | None) -> set[str]:
    from .gdself import build_index, query_consumers
    idx = index if index is not None else build_index(str(root))
    out = query_consumers(str(root), "res://" + rel,
                          Path(root) / "tests", index=idx)
    names = set()
    for c in out["consumers"]:
        if not c["res"].startswith("res://tests/") or c.get("depth") != 1:
            continue
        names.add(c["res"].rsplit("/", 1)[-1])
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
    feature_keys = baseline_gherkin_feature_keys(baseline)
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
            fid_to_tests.setdefault(fid_file_of(fid), set()).add(
                script_name_of(identity))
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
