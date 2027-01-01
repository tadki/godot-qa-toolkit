"""SEE-1581 测试辅助：种子"新鲜"运行时归属事实（B07a 起为账本种子夹具）。

B07a（SEE-1840）：`write_map`/`line_facts_map`/`seed_projection` 改为经
`ledger_store.put_records` 构造账本探针记录（等价 lines/verdict/input_files）
与 `heads`（instrumentable_lines/target_files/file_identities/meta.arms_state
等），返回账本标识路径 `<root>/.qa-cache/ledger-v1`（P3 报告字符串——任何
代码不得把它当文件路径 open）。对外 helper 函数名与位置参数签名保持兼容；
新增仅关键字参数 `legacy_compat`（C4 过渡，缺省 False——缺省返回账
本标识路径且零旧图写出；True 时为完整旧行为：经 `_legacy_doc`/
`_write_legacy_map` 单点写出 `attribution-map.json` 并返回旧图路径、
不种账本，供尚未迁移的 B07b/B08 消费方测试过渡使用，最迟 B09 §SPEC-021
前清零）。
conftest 已把 `GQT_ATTRIBUTION_MAP_MODE` 置 off（测试面只读），新鲜事实
仍会被正常消费。
"""


from __future__ import annotations
from godot_qa_toolkit.attrmap import map_source as ams

import hashlib
import json
from pathlib import Path


def install_recipe(project_root) -> None:
    """让 canonical recipe 可构建（选面新鲜判据需要）。"""
    project_root = Path(project_root)
    (project_root / "tests").mkdir(parents=True, exist_ok=True)
    feats = project_root / "addons" / "gqt_gherkin" / "features"
    feats.mkdir(parents=True, exist_ok=True)
    demo = feats / "demo.feature"
    if not demo.is_file():
        demo.write_text(
            "Feature: F\n  Scenario Outline: s\n    Then hp is <left>\n"
            "    # types: <hp>:int, <left>:numeric\n    Examples:\n"
            "      | hp | left |\n      | 10 | 7    |\n", encoding="utf-8")
    cfg = project_root / ".gutconfig.json"
    if not cfg.is_file():
        cfg.write_text(json.dumps({
            "dirs": ["res://tests/"], "include_subdirs": True,
            "prefix": "test_"}), encoding="utf-8")
    # SEE-1624 单根：recipe 构建前置 addon 元数据（schema/harness/validator）
    from tests.unit.gherkin_fixtures import ensure_addon_metadata
    ensure_addon_metadata(project_root)


def _feature_sha_of(project_root: Path) -> dict:
    """盘上 features/*.feature 的 {key: sha256}（normalize 与建图同口径）。"""
    import hashlib as _hl

    feats = Path(project_root) / "addons" / "gqt_gherkin" / "features"
    if not feats.is_dir():
        return {}
    out: dict = {}
    for path in sorted(feats.glob("*.feature")):
        key = path.stem.replace("-", "_")
        h = _hl.sha256()
        h.update(path.read_bytes())
        out[key] = h.hexdigest()
    return out



def pristine_recipe_hash(project_root) -> str:
    """C3-R22（D3）：pristine 面 = 磁盘树 raw hash，**不含 toolchain**
    （godot_version 随 GQT_GODOT_BIN 有无变化，与 `_fresh_recipe_hash`
    的剥离口径一致）——两段式 build_recipe + 剥离哈希。"""
    from godot_qa_toolkit.measurement.recipe import build_recipe, recipe_hash

    recipe, error = build_recipe(project_root)
    assert error is None, error
    return recipe_hash({k: v for k, v in recipe.items()
                        if k not in ("recipe_hash", "toolchain")})


