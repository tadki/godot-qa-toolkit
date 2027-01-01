"""SEE-1691 §SPEC-001 — 续行位点消费侧折叠（语句起始行归属）。

GQT 行级覆盖按语句起始行记录（块入口探针命中后展开 block_map），变异位点
却可落在语句内部任意 token（多行字典 / 调用参数 / 布尔条件的续行）——位点
行在 line_to_tests / script_to_lines 查不到，默认行级选面 + coverage 预筛
因此恒判 uncovered（SEE-1683 实测 69 个）。定案（D-003）：消费侧折叠——
选面、coverage 预筛与 uncovered 判定统一使用折叠后的语句起始行；插桩、
Attribution Map schema、行事实与 CRAP 覆盖口径不变；stable id 保留原位点
行列签名；折叠映射与不可归属负例具名披露，不静默判 covered、不静默丢弃。

判据面：
- sitefold.fold_lines：多行字典 / 布尔条件续行 → 语句起始行；语句起始行
  恒等；不可归属行（无可执行语句 span 覆盖）具名返回；
- 默认行级分组（planning._line_group_chunks）：续行位点按折叠行取测试面
  签名，不再进 no_mapped；stable id 与行列签名不变；
- coverage 预筛（prefilter.apply_coverage_prefilter）：covered 语句上的
  续行位点留在执行面，未覆盖语句上的续行位点按折叠锚判 uncovered；
- 卡尺行级测试面（truth_select.resolve_line_group_selection）：--lines
  选中续行位点按折叠行取测试集合；no_mapped_tests 折叠后语义保持；
- 不可归属负例：不静默判 covered、不静默丢弃（no_mapped / 具名披露）。
"""


from __future__ import annotations

from godot_qa_toolkit.mutation import runner_batch  # noqa: E402,F401 — SEE-1831② 补丁宿主随定义模块（E4a 可见）

import hashlib
import json
from pathlib import Path

import pytest


from godot_qa_toolkit import coverlink
from godot_qa_toolkit.mutation import prefilter
from godot_qa_toolkit.mutation import truth_select
from godot_qa_toolkit.mutation.ops import Mutant, _collect_mutations
from godot_qa_toolkit.mutation.scopemanifest import build_manifest
from godot_qa_toolkit.attrmap.map_source import MutationSelectionError

from tests.unit.attribution_fixtures import install_recipe

# 多行语句形态全集：多行字典（4-7）、跨行布尔条件（8-9）、单行语句
# （10 / 11）。行 5/6/9 是续行位点（括号深度 > 0，插桩不落点），行 4/8
# 是语句起始行（探针面）。
SRC_MULTI = (
    "extends RefCounted\n"            # 1
    "\n"                               # 2
    "func pick(flag, a, b):\n"         # 3
    "\tvar d = {\n"                    # 4  语句起始（深度 0）
    '\t\t"alpha": 1,\n'                # 5  续行位点（boundary: 1）
    '\t\t"beta": true,\n'              # 6  续行位点（boundary: true→false）
    "\t}\n"                            # 7
    "\tif (flag and\n"                 # 8  if_branch 起始（深度 0）
    "\t\t\ta > b):\n"                  # 9  续行位点（comparison: >）
    "\t\treturn 1\n"                   # 10 单行语句
    "\treturn 0\n"                     # 11 单行语句
)

SRC_PLAIN = ("extends RefCounted\n"
             "\n"
             "func add(a, b):\n"
             "\treturn a + b\n"
             "\n"
             "func sub(a, b):\n"
             "\treturn a - b\n")

# 嵌套语句 span 形态（SEE-1691 harden A2 缺口钉）：if 语句 span（4..7）
# 覆盖整个块，臂体多行语句 span（5..6）嵌套其中——行 6 同时落在两个
# span 内，折叠必须取最内层（start 最大者 = 臂体语句起始行 5）。
SRC_NESTED = (
    "extends RefCounted\n"        # 1
    "\n"                           # 2
    "func pick(flag, a):\n"        # 3
    "\tif flag:\n"                 # 4  if 语句起始（span 4..7 覆盖块）
    "\t\tvar d = {\n"              # 5  臂体语句起始（span 5..6）
    '\t\t\t"k": 1}\n'              # 6  臂体语句续行（双 span 覆盖）
    "\treturn 0\n"                 # 7  单行语句
)


