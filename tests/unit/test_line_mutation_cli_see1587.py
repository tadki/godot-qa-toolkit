"""SEE-1587 §SPEC-004 — mutation 行级选面 / CLI 判据。

覆盖：
- `--select line` 为默认主语义（fn/file 显式校准视图、full 唯一全脸审计）；
- `--lines` 单行/连续区间/多段规格解析与位点求交披露
  （requested / hit / skipped_no_site；全部无位点显式失败）；
- `--mutation` 消费位点所在行的测试集合（行级并集单 glob），无映射测试
  位点照常执行并披露 no_mapped_tests；
- 默认整文件：按 `frozenset(line→tests)` 签名分组（同签名共享一个 glob，
  禁止一行一组）；无映射测试位点按 uncovered 口径标记不静默丢弃；
- coverage prefilter 消费映射派生链（/2 投影缓存绑定映射内容与执行证据 →
  live 现场投影；身份/绑定漂移逐层披露不假过滤；SEE-1594 A04：/1 手动
  store 已退役）；显式 `--tests` 披露未使用行级选面。
"""


from __future__ import annotations

from godot_qa_toolkit.mutation import runner_batch  # noqa: E402,F401 — SEE-1831② 补丁宿主随定义模块（E4a 可见）

import hashlib
import json
import subprocess as sp
from pathlib import Path
from types import SimpleNamespace

import pytest

from godot_qa_toolkit.mutation.truth_lines import SELECT_ROOT


from godot_qa_toolkit import cli
from godot_qa_toolkit import coverlink
from godot_qa_toolkit.mutation import planner, runner, truth_select
from godot_qa_toolkit.coverlink import save_coverage
from godot_qa_toolkit.digest import sha256_file
from godot_qa_toolkit.mutation.prefilter import resolve_coverage_for_prefilter
from godot_qa_toolkit.attrmap.map_source import MutationSelectionError
from godot_qa_toolkit.mutation.truth_select import parse_lines_spec
from godot_qa_toolkit import cli_mutation_run
from godot_qa_toolkit.digest import sha256_file

from tests.unit.attribution_fixtures import install_recipe, line_facts_map

SRC = ("extends RefCounted\n"
       "\n"
       "func add(a, b):\n"
       "\treturn a + b\n"
       "\n"
       "func sub(a, b):\n"
       "\treturn a - b\n"
       "\n"
       "func mul(a, b):\n"
       "\treturn a * b\n"
       "\n"
       "func div(a, b):\n"
       "\treturn a / b\n")

KILL_TAIL = "* test_x\n\t\ttest_x [Failed]"


# ------------------------------------------------------------ CLI / 参数解析


def test_select_default_is_line_and_choices_preserved():
    from godot_qa_toolkit.cli import build_parser
    args = build_parser().parse_args(
        ["mutation", "f.gd", "--project-root", "p"])
    assert args.select_mode == "line"
    for mode in ("line", "fn", "file", "full"):
        a = build_parser().parse_args(
            ["mutation", "f.gd", "--project-root", "p", "--select", mode])
        assert a.select_mode == mode


def test_parse_lines_spec_single_range_multi():
    assert parse_lines_spec("42") == [42]
    assert parse_lines_spec("10-13") == [10, 11, 12, 13]
    assert parse_lines_spec("10-12,30,35-36") == [10, 11, 12, 30, 35, 36]
    assert parse_lines_spec(" 7 , 9-10 ") == [7, 9, 10]


def test_parse_lines_spec_rejects_malformed():
    # "0-5": 区间下界非正（lo<=0 守卫）——单值 "0" 走另一分支；此处钉死
    # 区间形态的非正下界同样拒绝（硬化补盲：TS5 注入存活点）。
    for bad in ("", "0", "0-5", "-3", "20-10", "a", "1-", "1,,2", "3-2"):
        with pytest.raises(ValueError):
            parse_lines_spec(bad)


def test_dispatch_parses_lines_before_any_run(monkeypatch):
    """非法规格在任何 GUT/映射工作前以参数错误契约收口（ok=false）。"""
    args = SimpleNamespace(
        files=["f.gd"], project_root="p", budget=10, timeout=60,
        dry_run=False, tests=None, jobs=None,
        mutation_warning=50, timeout_factor=2.0, mutate_all=False,
        mutation=None, lines="20-10", worker_channel=False,
        select_mode="line", attribution_map=None, attribution_auto=True,
        no_reuse_coverage=False, godot_bin=None)
    from godot_qa_toolkit.attrmap.map_source import MutationSelectionError
    # cmd_mutation 捕获 ValueError → ok=false JSON；此处直接验证派发前抛错
    with pytest.raises(ValueError):
        cli._dispatch_mutation(args, "linux")