def report_recipe_hash(project_root) -> str:
    """C3-R23（R1）：工具链面 = 注入域存储哈希（与 orchestrator 建图
    同一现算：`_current_report_recipe_hash`，含 toolchain）。fresh 路径
    现在同样比对工具链面，夹具必须携带真实存储哈希——占位哈希会被判
    不新鲜（Leader 复核口径：修夹具，不用「fresh 不探测」放行）。"""
    from godot_qa_toolkit.attrmap.map_source import _current_report_recipe_hash

    stored = _current_report_recipe_hash(str(project_root))
    assert stored, "注入域哈希必须可计算（recipe 不可构建）"
    return stored


def _seed_ledger(project_root: Path, facts: "dict[str, dict[str, list[int]]]",
                 *, instrumentable: "dict[str, list[int]] | None",
                 probes: int,
                 functions: "dict[str, list[str]] | None" = None,
                 script_facts: "dict[str, dict[str, list[int]]] | None" = None,
                 gherkin_facts: "dict[str, dict[str, list[int]]] | None" = None,
                 gherkin_state: "dict | None" = None) -> str:
    """账本探针记录种子（write_map/line_facts_map 共用内部单点）：
    `ledger_store.make_record`/`put_records` 写等价 lines/verdict/input_files
    的 probe 记录（零引用身份无行事实不建记录），`heads` 写
    target_files（当前生产宇宙全集，保 T 差集零失配）/instrumentable_lines/
    file_identities 与 meta.arms_state（probes_fired=probes、gherkin 臂随
    feature 指纹带出）/tests_face/file_sha256/feature_sha256。返回账本标识
    路径（P3 字符串）。`functions`：身份 → 函数面（fn 级选面测试供面）。
    `script_facts`：脚本 res 路径 → {rel: 行集}（B08-1 script 车道种子，
    pack.script_rows 供面）。"""
    from godot_qa_toolkit import gdself, toolchain_face
    from godot_qa_toolkit.attrmap import ledger_gate
    from godot_qa_toolkit.attrmap import ledger_key as lk
    from godot_qa_toolkit.attrmap import ledger_store as ls

    install_recipe(project_root)
    root = str(Path(project_root).resolve())
    p_root = Path(root)
    index = gdself.build_index(root)
    sha_cache: dict = {}
    face = _tests_face_of(p_root)
    recs = []
    for ident, by_rel in sorted(facts.items()):
        if not by_rel:
            continue
        recs.append(lk.make_record(
            root, lane="test", arm="gut_full", identity=str(ident),
            script=_script_res_of(str(ident), face),
            lines={str(r): [int(x) for x in lns] for r, lns in by_rel.items()},
            functions=sorted((functions or {}).get(str(ident), ())),
            verdict="green", gd_index=index, sha_cache=sha_cache))
    for script_res, by_rel in sorted((script_facts or {}).items()):
        if not by_rel:
            continue
        recs.append(lk.make_record(
            root, lane="script", arm="gut_full", identity=str(script_res),
            script=str(script_res),
            lines={str(r): [int(x) for x in lns] for r, lns in by_rel.items()},
            verdict="green", gd_index=index, sha_cache=sha_cache))
    for ident, by_rel in sorted((gherkin_facts or {}).items()):
        if not by_rel:
            continue
        from godot_qa_toolkit.map_facts import gherkin_feature_of
        key = gherkin_feature_of(str(ident))
        recs.append(lk.make_record(
            root, lane="test", arm="gherkin", identity=str(ident),
            script=str(ident),
            lines={str(r): [int(x) for x in lns] for r, lns in by_rel.items()},
            feature_key=key,
            feature_path=(f"addons/gqt_gherkin/features/{key}.feature"
                          if key else None),
            verdict="green", gd_index=index, sha_cache=sha_cache))
    fshas = _feature_sha_of(p_root)
    arms_state = {"gut_full": {"state": "valid", "invalid_reason": None,
                               "bundles": 1, "pairs": len(recs),
                               "probes_fired": probes, "vacuous": False}}
    if fshas:
        arms_state["gherkin"] = {"state": "valid", "bundles": 1, "pairs": 1,
                                 "probes_fired": 2, "vacuous": False}
    if gherkin_facts:
        # B08-1：gherkin 臂状态可定制（invalid/invalid_reason 供披露判据）
        arms_state["gherkin"] = dict(gherkin_state) if gherkin_state \
            else {"state": "valid", "bundles": 1, "pairs": 1,
                  "probes_fired": 9, "vacuous": False}
    # T 差集判据按生产宇宙逐 rel 比对登记摘要：meta.file_sha256 取宇宙
    # 全集当前盘上 sha（merge_heads 的 meta 为整键替换，需自合并历史）。
    universe = toolchain_face.production_gd_universe(root)
    meta = {
        "arms_state": arms_state,
        "file_sha256": {rel: hashlib.sha256((p_root / rel).read_bytes())
                        .hexdigest() for rel in universe
                        if (p_root / rel).is_file()},
        "tests_face": _tests_face_of(p_root),
        "feature_sha256": fshas,
    }
    ls.put_records(root, recs, meta_updates=meta)
    fi = {}
    for info in index["files"].values():
        rel = str(info["res"]).removeprefix("res://")
        fi[rel] = {"path": info["res"], "class_name": info.get("class_name"),
                   "stem": info.get("stem"), "autoload": info.get("autoload")}
    inst = {rel: sorted({int(x) for x in lns})
            for rel, lns in (instrumentable or {}).items()}
    ls.merge_heads(root, {
        "target_files": universe,
        "instrumentable_lines": inst,
        "file_identities": fi,
    })
    state = ledger_gate.records_state(root)
    assert state["fresh"] is True, (
        f"ledger seed not fresh (mismatches={state['mismatches'][:3]})")
    return str(p_root / ".qa-cache" / "ledger-v1")