def _mutants_of(src: str, label: str = "calc.gd"):
    _, _, mutants, _ = build_manifest(
        src, label, _collect_mutations(src, label))
    return mutants


def _project(tmp_path: Path, src: str = SRC_MULTI) -> tuple[Path, Path]:
    proj = tmp_path / "proj"
    (proj / "tests" / "unit").mkdir(parents=True)
    (proj / "addons" / "gut").mkdir(parents=True)
    (proj / "addons" / "gut" / "gut_cmdln.gd").write_text("# stub\n")
    (proj / "tests" / "unit" / "test_a.gd").write_text(
        "extends GutTest\nfunc t1() -> void:\n\tpass\n")
    (proj / "tests" / "unit" / "test_b.gd").write_text(
        "extends GutTest\nfunc t2() -> void:\n\tpass\n")
    target = proj / "calc.gd"
    target.write_text(src)
    install_recipe(proj)
    return proj, target


def _map_doc(proj: Path, target: Path,
             line_to_tests: dict[int, list[str]]) -> dict:
    """磁盘绑定的 /7 映射夹具（同 test_line_mutation_cli_see1587 形态）。"""
    import tests.unit.attribution_fixtures as attribution_fixtures
    from godot_qa_toolkit.measurement.recipe import build_recipe
    recipe, error = build_recipe(proj)
    assert error is None, error
    raw = attribution_fixtures.report_recipe_hash(proj)
    pristine = attribution_fixtures.pristine_recipe_hash(proj)
    rel = str(target.resolve().relative_to(proj.resolve()))
    test_to_lines: dict[str, dict[str, list[int]]] = {}
    for ln, idents in line_to_tests.items():
        for ident in idents:
            test_to_lines.setdefault(ident, {}).setdefault(rel, []).append(ln)
    test_files = {ident: [rel] for ident in test_to_lines}
    face = {}
    for gd in sorted((proj / "tests").rglob("*.gd")):
        face[str(gd.relative_to(proj))] = hashlib.sha256(
            gd.read_bytes()).hexdigest()
    arm = {
        "test_to_files": test_files,
        "test_to_functions": {}, "script_to_files": {},
        "script_to_functions": {},
        "file_to_tests": {rel: sorted(test_files)},
        "file_to_scripts": {},
        "test_to_lines": {k: {r: sorted(v) for r, v in by_rel.items()}
                          for k, by_rel in test_to_lines.items()},
        "script_to_lines": {},
        "line_to_tests": {rel: {str(ln): sorted(ids)
                                for ln, ids in line_to_tests.items()}},
    }
    inst = sorted(line_to_tests)
    return {
        "schema_version": "test-attribution/7",
        "report_recipe_hash": raw, "recipe_hash_pristine": pristine,
        "project_root": str(proj), "identity": "res://script::test_name",
        "causal": {"enabled": False},
        "file_sha256": {rel: hashlib.sha256(
            target.read_bytes()).hexdigest()},
        "test_verdicts": {},
        "feature_sha256": attribution_fixtures._feature_sha_of(proj),
        "target_files": [rel], "tests_face": face,
        "instrumentable_lines": {rel: inst},
        "arms": {"gut_full": arm},
        "arms_state": {"gut_full": {"state": "valid", "bundles": 1,
                                    "pairs": 1}},
        "notes": [],
    }


def _seed_ledger_lines(proj: Path, target: Path,
                       line_to_tests: dict[int, list[str]]) -> str:
    """B08-1 等价适配：`_map_doc`+`_write_map` 的账本种子等价物（同一
    行事实集）；返回账本标识路径（selection_meta mapping.path 填充用）。"""
    from tests.unit.attribution_fixtures import line_facts_map

    rel = str(target.resolve().relative_to(proj.resolve()))
    facts: dict[str, dict[str, list[int]]] = {}
    for ln, idents in line_to_tests.items():
        for ident in idents:
            facts.setdefault(str(ident), {}).setdefault(rel, []).append(ln)
    line_facts_map(proj, facts, instrumentable={rel: sorted(line_to_tests)})
    return str(proj / ".qa-cache" / "ledger-v1")