# ------------------------------------------------------------ planner 卡尺求交


def _fake_mutants(*lines):
    return [SimpleNamespace(stable_id=f"f.gd#s#i{i}", line=ln)
            for i, ln in enumerate(lines)]


def test_plan_selection_discloses_requested_hit_skipped():
    mutants = _fake_mutants(4, 4, 7, 10)
    # SEE-1691 §SPEC-004：store 缝合面扩了 load_manifest（行寻址差分复用）
    store = SimpleNamespace(load_entries=lambda: ("prior",),
                            load_manifest=lambda: None)
    disclosures: dict = {}
    prior, _, _, disc, executed, _ = planner._plan_selection(
        store, mutants, None, [4, 6, 7], disclosures)
    assert prior == ("prior",)
    assert [m.line for m in executed] == [4, 4, 7]
    assert disc["lines_selection"] == {
        "requested": [4, 6, 7], "requested_count": 3,
        "hit": [4, 7], "hit_count": 2, "skipped_no_site": [6],
    }
    assert disc["selected"] is True and disc["executed"] == 3


def test_plan_selection_all_no_site_fails_loud():
    mutants = _fake_mutants(4, 7)
    store = SimpleNamespace(load_entries=lambda: {})
    with pytest.raises(ValueError, match="no mutation sites"):
        planner._plan_selection(store, mutants, None, [99, 100], {})


def test_plan_selection_unknown_id_still_fails_loud():
    store = SimpleNamespace(load_entries=lambda: {})
    with pytest.raises(ValueError, match="no mutation sites"):
        planner._plan_selection(store, _fake_mutants(4), ["nope#x#1"], None, {})


# ------------------------------------------------------------ 行级选面解析


def _project(tmp_path: Path) -> tuple[Path, Path]:
    proj = tmp_path / "proj"
    (proj / "tests" / "unit").mkdir(parents=True)
    (proj / "addons" / "gut").mkdir(parents=True)
    (proj / "addons" / "gut" / "gut_cmdln.gd").write_text("# stub\n")
    (proj / "tests" / "unit" / "test_a.gd").write_text(
        "extends GutTest\nfunc t1() -> void:\n\tpass\n")
    (proj / "tests" / "unit" / "test_b.gd").write_text(
        "extends GutTest\nfunc t2() -> void:\n\tpass\n")
    target = proj / "calc.gd"
    target.write_text(SRC)
    install_recipe(proj)
    return proj, target


