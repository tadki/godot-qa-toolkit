"""地图新鲜度断言门（SEE-1771 §SPEC-005 P3a）。

六面断言、assert_map_fresh 总门、drift 分类与 feature freshness
唯一实现；truth_select 改走此处。

依赖允许集（r2.3 §3-P3a）：map_errors / map_facts / toolchain_face /
coverlink / measurement.classify。不 import 维护侧（map_source /
map_contract / verdict_source / map_build / map_generate）或
measurement 执行模块；recipe 双面哈希直取中立叶 toolchain_face
（缓存层留在 map_source 消费侧包装——选面路径缝不变，r2.3）。
"""
from __future__ import annotations

import hashlib
from pathlib import Path

from godot_qa_toolkit.map_error_types import BaselineSourceError
from godot_qa_toolkit.map_facts import (ATTRIBUTION_SCHEMA, feature_disk_key,
                         features_disk_sha256)


def _assert_map_schema(doc: dict) -> None:
    if doc.get("schema_version") != ATTRIBUTION_SCHEMA:
        raise BaselineSourceError(
            f"baseline_source=map: schema {doc.get('schema_version')!r} "
            f"!= {ATTRIBUTION_SCHEMA!r}")

def _assert_map_arm_valid(doc: dict) -> None:
    states = doc.get("arms_state") or {}
    if not states or all(st.get("state") != "valid"
                         for st in states.values()):
        summary = {k: st.get("state") for k, st in states.items()}
        raise BaselineSourceError(
            f"baseline_source=map: no valid measurement arm in map "
            f"(arms_state={summary})")

def _assert_recipe_pristine(project_root: str, doc: dict) -> None:
    from godot_qa_toolkit.toolchain_face import fresh_recipe_hash

    pristine = fresh_recipe_hash(str(Path(project_root).resolve()))
    if pristine is not None and pristine != doc.get("recipe_hash_pristine"):
        raise BaselineSourceError(
            "baseline_source=map: recipe_hash_pristine stale vs current "
            "tree — rebuild the map")
    if pristine is None and doc.get("recipe_buildable"):
        # C3-R28（D4）：建图时事实（recipe_buildable）证明配置面在建图
        # 时可构建，现在 build_recipe 失败 = 配置面被删除/损坏/不可解析
        # ——具名过期，不得静默判新鲜（§SPEC-029：配置面任一变化具名
        # 全量）。
        raise BaselineSourceError(
            "baseline_source=map: recipe unbuildable from the current "
            "tree — the map was built from a buildable recipe face "
            "(recipe_buildable) but the recipe can no longer be built "
            "(config face deleted/corrupted/unparseable since the build, "
            "e.g. .gutconfig.json) — restore the config, then full "
            "rebuild")

def _assert_report_recipe_hash(project_root: str, doc: dict) -> None:
    """C3-R23（R1）：工具链面对账——地图存储的注入域 `report_recipe_hash`
    必须与现算（含 toolchain 注入）一致；漂移 = 建图后 Godot/GUT/gqt
    版本或 `GQT_GODOT_BIN` 指向变化 → 具名 fail-loud（决策 7：工具链
    三版本变化 → 全量）。存储值缺席 → 跳过（与
    `_assert_recipe_pristine` 的 None 容错同口径；磁盘树面由 pristine
    门独立把守）。"""
    stored = doc.get("report_recipe_hash")
    if not (isinstance(stored, str) and stored):
        return
    from godot_qa_toolkit.toolchain_face import current_report_recipe_hash

    computed = current_report_recipe_hash(str(Path(project_root).resolve()))
    if computed is None and doc.get("recipe_buildable"):
        # C3-R28（D4）：工具链面同一判别——建图时可构建、现在不可构建
        # → 具名过期，不得静默跳过。
        raise BaselineSourceError(
            "baseline_source=map: report_recipe_hash unbuildable — "
            "recipe buildable at map build time (stored "
            f"{stored[:12]}) cannot be built from the current tree "
            "(config face deleted/corrupted/unparseable since the "
            "build) — restore the config, then full rebuild")
    if computed is not None and computed != stored:
        raise BaselineSourceError(
            "baseline_source=map: report_recipe_hash drift — stored "
            f"{stored[:12]} != computed {str(computed)[:12]} "
            "(toolchain/environment changed since the map was built) — "
            "rebuild the map")