def _legacy_write_map(proj: Path, doc: dict) -> str:
    out = proj / ".qa-cache" / "attribution-map.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    return str(out)


# ---------------------------------------------------------------- sitefold


def _fold(src: str, lines):
    from godot_qa_toolkit.mutation.sitefold import fold_lines
    return fold_lines(src, lines)


def test_fold_maps_multiline_dict_and_condition_continuations():
    folded, unattributable = _fold(SRC_MULTI, [4, 5, 6, 8, 9, 10, 11])
    # 续行位点折叠到语句起始行：多行字典 5/6 → 4；跨行布尔条件 9 → 8
    assert folded[5] == 4
    assert folded[6] == 4
    assert folded[9] == 8
    # 语句起始行恒等（探针面行不受折叠影响）
    assert folded[4] == 4 and folded[8] == 8
    assert folded[10] == 10 and folded[11] == 11
    assert unattributable == []


def test_fold_identity_for_single_line_statements():
    # 行 2 是空行（无可执行语句 span）→ 不可归属；单行语句起始行恒等
    folded, unattributable = _fold(SRC_PLAIN, [2, 4, 7])
    assert folded == {4: 4, 7: 7}
    assert unattributable == [2]


def test_fold_names_unattributable_lines_without_dropping():
    # 空行 / 越界行不在任何可执行语句 span 内 → 具名返回（不静默丢弃）
    folded, unattributable = _fold(SRC_MULTI, [2, 99, 1000])
    assert 2 in unattributable and 99 in unattributable \
        and 1000 in unattributable
    assert all(ln not in folded for ln in (2, 99, 1000))


def test_fold_prefers_innermost_nested_statement_span():
    """嵌套语句 span（if 块内多行臂体语句）：续行位点折叠到最内层包含
    语句的起始行（start 最大者 = 臂体语句 5），不得折到外层块级语句 4
    ——折叠目标与 coverage 探针所在语句面一致（harden A2 缺口钉）。"""
    folded, unattributable = _fold(SRC_NESTED, [4, 5, 6, 7])
    assert folded[6] == 5, \
        f"line 6 continuation must fold to the innermost arm statement " \
        f"start (5), got {folded}"
    assert folded[4] == 4 and folded[5] == 5 and folded[7] == 7
    assert unattributable == []


def test_fold_for_file_degrades_to_identity_when_unreadable(tmp_path, capsys):
    """读不到目标文件：恒等折叠退化 + stderr 具名告警（不抛异常、不静默
    ——选面按既有 no-mapped 链路具名，语义退化为折叠前行为）。
    （harden A4 缺口钉）"""
    from godot_qa_toolkit.mutation.sitefold import fold_for_file
    folded, unattributable = fold_for_file(str(tmp_path), "missing.gd",
                                           [3, 7])
    assert folded == {3: 3, 7: 7}
    assert unattributable == []
    assert "sitefold: cannot read" in capsys.readouterr().err


def test_continuation_mutants_exist_and_fold_targets_match(tmp_path):
    """夹具自检：真实收集器在行 5/6/9 产出续行位点，折叠目标 = 4/4/8。"""
    proj, target = _project(tmp_path)
    mutants = _mutants_of(target.read_text(encoding="utf-8"),
                          str(target))
    lines = {m.line for m in mutants}
    assert {5, 6, 9} <= lines, \
        f"fixture must produce continuation mutants, got {sorted(lines)}"
    folded, _ = _fold(SRC_MULTI, lines)
    assert folded[5] == 4 and folded[6] == 4 and folded[9] == 8


# ------------------------------------------------- 默认行级分组（选面）


def _selection_meta(map_path: str) -> dict:
    return {"source": "runtime_mapping",
            "tests": ["res://tests/unit/test_a.gd",
                      "res://tests/unit/test_b.gd"],
            "mapping": {"path": map_path}}