def _map_doc(proj: Path, target: Path,
             line_to_tests: dict[int, list[str]],
             extra_script_lines: "dict[str, dict[int, list[int]]] | None" = None
             ) -> dict:
    """构造与磁盘绑定的 /6 映射（行事实主真值；含 tests_face/file_sha256）。"""
    import tests.unit.attribution_fixtures as attribution_fixtures
    from godot_qa_toolkit.measurement.recipe import build_recipe
    recipe, error = build_recipe(proj)
    assert error is None, error
    # C3-R23（R1）：夹具携带真实注入域存储哈希（工具链面进新鲜判定）
    raw = attribution_fixtures.report_recipe_hash(proj)
    pristine = attribution_fixtures.pristine_recipe_hash(proj)
    rel = str(target.resolve().relative_to(proj.resolve()))
    test_to_lines: dict[str, dict[str, list[int]]] = {}
    for ln, idents in line_to_tests.items():
        for ident in idents:
            test_to_lines.setdefault(ident, {}).setdefault(rel, []).append(ln)
    for ident, by_rel in (extra_script_lines or {}).items():
        for r, lns in by_rel.items():
            test_to_lines.setdefault(ident, {}).setdefault(r, []).extend(lns)
    test_files: dict[str, list[str]] = {}
    for ident in test_to_lines:
        test_files.setdefault(ident, []).append(rel)
    face = {}
    for gd in sorted((proj / "tests").rglob("*.gd")):
        face[str(gd.relative_to(proj))] = hashlib.sha256(
            gd.read_bytes()).hexdigest()
    arm = {
        "test_to_files": {k: sorted(v) for k, v in test_files.items()},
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
    inst = sorted({1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13})
    return {
        "schema_version": "test-attribution/7",
        "report_recipe_hash": raw, "recipe_hash_pristine": pristine,
        "project_root": str(proj), "identity": "res://script::test_name",
        "causal": {"enabled": False},
        "file_sha256": {rel: hashlib.sha256(
            target.read_bytes()).hexdigest()},

        # C3-R16/R18：map 必带 verdict 表与 feature 指纹。C3-R20 迁移
        # （B）：指纹按目录实算——夹具有 demo.feature，空集会被判 new 漂移。
        "test_verdicts": {},
        "feature_sha256": attribution_fixtures._feature_sha_of(proj),
        "target_files": [rel], "tests_face": face,
        "instrumentable_lines": {rel: inst},
        "arms": {"gut_full": arm},
        "arms_state": {"gut_full": {"state": "valid", "bundles": 1,
                                    "pairs": 1}},
        "notes": [],
    }


def _write_map(proj: Path, doc: dict) -> str:
    out = proj / ".qa-cache" / "attribution-map.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    return str(out)


def _line_map(proj: Path, target: Path) -> str:
    """行 4/7 → test_a；行 10 → test_b；行 13 无映射（身份 = 运行时注册表
    裸名形态：GUT CollectedScript.get_filename() = path.get_file()）。
    B08-1 等价适配：账本供面（返回账本标识路径）。"""
    from tests.unit.attribution_fixtures import line_facts_map

    rel = str(target.resolve().relative_to(proj.resolve()))
    line_facts_map(proj, {"test_a.gd::t1": {rel: [4, 7]},
                          "test_b.gd::t2": {rel: [10]}},
                   instrumentable={rel: [4, 7, 10]})
    return str(proj / ".qa-cache" / "ledger-v1")


def test_line_script_sets_handles_res_identity_and_script_lane():
    """B08-1 等价适配：入参改账本覆盖包（pack）。line_scripts 值为
    res:// 脚本路径（basename 归一等价旧 line_to_tests 身份脚本段）；
    script_rows = script 车道。"""
    pack = {
        "line_scripts": {"4": ["res://tests/unit/test_a.gd"],
                         "7": ["res://tests/unit/test_a.gd",
                               "res://tests/unit/test_b.gd"]},
        "script_rows": {"res://tests/unit/test_b.gd": [13]},
    }
    sets = truth_select._line_script_sets(pack, {4, 7, 13, 99})
    assert sets[4] == {"test_a.gd"}
    assert sets[7] == {"test_a.gd", "test_b.gd"}
    # 脚本车道行事实（before_all 等）计入该脚本测试面
    assert sets[13] == {"test_b.gd"}
    assert 99 not in sets


def test_resolve_line_group_selection_union_and_no_mapped(tmp_path):
    proj, target = _project(tmp_path)
    _line_map(proj, target)
    sel = truth_select.resolve_line_group_selection(proj, str(target), [4, 7])
    assert sel["source"] == "line_mapping"
    assert sel["no_mapped_tests"] == []
    assert sorted(Path(s).name for s in sel["tests"]) == ["test_a.gd"]
    sel_dir = proj / SELECT_ROOT / sel["tests_glob"].split("/")[-2]
    wrappers = sorted(p.name for p in sel_dir.glob("*.gd"))
    assert wrappers == ["test_a.gd"]
    # 混合：7 命中、13 无映射 → 并集只含 test_a，13 进 no_mapped 披露
    sel = truth_select.resolve_line_group_selection(proj, str(target),
                                                    [7, 13, 99])
    assert sel["source"] == "line_mapping"
    assert sel["no_mapped_tests"] == [13, 99]
    # 全部无映射 → no_mapped_tests 终态（无 glob；消费侧决定 uncovered/执行）
    sel = truth_select.resolve_line_group_selection(proj, str(target), [13])
    assert sel["source"] == "no_mapped_tests" and sel["tests"] == []
    assert sel["tests_glob"] is None and sel["no_mapped_tests"] == [13]


def test_resolve_line_group_selection_fails_loud_without_map(tmp_path):
    proj, target = _project(tmp_path)
    # 无映射 → 文件级 fail-loud（不静默回退全脸）
    with pytest.raises(MutationSelectionError):
        truth_select.resolve_line_group_selection(proj, str(target), [4])


# ------------------------------------------------------------ 行级签名分组


def _mutants_for(target: Path):
    from godot_qa_toolkit.mutation.ops import _collect_mutations
    from godot_qa_toolkit.mutation.scopemanifest import build_manifest
    src = target.read_text(encoding="utf-8")
    _, _, mutants, _ = build_manifest(
        src, str(target), _collect_mutations(src, str(target)))
    return mutants


def test_line_group_chunks_groups_by_signature_not_by_line(tmp_path):
    proj, target = _project(tmp_path)
    map_path = _line_map(proj, target)
    mutants = _mutants_for(target)
    by_line = {}
    for m in mutants:
        by_line.setdefault(m.line, []).append(m)
    # 夹具自检：4/7（test_a 签名）与 10（test_b 签名）与 13（无映射）都有位点
    assert {4, 7, 10, 13} <= set(by_line)
    from godot_qa_toolkit.mutation.executor import _line_group_chunks
    selection_meta = {"source": "runtime_mapping",
                      "tests": ["res://tests/unit/test_a.gd",
                                "res://tests/unit/test_b.gd"],
                      "mapping": {"path": map_path}}
    chunks, groups, no_mapped = _line_group_chunks(
        str(target), str(proj), "res://tests/", "linux", mutants,
        selection_meta, None, 2.0, 60, 50, False, None,
        run_id="r1", identity=None, worker_channel=None, total_sites=9)
    # 同签名行（4 与 7）共享一个 chunk——组数按测试集合数，不是行数
    assert len(groups) == 2
    sigs = [set(g["signature"]) for g in groups]
    assert {"test_a.gd"} in sigs and {"test_b.gd"} in sigs
    assert len(chunks) == 2
    # 各 chunk 的 glob 只承载该签名的脚本
    for ch, g in zip(chunks, groups):
        sel_dir = proj / SELECT_ROOT / \
            ch["tests_glob"].split("/")[-2]
        assert sorted(p.name for p in sel_dir.glob("*.gd")) == g["signature"]
        assert ch["retry_ids"]
    # 无映射行（13）位点：以 Mutant 形态返回（与 prefilter uncovered 同
    # 形态，报告层统一转 uncovered 记录）——不执行、不静默丢弃
    assert no_mapped and {m.line for m in no_mapped} == {13}
    executed_ids = {i for ch in chunks for i in ch["retry_ids"]}
    assert not ({m.stable_id for m in by_line[13]} & executed_ids)


def test_select_line_goes_through_orchestration_not_serial_fast_path(
        tmp_path, monkeypatch):
    """默认 line 分组需要 per-group glob → 单文件也必须走编排路径。"""
    proj, target = _project(tmp_path)
    _line_map(proj, target)
    args = SimpleNamespace(
        files=[str(target)], project_root=str(proj), budget=10, timeout=60,
        dry_run=False, tests=None, jobs=None,
        mutation_warning=50, timeout_factor=2.0, mutate_all=False,
        mutation=None, lines=None, worker_channel=False,
        select_mode="line", attribution_map=None, attribution_auto=True,
        no_reuse_coverage=False, godot_bin=None)
    calls = {}
    from godot_qa_toolkit.mutation import executor as ex
    def _fake_run_files(*a, **k):
        calls["mode"] = "files"
        return {"results": [{"summary": {}}], "jobs": 1, "ok": True}

    monkeypatch.setattr(ex, "run_mutation_files", _fake_run_files)
    monkeypatch.setattr(ex, "run_mutation_serial",
                        lambda *a, **k: calls.setdefault("mode", "serial"))
    cli._dispatch_mutation(args, "linux")
    assert calls.get("mode") == "files"


# ------------------------------------------------------------ 卡尺行级测试面


class _GutRecorder:
    def __init__(self):
        self.globs: list = []

    def __call__(self, root, timeout_s=60, tests_glob=None):
        self.globs.append(tests_glob)
        if len(self.globs) == 1:
            return (0, "pass [passed]")
        return (1, KILL_TAIL)


def _id_on_line(target: Path, line: int) -> str:
    for m in _mutants_for(target):
        if m.line == line:
            return m.stable_id
    raise AssertionError(f"no mutant on line {line}")


def test_mutation_caliper_uses_line_test_set(tmp_path, monkeypatch):
    proj, target = _project(tmp_path)
    _line_map(proj, target)
    rec = _GutRecorder()
    monkeypatch.setattr(runner, "_run_gut_on_project", rec)
    r = runner_batch.run_mutation(
        str(target), str(proj), budget=10, select_ids=[_id_on_line(target, 4)],
        reuse_coverage=False, select_mode="line")
    # 行 4 的测试集 = test_a → 单 glob 只含 test_a（非文件级双脚本面）
    assert rec.globs and all(g and SELECT_ROOT in g
                             for g in rec.globs)
    sel_dir = proj / SELECT_ROOT / rec.globs[0].split("/")[-2]
    assert sorted(p.name for p in sel_dir.glob("*.gd")) == ["test_a.gd"]
    assert r["summary"]["test_selection"]["source"] == "line_mapping"


def test_mutation_caliper_no_mapped_tests_executes_with_disclosure(
        tmp_path, monkeypatch):
    proj, target = _project(tmp_path)
    _line_map(proj, target)
    rec = _GutRecorder()
    monkeypatch.setattr(runner, "_run_gut_on_project", rec)
    r = runner_batch.run_mutation(
        str(target), str(proj), budget=10,
        select_ids=[_id_on_line(target, 13)], reuse_coverage=False,
        select_mode="line")
    # 无映射测试位点：公平重跑通道照常执行（不静默丢弃），显式披露
    assert r["summary"]["test_selection"]["source"] == "no_mapped_tests"
    assert r["summary"]["test_selection"]["no_mapped_tests"] == [13]
    assert rec.globs  # baseline + mutant 真的跑了


def test_lines_caliper_multi_segment_union_and_disclosure(tmp_path,
                                                          monkeypatch):
    proj, target = _project(tmp_path)
    _line_map(proj, target)
    rec = _GutRecorder()
    monkeypatch.setattr(runner, "_run_gut_on_project", rec)
    # 4-7 覆盖 4（test_a）与 7（test_a）；6 无位点 → skipped 披露
    r = runner_batch.run_mutation(
        str(target), str(proj), budget=10, select_lines=[4, 5, 6, 7],
        reuse_coverage=False, select_mode="line")
    disc = r["summary"].get("lines_selection") or {}
    assert disc.get("requested") == [4, 5, 6, 7]
    assert disc.get("hit") == [4, 7]
    assert disc.get("skipped_no_site") == [5, 6]
    assert r["summary"]["test_selection"]["source"] == "line_mapping"
    sel_dir = proj / SELECT_ROOT / rec.globs[0].split("/")[-2]
    assert sorted(p.name for p in sel_dir.glob("*.gd")) == ["test_a.gd"]


def test_lines_caliper_all_no_site_fails_loud(tmp_path, monkeypatch):
    proj, target = _project(tmp_path)
    _line_map(proj, target)
    rec = _GutRecorder()
    monkeypatch.setattr(runner, "_run_gut_on_project", rec)
    with pytest.raises(ValueError, match="no mutation sites"):
        runner_batch.run_mutation(str(target), str(proj), budget=10,
                            select_lines=[999], reuse_coverage=False,
                            select_mode="line")
    assert not rec.globs  # 零 GUT 调用


def test_explicit_tests_discloses_line_selection_not_used(tmp_path,
                                                          monkeypatch):
    proj, target = _project(tmp_path)
    _line_map(proj, target)
    rec = _GutRecorder()
    monkeypatch.setattr(runner, "_run_gut_on_project", rec)
    r = runner_batch.run_mutation(str(target), str(proj), budget=10,
                            tests_glob="res://tests/", reuse_coverage=False,
                            select_mode="line")
    meta = r["summary"]["test_selection"]
    assert meta["source"] == "explicit_tests"
    assert "line-level selection" in meta["reason"]
    assert all(g == "res://tests/" for g in rec.globs)


# ------------------------------------------------------------ prefilter 投影链


def test_prefilter_live_projection_then_cache(tmp_path):
    proj, target = _project(tmp_path)
    map_path = _line_map(proj, target)
    # B07b 账本口径：行事实种账本（4/7 → test_a、10 → test_b、inst 1..13）。
    line_facts_map(proj, {"test_a.gd::t1": {"calc.gd": [4, 7]},
                          "test_b.gd::t2": {"calc.gd": [10]}},
                   instrumentable={"calc.gd": list(range(1, 14))})
    glob = "res://.gqt-attr-select/proj-test/"
    cov, inst, reason, source = resolve_coverage_for_prefilter(
        str(proj), str(target), glob,
        scripts=["res://tests/unit/test_a.gd"])
    assert source == "projection_live" and reason is None
    assert cov == {4, 7}
    assert inst == set(range(1, 14))
    # /2 落盘 → 第二次命中投影缓存
    cov2, inst2, reason2, source2 = resolve_coverage_for_prefilter(
        str(proj), str(target), glob,
        scripts=["res://tests/unit/test_a.gd"])
    assert source2 == "projection_store" and cov2 == {4, 7}
    # 双脚本并集
    cov3, _inst3, _r3, source3 = resolve_coverage_for_prefilter(
        str(proj), str(target), "res://.gqt-attr-select/both/",
        scripts=["res://tests/unit/test_a.gd",
                 "res://tests/unit/test_b.gd"])
    assert source3 == "projection_live" and cov3 == {4, 7, 10}


def test_prefilter_store_takes_priority(tmp_path):
    """SEE-1594 A04/A05（B07b 账本绑定口径）：store 层 = /2 派生缓存
    （绑定账本指纹）；命中优先于 live 投影——种子行事实不同于缓存事实
    可证先后。"""
    proj, target = _project(tmp_path)
    _line_map(proj, target)
    # 账本行事实 {4,7}；缓存条目写 {2}——store 命中优先于账本 live 可证。
    line_facts_map(proj, {"test_a.gd::t1": {"calc.gd": [4, 7]}},
                   instrumentable={"calc.gd": [1, 2, 3, 4, 5, 6]})
    from godot_qa_toolkit.attrmap import ledger_entry as _le
    fingerprint = _le.ledger_fingerprint(str(proj))
    glob = "res://tests/"
    binding = {"source": coverlink.PROJECTION_SOURCE_LEDGER,
               "ledger_fingerprint": fingerprint,
               "tests_glob": glob,
               "target_file_sha256": sha256_file(target)}
    assert save_coverage({2}, 6, str(proj), str(target), glob,
                         instrumentable_lines={1, 2, 3, 4, 5, 6},
                         projection=binding) is True
    cov, inst, reason, source = resolve_coverage_for_prefilter(
        str(proj), str(target), glob,
        scripts=["res://tests/unit/test_a.gd"])
    assert source == "projection_store" and cov == {2}


def test_prefilter_stale_map_falls_back_unfiltered_with_reasons(tmp_path):
    proj, target = _project(tmp_path)
    _line_map(proj, target)
    # B07b 账本口径：行事实种账本后改目标 → 记录过期 → live 层按 P6
    # 回退不过滤（宁多跑不假过滤）。
    line_facts_map(proj, {"test_a.gd::t1": {"calc.gd": [4, 7]}},
                   instrumentable={"calc.gd": [4, 7]})
    target.write_text(SRC.replace("\treturn a + b", "\treturn a + b + 0"))
    cov, inst, reason, state = resolve_coverage_for_prefilter(
        str(proj), str(target), "res://.gqt-attr-select/x/",
        scripts=["res://tests/unit/test_a.gd"])
    assert cov is None and inst is None
    assert state == "store_miss"
    # B07b 改钉（账本口径）：stale 原因经账本记录过期具名
    assert "ledger records stale" in (reason or "")


def test_prefilter_identity_drift_reason_kept_in_fallback(tmp_path):
    proj, target = _project(tmp_path)
    _line_map(proj, target)
    # B08-1：绑定包改账本口径（PROJECTION_SOURCE_LEDGER + 账本指纹 +
    # 目标 sha，公开名构造）；store 条目身份漂移（gut_addon_hash）→
    # 基础 provenance 具名 identity drift → 未命中回退。
    from godot_qa_toolkit.attrmap import ledger_entry as _le
    binding = {
        "source": coverlink.PROJECTION_SOURCE_LEDGER,
        "ledger_fingerprint": _le.ledger_fingerprint(str(proj)),
        "tests_glob": "res://tests/",
        "target_file_sha256": sha256_file(target),
    }
    glob = "res://tests/"
    from godot_qa_toolkit.mutation.identity import identity_pack
    ident = identity_pack(str(proj), "linux")
    assert save_coverage({2}, 6, str(proj), str(target), glob,
                         instrumentable_lines={1, 2, 3},
                         identity=dict(ident, gut_addon_hash="drifted"),
                         projection=binding) is True
    cov, inst, reason, state = resolve_coverage_for_prefilter(
        str(proj), str(target), glob, scripts=None, identity=ident)
    assert cov is None
    assert "identity drift" in (reason or "")


def test_mutation_default_line_mode_uses_projection_prefilter(tmp_path,
                                                              monkeypatch):
    """默认 line 模式单文件串行路径：prefilter 经行事实投影生效，
    不再常态 store miss（披露 source=projection_live）。"""
    proj, target = _project(tmp_path)
    _line_map(proj, target)
    # B07b 账本口径：行事实种账本（4/7 → test_a、10 → test_b、inst 1..13；
    # 行 13 无行事实 → uncovered 标记）。
    line_facts_map(proj, {"test_a.gd::t1": {"calc.gd": [4, 7]},
                          "test_b.gd::t2": {"calc.gd": [10]}},
                   instrumentable={"calc.gd": list(range(1, 14))})
    rec = _GutRecorder()
    monkeypatch.setattr(runner, "_run_gut_on_project", rec)
    # 行 10（test_b）无 test_a 覆盖 → 但文件级测试面含 test_a+test_b →
    # 文件级投影覆盖 4/7/10 全部 → 无 uncovered；行 13 无映射 → 不在
    # 文件级测试面的行事实 → 文件级投影未覆盖 → uncovered 标记
    r = runner_batch.run_mutation(str(target), str(proj), budget=50,
                            reuse_coverage=True, select_mode="line")
    pf = r["summary"]["coverage_prefilter"]
    assert pf["source"] == "projection_live"
    uncovered = [f for f in r["failures"] if f["verdict"] == "uncovered"]
    assert all(f["line"] == 13 for f in uncovered)
    assert r["summary"].get("test_selection", {}).get("source") \
        == "runtime_mapping"

def test_projection_requires_full_res_identity():
    """SEE-1594 A12：行事实按完整 res:// 身份归属——全路径身份与全路径
    selection 精确匹配（选面侧 `_line_script_sets` 的名字解析含同名歧义
    披露，属另一机制，不受投影侧影响）。"""
    # B08-1：入参改账本覆盖包形态（line_scripts/test_rows/script_rows，
    # 键面见契约 ledger-interface.md §11.3）。
    pack = {
        "line_scripts": {"4": ["res://tests/unit/test_a.gd"],
                         "7": ["res://tests/unit/test_a.gd"]},
        "test_rows": {"res://tests/unit/test_a.gd::t1": [4, 7]},
        "script_rows": {"res://tests/unit/test_b.gd": [10]},
    }
    sets = truth_select._line_script_sets(pack, {4, 10})
    assert sets[4] == {"test_a.gd"}
    assert sets[10] == {"test_b.gd"}


def test_all_no_mapped_sites_settle_uncovered_result(tmp_path, monkeypatch):
    """默认 line 模式 + 取消 prefilter：全部位点落在无映射行 → 定终态
    uncovered（零执行、报告留痕、不进 ok 门禁）。"""
    proj, target = _project(tmp_path)
    # 映射只覆盖无变异位点的行 2（契约仍成立：文件级选面有效）
    doc = _map_doc(proj, target, {2: ["test_a.gd::t1"]})
    map_path = _write_map(proj, doc)
    from godot_qa_toolkit.mutation import executor as ex
    chunks, ctx, settled = ex._plan_file_chunks(
        str(target), str(proj), 50, 60, "res://tests/", 1, "linux",
        50, 2.0, False, False,
        {"res://tests/": {"rc": 0, "tail": "", "elapsed": 0.1}},
        auto_selection={
            "source": "runtime_mapping",
            "tests": ["res://tests/unit/test_a.gd"],
            "mapping": {"path": map_path}}, select_mode="line")
    assert chunks == [] and ctx is None and settled is not None
    assert settled["ok"] is True
    assert settled["summary"]["uncovered"] == len(settled["failures"]) > 0
    assert all(f["verdict"] == "uncovered" for f in settled["failures"])
    assert settled["summary"]["file"] == str(target)


def test_plan_file_chunks_records_requested_jobs(tmp_path):
    """SEE-1589 M5 硬化：并行规划 ctx 必须携带 requested_jobs，供 _inject_one
    在签名组数 < 请求并发时披露 jobs_limit_reason=selection_groups。"""
    proj, target = _project(tmp_path)
    # B08-1 等价适配：行事实账本供面（同线事实集 4/7→t1、10→t2）。
    map_path = _line_map(proj, target)
    from godot_qa_toolkit.mutation import executor as ex
    chunks, ctx, settled = ex._plan_file_chunks(
        str(target), str(proj), 50, 60, "res://tests/", 16, "linux",
        50, 2.0, False, False,
        {"res://tests/": {"rc": 0, "tail": "", "elapsed": 0.1}},
        auto_selection={
            "source": "runtime_mapping",
            "tests": ["res://tests/unit/test_a.gd"],
            "mapping": {"path": map_path}}, select_mode="line")
    assert ctx is not None, "有可执行位点时规划 ctx 不得为空"
    assert ctx.get("requested_jobs") == 16, \
        "并行规划 ctx 必须记录 requested_jobs（并发上限披露依据）"


def test_prefilter_projection_handles_res_identity(tmp_path):
    """端到端回归（B07b 账本口径）：账本行事实身份为全路径（res://）时
    投影并集仍非空——修复前按裸名比对会静默产出空 covered（全量假
    uncovered）。"""
    proj, target = _project(tmp_path)
    line_facts_map(proj, {
        "res://tests/unit/test_a.gd::t1": {"calc.gd": [4, 7]}},
        instrumentable={"calc.gd": [4, 7]})
    cov, inst, reason, source = resolve_coverage_for_prefilter(
        str(proj), str(target), "res://.gqt-attr-select/res-ident/",
        scripts=["res://tests/unit/test_a.gd"])
    assert source == "projection_live" and reason is None
    assert cov == {4, 7}


def test_merge_results_passes_coverage_prefilter_through():
    """编排合并必须透出 prefilter 来源（§SPEC-006 证据面）：dict 计数跨分片
    求和、source 取首个非空；字符串 miss 态保持最后写入者。"""
    from godot_qa_toolkit.mutation.executor import _merge_results
    chunks = [{"file": "a.gd", "total_sites": 4, "attention": None},
              {"file": "a.gd", "total_sites": 4, "attention": None}]
    results = [
        {"ok": True, "summary": {"coverage_prefilter": {
            "source": "projection_live", "uncovered": 1,
            "covered_executed": 2}, "mutants": 2},
         "failures": []},
        {"ok": True, "summary": {"coverage_prefilter": {
            "source": "projection_store", "uncovered": 2,
            "covered_executed": 1}, "mutants": 1},
         "failures": []},
    ]
    merged = _merge_results(chunks, results, jobs=2)
    pf = merged["results"][0]["summary"]["coverage_prefilter"]
    assert pf == {"source": "projection_live", "uncovered": 3,
                  "covered_executed": 3}


def test_line_group_chunk_carries_group_test_set(tmp_path):
    """行级分组 chunk 携带组内测试集（worker prefilter 投影按组面，不用
    文件级并集冒充）。"""
    proj, target = _project(tmp_path)
    map_path = _line_map(proj, target)
    mutants = _mutants_for(target)
    from godot_qa_toolkit.mutation.executor import _line_group_chunks
    selection_meta = {"source": "runtime_mapping",
                      "tests": ["res://tests/unit/test_a.gd",
                                "res://tests/unit/test_b.gd"],
                      "mapping": {"path": map_path}}
    chunks, groups, _nm = _line_group_chunks(
        str(target), str(proj), "res://tests/", "linux", mutants,
        selection_meta, None, 2.0, 60, 50, False, None,
        run_id="r1", identity=None, worker_channel=None, total_sites=9)
    assert chunks
    for ch, g in zip(chunks, groups):
        # 组面脚本 ⊆ 文件级并集，且与签名一致
        assert sorted(Path(t).name for t in
                      ch["selection_meta"]["tests"]) == g["signature"]
        assert ch["selection_meta"]["source"] == "runtime_mapping"
        assert ch["selection_mode"] == "line"