def _assert_tests_face(project_root: str, doc: dict) -> None:
    """测试面集合对账：map 记录的测试文件与**当前** GUT 测试面**双向**
    比对——多了（新增测试文件）或少了（删除）都判过期（C3-R4 项1：新增
    红测必须被续新跑进去，否则 full 面把新测失败当新失败 → 假 kill）。"""
    from godot_qa_toolkit.coverlink import current_tests_face

    face = doc.get("tests_face") or {}
    drift = []
    for rel, want in face.items():
        p = Path(project_root) / rel
        if not p.is_file():
            drift.append(f"removed:{rel}")
            continue
        have = hashlib.sha256(p.read_bytes()).hexdigest()
        if have != want:
            drift.append(f"changed:{rel}")
    try:
        current = current_tests_face(project_root)
    except Exception:  # noqa: BLE001 — 探测失败按无新增处理（不误报）
        current = {}
    for rel in sorted(set(current) - set(face)):
        drift.append(f"added:{rel}")
    if drift:
        raise BaselineSourceError(
            f"baseline_source=map: tests_face drift — {sorted(drift)[:6]}")

def _assert_target_files(project_root: str, doc: dict,
                         files: list[str]) -> None:

    root = Path(project_root).resolve()
    shas = doc.get("file_sha256") or {}
    # §SPEC-029：内容面 = file_sha256 **全集** 对账（不再只查被查询文件
    # ——D11 盲区根因）+ 树内新增生产 .gd 检出（分类清单驱动）。
    for rel, want in shas.items():
        p = root / rel
        if not p.is_file():
            raise BaselineSourceError(
                f"baseline_source=map: measured target removed — {rel}")
        have = hashlib.sha256(p.read_bytes()).hexdigest()
        if have != want:
            raise BaselineSourceError(
                f"baseline_source=map: target file drift — {rel}")
    for raw in files:
        p = Path(raw)
        if p.is_absolute():
            try:
                rel = str(p.resolve().relative_to(root))
            except ValueError:
                # §SPEC-046d：项目根之外的路径不可能绑定在 map 里——跳过
                # sha 对账（分类层把它归 unknown → 计划具名失败）
                continue
        else:
            rel = str(p)
        want = shas.get(rel)
        if want and p.is_file():
            have = hashlib.sha256(p.read_bytes()).hexdigest()
            if have != want:
                raise BaselineSourceError(
                    f"baseline_source=map: target file drift — {rel}")
    _assert_no_new_production(root, doc)

def _assert_no_new_production(root: Path, doc: dict) -> None:
    """§SPEC-029 表 #2/#5/#6：生产内容指纹对账——生产 `.gd` 之外的
    场景/资源/数据文本与生产 `.gd` 同类（内容变更/新增/删除都判过期）；
    指纹缺失（旧产物无 `production_content_sha256`）→ 回落按
    `file_sha256` 的 `.gd` 目标面比对（不误报）。

    §SPEC-029 表 #4：非生产文件不触发刷新。"""
    _see1819_imported_3 = __import__('importlib').import_module('godot_qa_toolkit.measurement.classify')  # see1819-bazel-adaptation
    ScopeError = _see1819_imported_3.ScopeError
    production_content_files = _see1819_imported_3.production_content_files

    try:
        content_files = production_content_files(root)
    except ScopeError as e:
        raise BaselineSourceError(
            f"baseline_source=map: {e}") from e
    fingerprint = doc.get("production_content_sha256")
    if isinstance(fingerprint, dict) and fingerprint:
        drift = _content_fingerprint_drift(root, fingerprint, content_files)
        if drift:
            raise BaselineSourceError(
                f"baseline_source=map: production content drift — "
                f"{sorted(drift)[:6]}")
        return
    # 旧产物（无内容指纹）→ 仅按目标 .gd 面比对，避免误报
    shas = doc.get("file_sha256") or {}
    known = {("res://" + rel) for rel in shas}
    test_face = {("res://" + rel)
                 for rel in (doc.get("tests_face") or {})}
    new = [u for u in content_files
           if ("res://" + u) not in known
           and ("res://" + u) not in test_face]
    if new:
        raise BaselineSourceError(
            f"baseline_source=map: {len(new)} new universe file(s) not in "
            f"map (map freshness covers the scope universe, "
            f"§SPEC-029/031) — {sorted(new)[:6]}")