def test_line_group_selection_uses_folded_line_for_continuation_sites(
        tmp_path):
    """默认路径：续行位点按折叠行的测试面签名分组——不再恒判 uncovered。"""
    proj, target = _project(tmp_path)
    map_path = _seed_ledger_lines(proj, target, {
        4: ["test_a.gd::t1"], 8: ["test_a.gd::t1"],
        10: ["test_b.gd::t2"], 11: ["test_b.gd::t2"],
    })
    mutants = _mutants_of(target.read_text(encoding="utf-8"), str(target))
    from godot_qa_toolkit.mutation.executor import _line_group_chunks
    chunks, groups, no_mapped = _line_group_chunks(
        str(target), str(proj), "res://tests/", "linux", mutants,
        _selection_meta(map_path), None, 2.0, 60, 50, False, None,
        run_id="r1", identity=None, worker_channel=None, total_sites=9)
    # 修前：行 5/6/9 无行事实 → no_mapped 恒 uncovered；修后按折叠行
    # （4/8）归入 test_a 签名组执行
    assert no_mapped == [], \
        f"continuation sites must execute, no_mapped={no_mapped}"
    sigs = {tuple(sorted(g["signature"])) for g in groups}
    assert ("test_a.gd",) in sigs and ("test_b.gd",) in sigs
    executed_ids = {i for ch in chunks for i in ch["retry_ids"]}
    by_line: dict[int, list] = {}
    for m in mutants:
        by_line.setdefault(m.line, []).append(m)
    for ln in (5, 6, 9):
        assert {m.stable_id for m in by_line[ln]} <= executed_ids, \
            f"continuation mutants at line {ln} must be selected"
    # test_b 组只含单行语句位点（10/11），续行位点不串组
    for ch, g in zip(chunks, groups):
        if tuple(sorted(g["signature"])) == ("test_b.gd",):
            assert set(ch["retry_ids"]) == \
                {m.stable_id for m in by_line[10] + by_line[11]}


def test_line_group_selection_keeps_stable_ids_and_signatures(tmp_path):
    """stable id 与原始行列签名不变（折叠只影响行事实归属，不改位点身份）。"""
    proj, target = _project(tmp_path)
    map_path = _seed_ledger_lines(proj, target, {
        4: ["test_a.gd::t1"], 8: ["test_a.gd::t1"],
        10: ["test_b.gd::t2"], 11: ["test_b.gd::t2"],
    })
    mutants = _mutants_of(target.read_text(encoding="utf-8"), str(target))
    before = {m.stable_id: (m.line, m.column, m.kind, m.original, m.mutated)
              for m in mutants}
    from godot_qa_toolkit.mutation.executor import _line_group_chunks
    chunks, groups, no_mapped = _line_group_chunks(
        str(target), str(proj), "res://tests/", "linux", mutants,
        _selection_meta(map_path), None, 2.0, 60, 50, False, None,
        run_id="r1", identity=None, worker_channel=None, total_sites=9)
    executed_ids = {i for ch in chunks for i in ch["retry_ids"]}
    for m in mutants:
        if m.stable_id in executed_ids:
            assert before[m.stable_id] == \
                (m.line, m.column, m.kind, m.original, m.mutated)


def test_unattributable_sites_stay_named_not_silently_covered(tmp_path):
    """不可归属负例（无行事实且无可归属语句）：保持 no_mapped 具名语义，
    不静默判 covered、不静默丢弃。"""
    proj, target = _project(tmp_path)
    map_path = _seed_ledger_lines(proj, target, {
        4: ["test_a.gd::t1"], 8: ["test_a.gd::t1"],
        10: ["test_b.gd::t2"], 11: ["test_b.gd::t2"],
    })
    mutants = _mutants_of(target.read_text(encoding="utf-8"), str(target))
    # 人工构造不可归属位点（行 999：文件外，任何语句 span 之外）
    ghost = Mutant(file=str(target), line=999, column=1, operator="+",
                   original="+", mutated="-", kind="AOR",
                   scope_id="s", n=999, stable_id="calc.gd#s#999")
    from godot_qa_toolkit.mutation.executor import _line_group_chunks
    chunks, groups, no_mapped = _line_group_chunks(
        str(target), str(proj), "res://tests/", "linux",
        mutants + [ghost],
        _selection_meta(map_path), None, 2.0, 60, 50, False, None,
        run_id="r1", identity=None, worker_channel=None, total_sites=9)
    assert [m.line for m in no_mapped] == [999], \
        "unattributable site must be named via no_mapped, not dropped"