def _legacy_doc(project_root: Path, facts: "dict[str, dict[str, list[int]]]",
                *, instrumentable: "dict[str, list[int]]",
                probes: int, rels_extra: "set[str] | None" = None) -> dict:
    """C4 过渡期单点（至 B09 §SPEC-021 前清零）：旧 test-attribution/7 doc
    组装——`legacy_compat=True` 的旧图写出与 `seed_projection` 的内存投影
    共用本函数。删除本函数即过渡期结束（B07b/B08 消费方迁移后清零）。
    `rels_extra` 为无身份但登记面的显式 rel（零引用键，保持旧键形）。"""
    install_recipe(project_root)
    raw = report_recipe_hash(project_root)
    rels = sorted({r for by_rel in facts.values() for r in by_rel}
                  | set(instrumentable or {})
                  | set(rels_extra or ()))
    shas = {rel: hashlib.sha256((Path(project_root) / rel).read_bytes())
            .hexdigest() for rel in rels
            if (Path(project_root) / rel).is_file()}
    arm = {"test_to_files": {}, "script_to_files": {}, "tests": 0,
           "scripts": 0, "files": len(rels), "pairs": 0, "function_pairs": 0,
           "test_to_functions": {}, "script_to_functions": {},
           "file_to_tests": {rel: [] for rel in rels},
           "file_to_scripts": {rel: [] for rel in rels},
           "line_pairs": 0, "script_line_pairs": 0, "test_to_lines": {},
           "script_to_lines": {}, "line_to_tests": {}}
    for ident, by_rel in facts.items():
        for rel, lines in by_rel.items():
            arm["test_to_files"].setdefault(ident, []).append(rel)
            if ident not in arm["file_to_tests"].setdefault(rel, []):
                arm["file_to_tests"][rel].append(ident)
            arm["test_to_lines"].setdefault(ident, {})[rel] = list(lines)
            arm["line_pairs"] += len(lines)
            for line in lines:
                bucket = arm["line_to_tests"].setdefault(rel, {}) \
                    .setdefault(str(line), [])
                if ident not in bucket:
                    bucket.append(ident)
    arm["tests"] = len(arm["test_to_files"])
    arm["pairs"] = sum(len(v) for v in arm["test_to_files"].values())
    return {
        "schema_version": "test-attribution/7",
        "report_recipe_hash": raw,
        "recipe_hash_pristine": pristine_recipe_hash(project_root),
        "project_root": str(project_root),
        "identity": "res://script::test_name",
        "causal": {"enabled": False},
        "file_sha256": shas,
        "target_files": sorted(shas),
        "tests_face": _tests_face_of(Path(project_root)),
        # C3-R16：feature 内容指纹（map 必带——status 的 feature 失效
        # 面对账源；缺键 = 具名 missing 因素走全量重建的新契约）。
        "feature_sha256": _feature_sha_of(project_root),
        "test_verdicts": {},
        "instrumentable_lines": dict(instrumentable or {}),
        "arms": {"gut_full": arm},
        "arms_state": {"gut_full": {"state": "valid", "invalid_reason": None,
                                    "bundles": 1, "pairs": arm["pairs"],
                                    "probes_fired": probes, "vacuous": False}},
        "notes": [],
    }