def _content_fingerprint_drift(root: Path, fingerprint: dict,
                               content_files: "list[str]") -> "list[str]":
    """内容指纹漂移清单（内容变 / 文件被删 / 新增未登记）。"""

    drift: list[str] = []
    for rel, want in fingerprint.items():
        p = root / rel
        if not p.is_file():
            drift.append(f"removed:{rel}")
            continue
        try:
            have = hashlib.sha256(p.read_bytes()).hexdigest()
        except OSError:
            continue
        if have != want:
            drift.append(f"changed:{rel}")
    drift.extend(f"added:{rel}" for rel in sorted(content_files)
                 if rel not in fingerprint)
    return drift

def _sha_drift(root: Path, rel: str, want: "str | None",
               changed: "set[str]", drift: "set[str]") -> None:
    """单文件 sha 对账（缺失/漂移 → drift 分类；零行为拆分）。"""

    p = root / rel
    if not p.is_file():
        # C3-R8：删除类漂移同属增量变更面（因素表第 3/6 行）——只记 drift
        # 会让 refresh 无变更可续（删除+新增同批永不自愈），或删除单独
        # 触发全量重建；进变更面后由增量按 test_removed/prod_removed 剔除
        changed.add(rel)
        drift.add(f"removed:{rel}")
        return
    have = hashlib.sha256(p.read_bytes()).hexdigest()
    if have != want:
        changed.add(rel)
        drift.add(f"changed:{rel}")

def _map_drift(doc: dict, project_root: str, files: list[str]
               ) -> "tuple[list[str], list[str]]":
    """map 与当前树的漂移分类 → (增量可续新的变更路径, 全部漂移描述)。

    增量可续新 = 目标生产文件 sha 漂移 + tests_face（测试脚本）sha 漂移
    + **新增**测试脚本与**新增/变更**生产内容文件（§SPEC-029 表 #1/#2/#5/#6：
    新增测试必须跑、生产内容与生产 .gd 同一套逻辑）；
    recipe pristine 失配 / 结构性缺失 → 只能全脸重建（增量列表为空但
    漂移描述在场）。"""

    root = Path(project_root).resolve()
    changed: set[str] = set()
    drift: set[str] = set()
    shas = doc.get("file_sha256") or {}
    face = doc.get("tests_face") or {}

    # 目标生产文件（显式 files 优先，其余取 map 记录面）
    targets = {rel: want for rel, want in shas.items()}
    content = doc.get("production_content_sha256") or {}
    features = doc.get("feature_sha256") or {}
    for raw in files:
        p = Path(raw)
        if p.is_absolute():
            try:
                rel = str(p.resolve().relative_to(root))
            except ValueError:
                # §SPEC-046d：项目根之外的路径进变更面（两臂都不认识 →
                # 分类层归 unknown → 计划具名失败），不再 ValueError 崩溃
                targets[str(p.resolve())] = None
                continue
        else:
            # C3-R28（L-B）：非绝对路径原样保留——`str(Path(raw))` 的
            # POSIX 折叠会把 `res://…` 收成 `res:/…`（因素文案丢斜杠）。
            rel = str(raw)
        targets[rel] = _explicit_want(rel, shas, face, content, features)
    for rel, want in targets.items():
        _sha_drift(root, rel, want, changed, drift)
    for rel, want in face.items():
        _sha_drift(root, rel, want, changed, drift)

    # §SPEC-029 表 #1/#2/#5/#6：生产内容全集对账（场景/资源/数据文本
    # 与生产 .gd 同类；新增 → 变更面；内容变 → 变更面）
    _content_drift(root, doc, changed, drift)
    # §SPEC-029 表 #8：新增测试脚本 → 变更面（必须被续新跑进去）
    _new_test_drift(root, doc, changed, drift)
    # C3-R14（定案 4/§SPEC-016 表 #8 feature 面）：feature 内容指纹
    # 漂移进变更面（增量走 feature_changed/feature_rerun 通道）——
    # feature 编辑已不触发 recipe pristine（见 recipe.recipe_hash），
    # 没有这条漂移检测 feature 编辑会既不增量也不重建（静默漏更新）。
    _feature_drift(root, doc, changed, drift)
    return sorted(changed), sorted(drift)