# ----------------------------------------------------- coverage 预筛折叠


def _run_prefilter(executed, cov, inst, monkeypatch):
    """直驱 apply_coverage_prefilter：解析链 stub 返回 (cov, inst)，
    折叠逻辑在 helper 内生效。"""
    def fake_resolve(project_root, file_path, tests_glob, scripts=None,
                     binary_kind=None, identity=None, map_path=None):
        return cov, inst, None, "projection_live"

    monkeypatch.setattr(prefilter, "resolve_coverage_for_prefilter",
                        fake_resolve)
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        target = Path(td) / "calc.gd"
        target.write_text(SRC_MULTI)
        return prefilter.apply_coverage_prefilter(
            executed, str(target), td, "res://tests/", None, "linux",
            None, True, {})


def test_prefilter_folds_continuation_line_against_statement_coverage(
        monkeypatch):
    """covered 语句上的续行位点留在执行面；未覆盖语句上的续行位点按
    折叠锚判 uncovered（不因续行不在探针面而逃过预筛）。"""
    executed = _mutants_of(SRC_MULTI)
    cov = {4, 10, 11}
    inst = {4, 8, 10, 11}
    uncovered, pool = _run_prefilter(executed, cov, inst, monkeypatch)
    pool_lines = {m.line for m in pool}
    uncovered_lines = {m.line for m in uncovered}
    # 行 5/6（折叠到 4，covered）→ 执行面；行 8/9（折叠到 8，未覆盖）→
    # uncovered（含语句起始行上的 'and' 位点——语句未覆盖一并列出）；
    # 单行语句按自身行判定
    assert {5, 6, 10, 11} <= pool_lines, pool_lines
    assert uncovered_lines == {8, 9}, uncovered_lines


def test_prefilter_unattributable_site_keeps_d3_execution_face(monkeypatch):
    """不可归属行位点留在执行面——D3 锚不因折叠收窄。"""
    ghost = Mutant(file="calc.gd", line=999, column=1, operator="+",
                   original="+", mutated="-", kind="AOR")
    uncovered, pool = _run_prefilter([ghost], cov=set(), inst={4},
                                     monkeypatch=monkeypatch)
    assert pool == [ghost] and uncovered == []


# ------------------------------------------- 卡尺行级测试面（--lines）


def test_caliper_line_selection_resolves_folded_test_face(tmp_path):
    """--lines 选中续行位点：按折叠行取测试集合（不误报 no_mapped）；
    折叠映射随 selection 披露。"""
    proj, target = _project(tmp_path)
    _seed_ledger_lines(proj, target, {
        4: ["test_a.gd::t1"], 8: ["test_a.gd::t1"],
        10: ["test_b.gd::t2"],
    })
    sel = truth_select.resolve_line_group_selection(proj, str(target),
                                                    [5, 6, 9])
    assert sel["source"] == "line_mapping", sel
    assert sel["no_mapped_tests"] == []
    assert sorted(Path(s).name for s in sel["tests"]) == ["test_a.gd"]
    folded = sel.get("folded_lines") or {}
    assert folded.get("5") == 4 and folded.get("6") == 4 \
        and folded.get("9") == 8


def test_caliper_no_mapped_semantics_preserved_for_unmapped_lines(
        tmp_path):
    """无映射语义保持：无行事实且不可折叠归属的请求行仍进 no_mapped_tests。"""
    proj, target = _project(tmp_path)
    _seed_ledger_lines(proj, target, {4: ["test_a.gd::t1"]})
    sel = truth_select.resolve_line_group_selection(proj, str(target),
                                                    [4, 99])
    assert sel["source"] == "line_mapping"
    assert sel["no_mapped_tests"] == [99]
    sel = truth_select.resolve_line_group_selection(proj, str(target), [99])
    assert sel["source"] == "no_mapped_tests" and sel["tests"] == []


