"""SEE-1581 测试辅助：种子"新鲜"运行时归属事实（B07a 起为账本种子夹具）。

B07a（SEE-1840）：`write_map`/`line_facts_map`/`seed_projection` 改为经
`ledger_store.put_records` 构造账本探针记录（等价 lines/verdict/input_files）
与 `heads`（instrumentable_lines/target_files/file_identities/meta.arms_state
等），返回账本标识路径 `<root>/.qa-cache/ledger-v1`（P3 报告字符串——任何
代码不得把它当文件路径 open）。对外 helper 函数名与位置参数签名保持兼容；
B08-3b 已清零旧图过渡参数与写出单点，全部调用统一走原生账本种子。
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


def write_map(project_root: Path,
              target_tests: dict[str, list[str]]) -> str:
    """target_tests: 目标文件 rel → 触达它的测试身份列表（`脚本名::测试名`）。

    空列表 = 干净的"零引用"（映射说无测试 → 零引用短路）。
    B08-3b 起唯一路径：种子账本探针记录（每条 (identity, rel) 边合成行事实
    [2]），返回账本标识路径，零旧图写出。"""
    facts: dict[str, dict[str, list[int]]] = {}
    for rel, idents in target_tests.items():
        for ident in idents:
            facts.setdefault(ident, {}).setdefault(rel, []).append(2)
    inst = {rel: [2, 3] for rel in target_tests}
    return _seed_ledger(Path(project_root), facts, instrumentable=inst,
                        probes=640)


def line_facts_map(project_root: Path,
                   facts: dict[str, dict[str, list[int]]], *,
                   instrumentable: dict[str, list[int]] | None = None,
                   probes: int = 640,
                   path: str | Path | None = None,
                   functions: "dict[str, list[str]] | None" = None,
                   script_facts: "dict[str, dict[str, list[int]]] | None" = None,
                   gherkin_facts: "dict[str, dict[str, list[int]]] | None" = None,
                   gherkin_state: "dict | None" = None) -> str:
    """SEE-1594 S2：可配置行事实种子（完整 res:// 身份 → {rel: 行集}）。

    instrumentable：rel → 可插桩行集（缺省 [2, 3]）；probes：执行证据；
    functions：身份 → 函数面（B08-1 fn 级选面测试供面）。
    B08-3b 起唯一路径：种子账本探针记录，返回账本标识路径，零旧图写出。"""
    project_root = Path(project_root)
    rels = sorted({r for by_rel in facts.values() for r in by_rel}
                  | set(instrumentable or {}))
    inst = dict(instrumentable) if instrumentable else {
        rel: [2, 3] for rel in rels}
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
                    identity=None) -> str:
    """SEE-1594 S2：预置 /2 派生缓存条目供 prefilter store 测试读回。

    B08-3b 起唯一路径：种账本后经生产解析链
    （`prefilter.resolve_coverage_for_prefilter` live 层）按账本绑定包
    （PROJECTION_SOURCE_LEDGER + 账本指纹）落 /2 条目，
    `projection_store` 路径真正可读回；返回账本标识路径（P3），零旧图写出。"""
    from godot_qa_toolkit import coverlink
    from godot_qa_toolkit.coverlink import MAP_PATH_UNRESOLVED
    from godot_qa_toolkit.mutation import truth_select  # noqa: F401 — 保留 BUILD 传递依赖（闭包含 mutation）
    from godot_qa_toolkit.mutation.prefilter import \
        resolve_coverage_for_prefilter
    project_root = Path(project_root)
    inst = dict(instrumentable)
    _seed_ledger(project_root, facts, instrumentable=inst, probes=640)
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