def _explicit_want(rel: str, shas: dict, face: dict, content: dict,
                   features: dict) -> "str | None":
    """§SPEC-055（L-V）：显式文件的全指纹审计——file_sha256 /
    tests_face / production_content_sha256 / feature_sha256 任一在案即
    按在案哈希对账（内容未变 → 不进变更面）；四脸皆无 → None（维持原
    流程：changed → 分类车道裁决）。feature 键按盘键口径反查（与
    `features_disk_sha256` 同一实现）。"""
    want = shas.get(rel)
    if want is not None:
        return want
    want = face.get(rel) or content.get(rel) or None
    if want is None and rel.startswith("addons/gqt_gherkin/features/") \
            and rel.endswith(".feature"):
        stem = feature_disk_key(
            rel.rsplit("/", 1)[-1][:-len(".feature")])
        want = features.get(stem)
    return want

def _feature_drift(root: Path, doc: dict, changed: "set[str]",
                   drift: "set[str]") -> None:
    """feature 内容指纹对账：`gherkin_face.feature_sha256` vs 盘上
    `addons/gqt_gherkin/features/*.feature`。新增 → 变更面；内容变 →
    变更面；删除 → 只记 drift（gherkin dropped 身份由增量产物的
    dropped 清单与 §SPEC-028 断言处理）。基线无 feature_sha256（旧
    产物）→ 保守跳过（不误报，等首次全量重建补齐）。"""
    features_dir = root / "addons" / "gqt_gherkin" / "features"
    baseline_sha = doc.get("feature_sha256")
    if not isinstance(baseline_sha, dict):
        if features_dir.is_dir() and any(features_dir.glob("*.feature")):
            # C3-R16：缺键 + 项目有 feature → 具名漂移（走一次全量重建
            # 补指纹，不得静默当新鲜）。
            drift.add("feature_sha256 missing from map — full rebuild "
                      "required")
        return
    if not features_dir.is_dir():
        return
    # 以盘上文件为遍历主体：changed 用盘上 rel（key→rel 反推有损——
    # normalize 把 `-` 折成 `_`，反向不可逆），删除只记 drift。
    disk_sha = features_disk_sha256(root)
    seen_keys: set[str] = set()
    for key, (rel, got) in sorted(disk_sha.items()):
        seen_keys.add(key)
        want = baseline_sha.get(key)
        if want is None:
            drift.add(f"feature_new:{key}")
            changed.add(rel)
        elif got != want:
            drift.add(f"feature_changed:{key}")
            changed.add(rel)
    for key in sorted(set(baseline_sha) - seen_keys):
        drift.add(f"feature_removed:{key}")
        # C3-R28（D5/决策 20）：删除也进变更面——feature 臂增量（身份与
        # 边剔除、不重跑）。合成规范 rel：normalize 无损回到同一 key，
        # classify 按基线 key 判 feature_removed。
        changed.add(f"addons/gqt_gherkin/features/{key}.feature")

def _content_removal_drift(root: Path, fingerprint: dict,
                           changed: "set[str]", drift: "set[str]") -> None:
    """C3-R9 退回1：非脚本生产内容删除同属增量变更面（因素表第 3 行）——
    只记 drift 会让 refresh 无变更可续或装填后复检永不过期（重复执行也
    不自愈）。增量侧按 content_removed 剔除指纹，不重跑。"""
    for rel in sorted(fingerprint):
        if rel not in changed and rel not in drift and \
                not (root / rel).is_file():
            changed.add(rel)
            drift.add(f"removed:{rel}")

def _content_drift(root: Path, doc: dict, changed: "set[str]",
                   drift: "set[str]") -> None:
    """生产内容全集对账（§SPEC-029 表 #1/#2/#5/#6）：新增 → 变更面；
    内容变更 → 变更面。旧产物（无内容指纹）按目标面比对不误报。"""

    _see1819_imported_4 = __import__('importlib').import_module('godot_qa_toolkit.measurement.classify')  # see1819-bazel-adaptation
    ScopeError = _see1819_imported_4.ScopeError
    production_content_files = _see1819_imported_4.production_content_files

    try:
        content_files = production_content_files(root)
    except ScopeError as e:
        raise BaselineSourceError(f"{e}") from e
    fingerprint = doc.get("production_content_sha256")
    if not (isinstance(fingerprint, dict) and fingerprint):
        shas = doc.get("file_sha256") or {}
        face = doc.get("tests_face") or {}
        for rel in content_files:
            if rel in shas or rel in face:
                continue
            changed.add(rel)
            drift.add(f"new:{rel}")
        return
    for rel in sorted(content_files):
        if rel not in fingerprint:
            changed.add(rel)
            drift.add(f"new:{rel}")
            continue
        p = root / rel
        if not p.is_file():
            continue
        try:
            have = hashlib.sha256(p.read_bytes()).hexdigest()
        except OSError:
            continue
        if have != fingerprint[rel]:
            changed.add(rel)
            drift.add(f"changed:{rel}")
    _content_removal_drift(root, fingerprint, changed, drift)