def test_caliper_fails_loud_without_map(tmp_path):
    proj, target = _project(tmp_path)
    with pytest.raises(MutationSelectionError):
        truth_select.resolve_line_group_selection(proj, str(target), [4])


def test_dry_run_lines_disclosure_keeps_raw_line_intersection():
    """卡尺求交保持原始行语义（SEE-1683 卡尺契约）：--lines 9 仍精确命中
    行 9 位点（--lines 8 不外溢到行 9 位点）；dry-run 披露与实跑同源。"""
    from godot_qa_toolkit.mutation.runner import _dry_run_lines_disclosure
    mutants = _mutants_of(SRC_MULTI)
    disc = _dry_run_lines_disclosure([9], mutants)
    assert disc["hit"] == [9]
    assert disc["requested"] == [9]
    assert disc["skipped_no_site"] == []
    disc = _dry_run_lines_disclosure([8], mutants)
    assert disc["hit"] == [8], \
        "line 8 has the 'and' LOGICAL site; raw intersection keeps it" \
        f" and must not leak to the line-9 site (got hit={disc['hit']})"
    assert disc["skipped_no_site"] == []
    disc = _dry_run_lines_disclosure([7], mutants)
    assert disc["skipped_no_site"] == [7], \
        "line 7 ('}') carries no site — named in skipped_no_site"


# ------------------------------------------------- 折叠映射具名披露


def test_plan_grouped_chunks_discloses_site_fold_in_ctx(tmp_path):
    """编排层折叠映射披露：ctx.site_fold 携带 folded_lines（非恒等项）
    与 unattributable_lines（不可归属负例具名）。"""
    proj, target = _project(tmp_path)
    map_path = _seed_ledger_lines(proj, target, {
        4: ["test_a.gd::t1"], 8: ["test_a.gd::t1"],
        10: ["test_b.gd::t2"], 11: ["test_b.gd::t2"],
    })
    mutants = _mutants_of(target.read_text(encoding="utf-8"), str(target))
    from godot_qa_toolkit.mutation.planning import _plan_grouped_chunks
    ctx: dict = {}
    _chunks, ctx_out, _settled = _plan_grouped_chunks(
        str(target), str(proj), "line", "res://tests/", "linux",
        mutants, target.read_text(encoding="utf-8"), None, 2.0, 60, 50,
        False, None, "r1", None, None, _selection_meta(map_path), 9, ctx)
    fold = ctx_out["site_fold"]
    assert fold["folded_lines"] == {"5": 4, "6": 4, "9": 8}  # pin: implementation-behavior: fold 上下文披露折叠行号 5 映射 4 行 9 映射 8
    assert fold["unattributable_lines"] == []


def test_plan_grouped_chunks_names_unattributable_lines_in_site_fold(tmp_path):
    """不可归属负例随编排披露具名（harden A10 缺口钉）：幽灵位点行必须
    出现在 ctx.site_fold.unattributable_lines，不得被静默清空；折叠映射
    披露同时保持。"""
    proj, target = _project(tmp_path)
    map_path = _seed_ledger_lines(proj, target, {
        4: ["test_a.gd::t1"], 8: ["test_a.gd::t1"],
        10: ["test_b.gd::t2"], 11: ["test_b.gd::t2"],
    })
    mutants = _mutants_of(target.read_text(encoding="utf-8"), str(target))
    # 人工构造不可归属位点（行 999：文件外，任何语句 span 之外）
    ghost = Mutant(file=str(target), line=999, column=1, operator="+",
                   original="+", mutated="-", kind="AOR",
                   scope_id="s", n=999, stable_id="calc.gd#s#999")
    from godot_qa_toolkit.mutation.planning import _plan_grouped_chunks
    ctx: dict = {}
    _chunks, ctx_out, _settled = _plan_grouped_chunks(
        str(target), str(proj), "line", "res://tests/", "linux",
        mutants + [ghost], target.read_text(encoding="utf-8"), None, 2.0,
        60, 50, False, None, "r1", None, None, _selection_meta(map_path),
        9, ctx)
    fold = ctx_out["site_fold"]
    assert fold["unattributable_lines"] == [999]
    assert fold["folded_lines"] == {"5": 4, "6": 4, "9": 8}  # pin: implementation-behavior: 不可归因行名披露路径 fold 折叠表第 6 行折 4