def _write_legacy_map(project_root: Path, doc: dict,
                      path: "str | Path | None") -> str:
    """C4 过渡期旧图写出（唯一集中点，仅 legacy_compat=True 到达）。"""
    out = Path(path) if path is not None else (
        Path(project_root) / ".qa-cache" / "attribution-map.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    return str(out)


def write_map(project_root: Path,
              target_tests: dict[str, list[str]], *,
              legacy_compat: bool = False) -> str:
    """target_tests: 目标文件 rel → 触达它的测试身份列表（`脚本名::测试名`）。

    空列表 = 干净的"零引用"（映射说无测试 → 零引用短路）。
    B07a：种子账本探针记录（每条 (identity, rel) 边合成行事实 [2]），
    返回账本标识路径；`legacy_compat=True` 时经 `_legacy_doc` 单点过渡
    写出旧图 JSON（C4，B09 前清零）。"""
    facts: dict[str, dict[str, list[int]]] = {}
    for rel, idents in target_tests.items():
        for ident in idents:
            facts.setdefault(ident, {}).setdefault(rel, []).append(2)
    inst = {rel: [2, 3] for rel in target_tests}
    if legacy_compat:
        # C4 过渡期完整旧行为：只写旧图 JSON、不种账本（账本在场会让未迁移
        # 消费方内部的已切源读门误判新鲜）。B09 §SPEC-021 前清零。
        return _write_legacy_map(Path(project_root),
                                 _legacy_doc(Path(project_root), facts,
                                             instrumentable=inst, probes=640,
                                             rels_extra=set(target_tests)),
                                 None)
    out = _seed_ledger(Path(project_root), facts, instrumentable=inst,
                       probes=640)
    return out


def line_facts_map(project_root: Path,
                   facts: dict[str, dict[str, list[int]]], *,
                   instrumentable: dict[str, list[int]] | None = None,
                   probes: int = 640,
                   path: str | Path | None = None,
                   legacy_compat: bool = False,
                   functions: "dict[str, list[str]] | None" = None,
                   script_facts: "dict[str, dict[str, list[int]]] | None" = None,
                   gherkin_facts: "dict[str, dict[str, list[int]]] | None" = None,
                   gherkin_state: "dict | None" = None) -> str:
    """SEE-1594 S2：可配置行事实种子（完整 res:// 身份 → {rel: 行集}）。

    instrumentable：rel → 可插桩行集（缺省 [2, 3]）；probes：执行证据；
    functions：身份 → 函数面（B08-1 fn 级选面测试供面）。
    B07a：种子账本探针记录，返回账本标识路径；`legacy_compat=True` 时经
    `_legacy_doc` 单点过渡写出旧图（`path` 仅影响该过渡写出的目标路径，
    账本标识路径固定；C4，B09 前清零）。"""
    project_root = Path(project_root)
    rels = sorted({r for by_rel in facts.values() for r in by_rel}
                  | set(instrumentable or {}))
    inst = dict(instrumentable) if instrumentable else {
        rel: [2, 3] for rel in rels}
    if legacy_compat:
        return _write_legacy_map(project_root,
                                 _legacy_doc(project_root, facts,
                                             instrumentable=inst, probes=probes),
                                 path)
    out = _seed_ledger(project_root, facts, instrumentable=inst,
                       probes=probes, functions=functions,
                       script_facts=script_facts,
                       gherkin_facts=gherkin_facts,
                       gherkin_state=gherkin_state)
    return out


def _tests_face_of(project_root: Path) -> dict[str, str]:
    tests_root = Path(project_root) / "tests"
    if not tests_root.is_dir():
        return {}
    return {str(p.relative_to(project_root)): hashlib.sha256(
        p.read_bytes()).hexdigest()
        for p in sorted(tests_root.rglob("*.gd"))}


def _script_res_of(ident: str, face: "dict[str, str]") -> str:
    """记录 `script` 参数恢复为 res:// 全路径：全路径身份原样保留；裸名
    身份经盘上 tests/ 注册表恢复（与旧选面 materialize 同口径），注册表
    未命中保持 res:// 裸名形态。"""
    sp = ident.partition("::")[0]
    if sp.startswith("res://"):
        return sp
    base = Path(sp).name
    dirs = sorted({Path(rel).parent.as_posix()
                   for rel in face if Path(rel).name == base})
    if dirs:
        return f"res://{dirs[0]}/{base}"
    return "res://" + sp


def seed_projection(project_root: Path, target: Path,
                    facts: dict[str, dict[str, list[int]]], *,
                    scripts: list[str], instrumentable: dict[str, list[int]],
                    tests_glob: str = "res://tests/",
                    identity=None, legacy_compat: bool = False) -> str:
    """SEE-1594 S2：预置 /2 派生缓存条目供 prefilter store 测试读回。

    B07b 窄修（F6/C4 过渡边界）：缺省（`legacy_compat=False`）**零旧图
    写出**——种账本后经生产解析链（`prefilter.resolve_coverage_for_prefilter`
    live 层）按账本绑定包（PROJECTION_SOURCE_LEDGER + 账本指纹）落 /2
    条目，`projection_store` 路径真正可读回；返回账本标识路径（P3）。
    `legacy_compat=True` 才额外经 `_legacy_doc`/`_write_legacy_map` 单点
    写出旧图并走旧 `project_coverage_from_map` 落旧绑定缓存，返回旧图
    路径（C4 过渡，B09 §SPEC-021 前清零；selection 侧 truth_select 属
    B08 仍读旧图）。"""
    from godot_qa_toolkit import coverlink
    from godot_qa_toolkit.mutation import truth_select  # noqa: F401 — 保留 BUILD 传递依赖（闭包含 mutation）
    project_root = Path(project_root)
    inst = dict(instrumentable)
    _seed_ledger(project_root, facts, instrumentable=inst, probes=640)
    if not legacy_compat:
        from godot_qa_toolkit.coverlink import MAP_PATH_UNRESOLVED
        from godot_qa_toolkit.mutation.prefilter import \
            resolve_coverage_for_prefilter
        cov, _inst, why, _source = resolve_coverage_for_prefilter(
            str(project_root), str(target), tests_glob, scripts=scripts,
            binary_kind=None, identity=identity,
            map_path=MAP_PATH_UNRESOLVED)
        assert cov is not None, \
            f"ledger-bound projection seed failed: {why}"
        raw, load_why = coverlink.load_projection_entry(
            str(project_root), str(target), tests_glob, None, identity)
        assert raw is not None, \
            f"ledger-bound /2 entry not written: {load_why}"
        return str(project_root / ".qa-cache" / "ledger-v1")
    map_file = line_facts_map(project_root, facts,
                              instrumentable=inst, legacy_compat=True)
    doc = json.loads(Path(map_file).read_text(encoding="utf-8"))
    pristine = ams._fresh_recipe_hash(str(project_root))
    covered, why = coverlink.project_coverage_from_map(
        str(project_root), doc, str(target), scripts, tests_glob,
        identity=identity, current_recipe_pristine=pristine)
    assert covered is not None, why
    return map_file