def _new_test_drift(root: Path, doc: dict, changed: "set[str]",
                    drift: "set[str]") -> None:
    """新增测试脚本 → 变更面（§SPEC-029 表 #8：新增测试必须跑）。"""
    try:
        from godot_qa_toolkit.coverlink import current_tests_face
        current_face = current_tests_face(root)
    except Exception:  # noqa: BLE001 — 探测失败按无新增处理
        current_face = {}
    face = doc.get("tests_face") or {}
    for rel in sorted(set(current_face) - set(face)):
        changed.add(rel)
        drift.add(f"new_test:{rel}")

def _production_universe(project_root: str, files: list[str]) -> list[str]:
    """§SPEC-029：默认建图宇宙 = 范围规则 `.gd` 子集（§SPEC-031 v8
    白/黑名单驱动）；显式 roots 仅作窄宇宙诊断。规则不闭合 → 具名
    fail-loud。"""
    _see1819_imported_5 = __import__('importlib').import_module('godot_qa_toolkit.measurement.classify')  # see1819-bazel-adaptation
    ScopeError = _see1819_imported_5.ScopeError
    gd_universe = _see1819_imported_5.gd_universe

    root = Path(project_root).resolve()
    try:
        # §SPEC-032/D12：map 模块对外路径单一口径 = 绝对路径（classify
        # 的 res:// 形态只在 classify API 内部；此前 res:// 漏转换导致
        # ensure_map 锚出 <root>/res:/... → 宇宙为空 → 建图必败）
        return [str(root / rel.removeprefix("res://"))
                for rel in gd_universe(root)]
    except ScopeError as e:
        raise BaselineSourceError(f"{e}") from e


def _prepare_drift_state(doc: dict, project_root: str,
                         files: list[str]
                         ) -> "tuple[list[str], list[str], bool]":
    """map 在场漂移分类：增量可续新面 + pristine 失配并入漂移列表。
    返回 (changed, drift, pristine_ok) 三元组。P3c 起唯一实现在本模块
    （自 verdict_source 迁入——status 只读层与 refresh 阶梯的共同漂移面
    来源；pristine 复算直取 toolchain_face 纯实现，P3a 同口径）。"""
    from godot_qa_toolkit.toolchain_face import fresh_recipe_hash

    changed, drift = _map_drift(doc, project_root, files)
    pristine_ok = True
    pristine = fresh_recipe_hash(str(Path(project_root).resolve()))
    if pristine is not None and pristine != doc.get("recipe_hash_pristine"):
        pristine_ok = False
        drift.append("recipe_hash_pristine")
    if pristine is None and doc.get("recipe_buildable"):
        # C3-R28（D4）：配置面建图时可构建、现在不可构建 → 并入漂移面
        # （refresh 阶梯据此走全量腿；全量腿在 recipe 构建处具名失败）。
        pristine_ok = False
        drift.append("recipe_unbuildable")
    return changed, drift, pristine_ok


def assert_map_fresh(project_root: str, doc: dict, files: list[str]) -> None:
    """map 与当前树一致性门（§SPEC-029 谓词单一实现；mutation 基线路径
    与 truth_select._evaluate/coverage 选面同源调用）：schema/臂执行证据/
    recipe pristine（磁盘树面）+ report_recipe_hash（工具链面，C3-R23
    R1 两面判定）/file_sha256 全集/tests_face/宇宙新增生产检出——任一
    失配即具名 fail-loud。"""
    _assert_map_schema(doc)
    _assert_map_arm_valid(doc)
    _assert_recipe_pristine(project_root, doc)
    _assert_report_recipe_hash(project_root, doc)
    _assert_tests_face(project_root, doc)
    _assert_target_files(project_root, doc, files)


_assert_fresh = assert_map_fresh  # 内部历史调用点别名