def test_summary_injects_site_fold_disclosure():
    """summary.site_fold 由 _inject_selection_block 单点注入；无折叠时
    不落键（报告形状零变化）。"""
    from godot_qa_toolkit.mutation.executor import _inject_selection_block
    s: dict = {}
    _inject_selection_block(s, {"selection_mode": "line",
                                "requested_jobs": 4,
                                "test_selection": {},
                                "site_fold": {"folded_lines": {"9": 8},
                                              "unattributable_lines": []}})
    assert s["site_fold"] == {"folded_lines": {"9": 8},
                              "unattributable_lines": []}
    s2: dict = {}
    _inject_selection_block(s2, {"selection_mode": "line",
                                 "requested_jobs": 4,
                                 "test_selection": {}})
    assert "site_fold" not in s2


# ------------------------------------------- 卡尺 CLI 报告投影（Doc 复核）


def test_caliper_cli_report_discloses_folded_lines(tmp_path, monkeypatch):
    """Doc 复核 §SPEC-001：卡尺 CLI（--lines 串行路径）经 `_core_caliper`
    重建 selection_meta 后，实际报告的 test_selection 必须保留折叠映射
    （不能只存在 Python API 返回值）；no_mapped_tests（不可归属负例具名）
    披露保持。"""
    from godot_qa_toolkit.mutation import runner as mutation_runner

    proj, target = _project(tmp_path)
    _seed_ledger_lines(proj, target, {
        4: ["test_a.gd::t1"], 8: ["test_a.gd::t1"], 10: ["test_b.gd::t2"],
    })

    def rec(root, timeout_s=60, tests_glob=None):
        return (0, "pass [passed]")

    monkeypatch.setattr(mutation_runner, "_run_gut_on_project", rec)
    monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
    # 行 11：有位点（return 1 的 boundary）但映射无该行事实 → 不可归属
    # 负例经 no_mapped_tests 具名；行 99 无位点 → skipped_no_site 披露
    r = runner_batch.run_mutation(
        str(target), str(proj), budget=10, select_lines=[5, 6, 9, 11, 99],
        reuse_coverage=False, select_mode="line")
    sel = r["summary"]["test_selection"]
    # 折叠映射随 CLI 报告透出（续行位点 → 语句起始行）
    assert sel.get("folded_lines") == {"5": 4, "6": 4, "9": 8}, sel  # pin: implementation-behavior: 卡尺命令行报告披露 folded_lines 键值第 9 行折 8
    # 不可归属负例（行 11：有位点、语句起始无行事实）保持具名
    assert 11 in sel.get("no_mapped_tests", []), sel
    assert r["summary"]["lines_selection"]["skipped_no_site"] == [99]


def test_caliper_dry_run_report_discloses_folded_lines(tmp_path, monkeypatch):
    """dry-run 预览与实跑同一 selection_meta 投影——折叠映射在 dry-run
    报告同样在场（SEE-1691 §SPEC-002 dry-run 语义一致）。"""
    from godot_qa_toolkit.mutation import runner as mutation_runner

    proj, target = _project(tmp_path)
    _seed_ledger_lines(proj, target, {
        4: ["test_a.gd::t1"], 8: ["test_a.gd::t1"], 10: ["test_b.gd::t2"],
    })
    monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
    r = runner_batch.run_mutation(
        str(target), str(proj), budget=10, dry_run=True,
        select_lines=[5, 6, 9], reuse_coverage=False, select_mode="line")
    sel = r["summary"]["test_selection"]
    assert sel.get("folded_lines") == {"5": 4, "6": 4, "9": 8}, sel  # pin: implementation-behavior: dry_run 试跑报告折叠映射第 5 行折叠 4 处
