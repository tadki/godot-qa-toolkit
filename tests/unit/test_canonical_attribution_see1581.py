"""SEE-1581 §SPEC-083 — canonical 可选 per-test 归属模式（试验，默认关闭）。

判据覆盖：
- 归属形态探针/注册块的生成（默认关闭字节不变、开启后 per-id 变量唯一）；
- GUT per-test 生命周期钩子与 finalizer 的归属排空接线；
- 行级主真值映射聚合（SEE-1587：行事实为主，file/function 派生）与无主
  命中披露；
- 默认关闭路径报告零新增键（既有输出形状不变）。
"""


from __future__ import annotations

import json
import re
import subprocess as sp
from pathlib import Path

import pytest

from godot_qa_toolkit.measurement.attribution import (
    ATTRIBUTION_SCHEMA,
    build_attribution_map,
)
from godot_qa_toolkit.measurement.probe_templates import (
    _ATTR_CTX_GD,
    _ATTR_PRE_HOOK_GD,
    _ATTR_FLUSHER_GD,
    _PRE_HOOK_GD,
    _FLUSHER_GD,
)
from godot_qa_toolkit.measurement.orchestrator import (
    run_measurement,
)
from godot_qa_toolkit.coverage.runner import (
    _flag_probe_block,
    instrument_blocks,
    _probe_calls,
    rewrite_call_sites,
)

TARGET_SRC = """extends RefCounted


func work(n: int) -> int:
\tvar acc = 0
\tfor i in range(n):
\t\tacc += i
\treturn acc
"""

SINK = "qa-coverage-hits-GQTUUIDSENTINEL-0badf00d.txt"


@pytest.fixture(autouse=True)
def _restore_subprocess():
    orig_run = sp.run
    yield
    sp.run = orig_run


# ---------------------------------------------------------------- probe 形态


def test_probe_calls_default_unchanged():
    line_to_id = {4: 0, 5: 1}
    out = "".join(_probe_calls(TARGET_SRC, line_to_id, True, SINK))
    assert "__qa_cov_probe_m_0badf00d[0] = 1" in out
    assert "gqt_cov_cur_test" not in out
    assert "gqt_cov_attr" not in out


def test_probe_calls_attribution_emits_identity_writes():
    line_to_id = {4: 0, 5: 1}
    out = "".join(_probe_calls(TARGET_SRC, line_to_id, True, SINK,
                               attribution=True))
    # hit 级（无 attr_probe_ids）：两处探针都带归属块
    assert out.count("Engine.get_meta(\"gqt_cov_ctx\", 0)") == 2
    assert out.count("Engine.get_meta(\"gqt_cov_phase\", 0)") == 2
    for pid in ("0", "1"):
        for name in ("t", "s", "c", "p"):
            assert f"__qa_cov_probe_{name}{pid}" in out
    # 三车道计数路径都在；用显式赋值避免 `+=` 触发源文本测试
    for idx in ("0", "1"):
        assert f"__qa_cov_probe_a_0badf00d[3][{idx}] = " in out
    assert "[3][0] += 1" not in out and "[3][5] += 1" not in out
    # 方向③：无主分支记 probe 热点（字典计数）与阶段桶
    assert "__qa_cov_probe_a_0badf00d[2][0] = " in out
    assert ".get(0, 0) + 1" in out
    assert "[__qa_cov_probe_p0 + 2]" in out
    # 行覆盖 flag 仍保留（归属是叠加而非替代）
    assert "__qa_cov_probe_m_0badf00d[0] = 1" in out


def test_probe_calls_fn_mode_only_entry_probes_carry_attribution():
    """方向②：attr_probe_ids 指定函数入口 probe——只有这些位点带归属块，
    其余 probe 只保留行覆盖 flag；fn 块走 gqt_cov_slot 单整数槽位。"""
    line_to_id = {4: 0, 5: 1}
    out = "".join(_probe_calls(TARGET_SRC, line_to_id, True, SINK,
                               attribution=True,
                               attr_probe_ids=frozenset({0})))
    assert out.count("Engine.get_meta(\"gqt_cov_slot\", 0)") == 1
    # 函数入口 probe：槽位置位 + 事件计数 + 函数级归属（fctx）
    assert "__qa_cov_probe_a_0badf00d[0][__qa_cov_probe_t0 - 1] = 1" in out
    assert "[1][__qa_cov_probe_t0 - 1] = " in out
    assert ".get_or_add(0, {})" in out
    # 无主分支：热点 + 阶段
    assert "__qa_cov_probe_a_0badf00d[3][0] = " in out
    assert "__qa_cov_probe_a_0badf00d[4][__qa_cov_probe_p0]" in out
    # 非 probe 集合内的位点只有 flag 写（探针块不出现）
    assert "__qa_cov_probe_t1" not in out
    assert "__qa_cov_probe_m_0badf00d[1] = 1" in out


def test_flag_probe_block_attribution_registers_attr_sink():
    default = _flag_probe_block(SINK, 2, runtime_sink=True)
    assert "gqt_cov_attr" not in default
    assert "qa-coverage-attr-" not in default

    attr = _flag_probe_block(SINK, 2, runtime_sink=True, attribution=True)
    assert "gqt_cov_attr" in attr
    assert "qa-coverage-attr-GQTUUIDSENTINEL-" in attr
    assert "[[], [], {}, [0, 0, 0, 0, 0, 0]]" in attr

    fn = _flag_probe_block(SINK, 2, runtime_sink=True, attribution=True,
                           fn_mode=True)
    assert "[[], [], {}, {}, [0, 0, 0, 0]]" in fn
    assert "gqt_cov_slot_max" in fn  # 槽位预置尺寸（钩子扩容配合）


def test_instrument_blocks_attribution_parses():
    gdtoolkit_parser = pytest.importorskip("gdtoolkit.parser")
    inst, starts, bmap = instrument_blocks(
        TARGET_SRC, SINK, runtime_sink=True, attribution=True)
    assert starts
    gdtoolkit_parser.parser.parse(inst)  # 插桩产物必须可解析


def test_injected_scripts_are_valid_gdscript():
    """注入的钩子/finalizer/上下文脚本必须能被 GDScript 语法解析——
    GDScript 4 无 try/finally 之类差异在这里 fail-loud（实测踩过）。"""
    gdtoolkit_parser = pytest.importorskip("gdtoolkit.parser")
    for text in (_PRE_HOOK_GD, _FLUSHER_GD, _ATTR_PRE_HOOK_GD,
                 _ATTR_FLUSHER_GD, _ATTR_CTX_GD):
        gdtoolkit_parser.parser.parse(text)


def test_hooks_carry_per_test_lifecycle_and_drain():
    for sig in ("start_script", "start_test", "end_test", "end_script",
                "end_run"):
        assert f"gut.{sig}.connect" in _ATTR_PRE_HOOK_GD
    assert "gqt_cov_slot" in _ATTR_PRE_HOOK_GD
    assert "gqt_cov_slot_max" in _ATTR_PRE_HOOK_GD
    assert "gqt_cov_ctx_registry" in _ATTR_PRE_HOOK_GD
    assert "__GQT_RUN_UUID__" in _ATTR_PRE_HOOK_GD
    assert "qa-cov-attr-tests-" in _ATTR_PRE_HOOK_GD
    # 方向③：阶段桶由钩子维护
    assert "gqt_cov_phase" in _ATTR_PRE_HOOK_GD
    # 默认钩子不含归属接线（默认路径零变化）
    assert "start_test" not in _PRE_HOOK_GD
    assert "gqt_cov_attr" in _ATTR_FLUSHER_GD
    assert "gqt_cov_attr" not in _FLUSHER_GD


# ---------------------------------------------------------------- R2 创建点包装


R2_SRC = """extends Node


func _ready() -> void:
\tcall_deferred("_later", 1)
\tobj.call_deferred("_other")
\tvar t = create_timer(2.0)
\tget_tree().create_timer(0.5).timeout.connect(_cb)
\tvar s = "call_deferred(not a call)"
\tlabel.text = "x"
"""


def test_rewrite_call_sites_wraps_creation_points():
    out, count = rewrite_call_sites(R2_SRC, "0badf00d")
    assert count == 4
    ctx = "__qgta_0badf00d"
    assert f'{ctx}.call_deferred_tagged(self, ["_later", 1])' in out
    assert f'{ctx}.call_deferred_tagged(obj, ["_other"])' in out
    assert f"{ctx}.create_timer_tagged(self, 2.0)" in out
    # 调用链后缀保留，只替换本次调用
    assert (f"{ctx}.create_timer_tagged(get_tree(), 0.5).timeout"
            ".connect(_cb)") in out
    # 字符串内的同名文本不参与改写
    assert '"call_deferred(not a call)"' in out
    # 行号不变（探针 manifest 依赖行对齐）
    assert out.count("\n") == R2_SRC.count("\n")


def test_rewrite_call_sites_noop_without_creation_points():
    src = "extends Node\n\nfunc f() -> void:\n\tvar x = 1\n"
    out, count = rewrite_call_sites(src, "0badf00d")
    assert count == 0 and out == src


def test_rewrite_call_sites_output_parses():
    gdtoolkit_parser = pytest.importorskip("gdtoolkit.parser")
    out, _ = rewrite_call_sites(R2_SRC, "0badf00d")
    gdtoolkit_parser.parser.parse(out)


def test_causal_instrumentation_declares_ctx_preload():
    gdtoolkit_parser = pytest.importorskip("gdtoolkit.parser")
    keys = {"causal": False}
    plain, _, _ = instrument_blocks(
        R2_SRC, SINK, runtime_sink=True, attribution=True, causal=keys["causal"])
    assert "__qgta_" not in plain
    causal, _, _ = instrument_blocks(
        R2_SRC, SINK, runtime_sink=True, attribution=True, causal=True)
    assert 'const __qgta_0badf00d = preload("res://addons/gqt_cov_ctx.gd")' in causal
    gdtoolkit_parser.parser.parse(causal)


# ---------------------------------------------------------------- 映射聚合


def _rec(seen, cnt, fn, unattr_counts, phases):
    return {"seen": set(seen), "cnt": dict(cnt), "fn": {k: set(v)
                                                        for k, v in fn.items()},
            "unattr_counts": dict(unattr_counts),
            "phases": list(phases)}


def test_build_attribution_map_line_facts_primary_and_derived_views():
    # SEE-1587 line-primary：行事实取自 fn (probe, slot) 对按块展开；
    # file/function 视图由行事实 + fid 行映射派生。
    # probe_lines[i] 是 probe i 的块首行：probe 2 → 行 6，probe 4 → 行 8。
    # 组合注册表：槽位 0/1 = 测试，槽位 2 = 脚本（同一索引空间）
    attr_by_rel = {
        "src_game/cell.gd": {101: _rec(
            {0, 1, 2}, {0: 20, 1: 5, 2: 6},
            {2: {0}, 4: {1, 2}}, {2: 3, 3: 1}, [3, 1, 0, 0])},
        "src_game/node.gd": {101: _rec({1}, {1: 5}, {}, {}, [0, 0, 0, 0])},
    }
    registries = (
        {101: {0: "res://tests/unit/test_a.gd::test_one",
               1: "res://tests/unit/test_b.gd::test_two"}},
        {101: {2: "res://tests/integration/test_c.gd"}},
    )
    m = build_attribution_map(
        "gut_full", attr_by_rel, registries,
        probe_lines_by_rel={"src_game/cell.gd": [4, 5, 6, 7, 8]},
        block_map_by_rel={"src_game/cell.gd": {4: [4], 5: [5, 6], 7: [7],
                                               8: [8]}},
        fid_by_line_by_rel={"src_game/cell.gd": {4: "src_game/cell.gd::work",
                                                 5: "src_game/cell.gd::work",
                                                 6: "src_game/cell.gd::x",
                                                 7: "src_game/cell.gd::y",
                                                 8: "src_game/cell.gd::z"}})
    assert m["arm"] == "gut_full"
    # 行事实（主真值）：probe 2 → 行 6（无块映射回退块首行）；probe 4 → 块 [8]
    assert m["test_to_lines"] == {
        "res://tests/unit/test_a.gd::test_one": {"src_game/cell.gd": [6]},
        "res://tests/unit/test_b.gd::test_two": {"src_game/cell.gd": [8]},
    }
    assert m["script_to_lines"] == {
        "res://tests/integration/test_c.gd": {"src_game/cell.gd": [8]}}
    # 行→测试反查
    assert m["line_to_tests"]["src_game/cell.gd"] == {
        "6": ["res://tests/unit/test_a.gd::test_one"],
        "8": ["res://tests/unit/test_b.gd::test_two"],
    }
    assert m["line_pairs"] == 2 and m["script_line_pairs"] == 1
    # 派生 file 视图 = 行事实文件的投影（node.gd 无行事实 → 不出现）
    assert m["tests"] == 2 and m["scripts"] == 1
    assert m["files"] == 1
    assert m["pairs"] == 2 and m["script_pairs"] == 1
    assert m["test_to_files"] == {
        "res://tests/unit/test_a.gd::test_one": ["src_game/cell.gd"],
        "res://tests/unit/test_b.gd::test_two": ["src_game/cell.gd"],
    }
    assert m["script_to_files"] == {
        "res://tests/integration/test_c.gd": ["src_game/cell.gd"]}
    assert m["file_to_tests"]["src_game/cell.gd"] == [
        "res://tests/unit/test_a.gd::test_one",
        "res://tests/unit/test_b.gd::test_two"]
    # 派生 function 视图 = 行事实经 fid 行映射投影
    assert m["function_pairs"] == 2
    assert m["test_to_functions"]["res://tests/unit/test_a.gd::test_one"] == [
        "src_game/cell.gd::x"]
    assert m["test_to_functions"]["res://tests/unit/test_b.gd::test_two"] == [
        "src_game/cell.gd::z"]
    assert m["script_to_functions"]["res://tests/integration/test_c.gd"] == [
        "src_game/cell.gd::z"]
    # 三车道事件统计（取 cnt 按槽位 kind 归类，与行事实独立）：
    # 测试级 30（cell 20+5、node 5）/ 脚本级 6 / 无主 4
    assert m["attributed_hit_events"] == 30
    assert m["script_hit_events"] == 6
    assert m["unattributed_hit_events"] == 4
    assert m["lanes"]["test"]["rate"] == round(30 / 40, 6)
    assert m["lanes"]["script"]["rate"] == round(6 / 40, 6)
    assert m["lanes"]["unattributed"]["rate"] == round(4 / 40, 6)
    assert sum(v["rate"] for v in m["lanes"].values()) == pytest.approx(1.0)
    phases = m["unattributed_phases"]
    assert phases["bootstrap"]["hit_events"] == 3
    assert phases["script_gap"]["hit_events"] == 1
    assert phases["shutdown"]["hit_events"] == 0
    assert phases["other"]["hit_events"] == 0
    assert phases["bootstrap"]["share_of_unattributed"] == round(3 / 4, 6)
    # 无主热点：probe 2 计 3 次、probe 3 计 1 次，按计数降序并解析行/函数
    hs = m["unattributed_hotspots"]
    assert [h["probe_id"] for h in hs] == [2, 3]
    assert [h["hit_events"] for h in hs] == [3, 1]
    assert hs[0]["file"] == "src_game/cell.gd"
    assert hs[0]["line"] == 6 and hs[0]["function_id"] == "src_game/cell.gd::x"
    assert m["files_with_unattributed"] == 1
    assert m["unmapped_count"] == 0 and m["unmapped_script_count"] == 0


def test_build_attribution_map_block_expansion_via_block_map():
    # 行事实按块展开：probe 命中块首行 → 块内全部语句起始行
    attr_by_rel = {
        "src_game/cell.gd": {5: _rec({0}, {0: 3}, {0: {0}}, {}, [0, 0, 0, 0])},
    }
    registries = ({5: {0: "res://tests/unit/test_a.gd::test_one"}}, {})
    m = build_attribution_map(
        "gut_full", attr_by_rel, registries,
        probe_lines_by_rel={"src_game/cell.gd": [4]},
        block_map_by_rel={"src_game/cell.gd": {4: [4, 5, 6]}},
        fid_by_line_by_rel={"src_game/cell.gd": {4: "f", 5: "f", 6: "g"}})
    assert m["test_to_lines"]["res://tests/unit/test_a.gd::test_one"][
        "src_game/cell.gd"] == [4, 5, 6]
    # 派生函数视图覆盖行事实触及的全部函数
    assert sorted(m["test_to_functions"][
        "res://tests/unit/test_a.gd::test_one"]) == ["f", "g"]


def test_build_attribution_map_unmapped_is_disclosed_not_guessed():
    # 组合注册表缺失槽位 3 —— 单条披露，不按车道猜测归属
    attr_by_rel = {"src_game/cell.gd": {7: _rec({3}, {3: 2}, {}, {},
                                                [0, 0, 0, 0])}}
    m = build_attribution_map("gut_full", attr_by_rel, ({7: {}}, {7: {}}))
    assert m["tests"] == 0 and m["scripts"] == 0
    assert m["unmapped_count"] == 1
    assert m["unmapped_test_indices"] == [
        {"file": "src_game/cell.gd", "pid": 7, "slot": 3}]
    assert m["unmapped_script_count"] == 0


# ---------------------------------------------------------------- 端到端


TARGET2 = """extends Node


func ready_hook() -> void:
\tset_process(false)
"""


def _project(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    (root / "addons" / "gut").mkdir(parents=True)
    (root / "addons" / "gut" / "gut_cmdln.gd").write_text("# gut\n")
    (root / "project.godot").write_text(
        'config_version=5\n[application]\nconfig/name="attr-fixture"\n')
    (root / ".gutconfig.json").write_text(json.dumps(
        {"dirs": ["res://tests/"], "include_subdirs": True,
         "prefix": "test_"}))
    (root / "tests" / "unit").mkdir(parents=True)
    (root / "tests" / "unit" / "test_game.gd").write_text(
        "extends GutTest\nfunc test_ok() -> void:\n\tassert_true(true)\n")
    feats = root / "addons" / "gqt_gherkin" / "features"
    feats.mkdir(parents=True)
    (feats / "demo.feature").write_text(
        "Feature: F\n  Scenario Outline: s\n    Then hp is <left>\n"
        "    # types: <hp>:int, <left>:numeric\n    Examples:\n"
        "      | hp | left |\n      | 10 | 7    |\n")
    game = root / "src_game"
    game.mkdir()
    (game / "cell.gd").write_text(TARGET_SRC)
    (game / "node.gd").write_text(TARGET2)
    return root


class FakeGodot:
    """命中 sink 与归属 sink 双写：hits 写全量 probe id；attr 写测试 0 命中
    + 已归属 10 / 无主 2；registry 写 `R 0<TAB>...::test_ok`。"""

    def __init__(self, project_root: Path):
        self.real_run = sp.run
        self.root = project_root
        self.returncode = 0
        self.stderr_text = ""
        self.pre_hook_texts: list[str] = []
        self.ctx_at_gut: list[bool] = []

    def __call__(self, *a, **k):
        argv = a[0]
        cmd = " ".join(argv)
        if "gut_cmdln.gd" not in cmd:
            return self.real_run(*a, **k)
        # SEE-1810 保真度（DEF-4）：槽化后插桩文本与钩子只在执行根
        # （`--path` 槽）内——取证按执行根，缺省回落构造根
        from tests.support.execroot import exec_root_of

        exec_root = exec_root_of(cmd, self.root)
        hook = exec_root / "addons" / "gqt_cov_pre_hook.gd"
        self.pre_hook_texts.append(
            hook.read_text(encoding="utf-8") if hook.is_file() else "")
        self.ctx_at_gut.append(
            (exec_root / "addons" / "gqt_cov_ctx.gd").is_file())
        env = k.get("env") or {}
        xdg = env.get("XDG_DATA_HOME")
        if xdg:
            pg = (exec_root / "project.godot").read_text(encoding="utf-8")
            proj = re.search(r'config/name\s*=\s*"([^"]+)"', pg).group(1)
            dest = Path(xdg) / "godot" / "app_userdata" / proj
            dest.mkdir(parents=True, exist_ok=True)
        else:
            dest = exec_root
        for gd in exec_root.glob("src_game/*.gd"):
            src = gd.read_text(encoding="utf-8")
            probe_ids = set(re.findall(
                r"__qa_cov_probe_m_[0-9a-f]{8}\[(\d+)\] = 1", src))
            for m in re.finditer(
                    r'qa-coverage-hits-([0-9a-f-]{8,36})-" \+ '
                    r'str\(OS\.get_process_id\(\)\) \+ "-([0-9a-f]{8})\.txt',
                    src):
                uuid, key8 = m.group(1), m.group(2)
                (dest / f"qa-coverage-hits-{uuid}-99999-{key8}.txt").write_text(
                    "".join(f"{i}\n" for i in sorted(probe_ids)),
                    encoding="utf-8")
            for m in re.finditer(
                    r'qa-coverage-attr-([0-9a-f-]{8,36})-" \+ '
                    r'str\(OS\.get_process_id\(\)\) \+ "-([0-9a-f]{8})\.txt',
                    src):
                uuid, key8 = m.group(1), m.group(2)
                (dest / f"qa-coverage-attr-{uuid}-99999-{key8}.txt").write_text(
                    "test 0\ntest 1\ncnt 0 10\nfn 0 0\nfn 1 1\n"
                    "unattr 0 2\nph 2 0 0 0\n",
                    encoding="utf-8")
        hook_text = self.pre_hook_texts[-1]
        m = re.search(r"qa-cov-attr-tests-([0-9a-f-]{8,36})-", hook_text)
        if m:
            (dest / f"qa-cov-attr-tests-{m.group(1)}-99999.txt").write_text(
                "slot 0\ttest\tres://tests/unit/test_game.gd::test_ok\n"
                "slot 1\tscript\tres://tests/integration/test_flow.gd\n",
                encoding="utf-8")

        class R:
            def __init__(self, rc, out):
                self.returncode = rc
                self.stdout = out
                self.stderr = ""

        # 决策 19（SEE-1656 F-22 夹具修复）：真实 GUT 运行流带 `res://`
        # 脚本头——空 stdout 的假引擎产物是 no_execution_evidence 的
        # invalid gut 臂，修 F-22（invalid 臂边不出场）后必须以有效臂
        # 形态驱动本文件的全部 run_measurement 面。
        out = ("Godot Engine v4.6.2.stable.official.\n"
               "res://tests/unit/test_game.gd\n"
               "* test_ok\n"
               "[Finished] in 0.001 secs\n"
               "Run Summary\n")
        return R(self.returncode, out)


def _recipe_and_targets(project: Path, tmp_path: Path):
    from tests.unit.gherkin_fixtures import ensure_addon_metadata
    ensure_addon_metadata(project)
    from godot_qa_toolkit.measurement.recipe import build_recipe

    recipe, error = build_recipe(project)
    assert error is None, error
    path = tmp_path / "recipe.json"
    path.write_text(json.dumps(recipe), encoding="utf-8")
    return recipe, sorted(str(p) for p in (project / "src_game").glob("*.gd"))


def test_default_run_has_no_attribution_outputs(tmp_path: Path):
    project = _project(tmp_path)
    recipe, targets = _recipe_and_targets(project, tmp_path)
    sp.run = FakeGodot(project)
    report = run_measurement(project, targets, recipe)
    assert "test_attribution" not in report
    assert all("attribution" not in arm for arm in report["arms"])
    assert not any("start_test" in t for t in sp.run.pre_hook_texts)


def test_attribution_run_emits_mapping_artifact(tmp_path: Path):
    project = _project(tmp_path)
    recipe, targets = _recipe_and_targets(project, tmp_path)
    fake = FakeGodot(project)
    sp.run = fake
    out = tmp_path / "canonical.json"
    artifact_path = tmp_path / "canonical.attribution.json"
    report = run_measurement(project, targets, recipe,
                           test_attribution=True,
                           attribution_out=str(artifact_path))
    summary = report["test_attribution"]
    assert summary["schema_version"] == ATTRIBUTION_SCHEMA
    assert summary["enabled"] is True
    assert summary["artifact"] == str(artifact_path)
    gut = summary["arms"]["gut_full"]
    assert gut["tests"] == 1 and gut["scripts"] == 1
    # 2 个目标文件各写一份证据 —— 车道事件按 cnt 汇总，无主按 ph 汇总
    assert gut["attributed_hit_events"] == 20
    assert gut["script_hit_events"] == 0
    assert gut["unattributed_hit_events"] == 4
    assert gut["lanes"]["test"]["rate"] == round(20 / 24, 6)
    assert gut["lanes"]["unattributed"]["rate"] == round(4 / 24, 6)
    assert gut["unattributed_phases"]["bootstrap"]["hit_events"] == 4
    # acceptance 臂不做归属的旧口径已退役（SEE-1581 方向②③注释保留于史）
    assert "gherkin" not in gut
    # SEE-1631：双臂恢复——gherkin 臂归属收集与臂有效性解耦（invalid 臂
    # 仍可有载荷）；无 Godot 形态例外：validator 预检缺二进制 → 臂具名
    # invalid、归属不产出（gut_full 载荷不受影响）
    gherkin_arm = next((a for a in report["arms"]
                        if isinstance(a, dict)
                        and a.get("arm") == "gherkin"), None)
    assert gherkin_arm is not None and gherkin_arm.get("state") in (
        "valid", "invalid")
    if "gherkin" in summary["arms"]:
        # 双臂恢复：gherkin 归属载荷进 summary（report["arms"] 条目按契约
        # 不携带 attribution 键——载荷只在产物与 summary）
        pass
    else:
        assert gherkin_arm.get("state") == "invalid"
        assert gherkin_arm.get("invalid_reason"), gherkin_arm
        assert set(summary["arms"].keys()) == {"gut_full"}
    # 默认关闭的键不得出现
    assert all("attribution" not in arm for arm in report["arms"])

    artifact = json.loads(artifact_path.read_text(encoding="utf-8"))
    assert artifact["schema_version"] == ATTRIBUTION_SCHEMA
    assert artifact["report_recipe_hash"] == report["recipe_hash"]
    mapping = artifact["arms"]["gut_full"]["test_to_files"]
    assert mapping["res://tests/unit/test_game.gd::test_ok"] == [
        "src_game/cell.gd", "src_game/node.gd"]
    # 行级主真值：per-test covered line sets 与 line→tests 反查都在产物里，
    # 且覆盖行落在各自探针面内（块展开后）
    line_facts = artifact["arms"]["gut_full"]["test_to_lines"][
        "res://tests/unit/test_game.gd::test_ok"]
    assert line_facts["src_game/cell.gd"]
    assert line_facts["src_game/node.gd"]
    cell_lines = set(line_facts["src_game/cell.gd"])
    assert cell_lines <= set(artifact["instrumentable_lines"][
        "src_game/cell.gd"])
    reverse = artifact["arms"]["gut_full"]["line_to_tests"]
    for rel in ("src_game/cell.gd", "src_game/node.gd"):
        hit_lines = set(line_facts[rel])
        rev_lines = {int(k) for k, v in reverse[rel].items() if v}
        assert hit_lines <= rev_lines
    # 派生函数视图仍可从行事实解析出 fid
    fn_mapping = artifact["arms"]["gut_full"]["test_to_functions"]
    assert fn_mapping["res://tests/unit/test_game.gd::test_ok"]
    # 探针面（可插桩行全集）随产物落盘
    assert artifact["instrumentable_lines"]["src_game/cell.gd"]
    # 归属钩子确实注入（含 run_uuid 替换，无占位符残留）
    assert any("start_test.connect" in t for t in fake.pre_hook_texts)
    assert all("__GQT_RUN_UUID__" not in t for t in fake.pre_hook_texts)


def test_attribution_leaves_no_residue(tmp_path: Path):
    project = _project(tmp_path)
    recipe, targets = _recipe_and_targets(project, tmp_path)
    before = {p: p.read_bytes() for p in (project / "src_game").glob("*.gd")}
    sp.run = FakeGodot(project)
    run_measurement(project, targets, recipe, test_attribution=True)
    for p, data in before.items():
        assert p.read_bytes() == data
    assert not list(project.glob("qa-coverage-*.txt"))
    assert not list(project.glob("qa-cov-attr-tests-*.txt"))


CAUSAL_TARGET = TARGET_SRC + """


func later() -> void:
\tcall_deferred("_noop")


func timer_later() -> void:
\tcreate_timer(0.1)
"""


def test_causal_run_rewrites_sites_and_discloses_boundary(tmp_path: Path):
    project = _project(tmp_path)
    (project / "src_game" / "cell.gd").write_text(CAUSAL_TARGET)
    recipe, targets = _recipe_and_targets(project, tmp_path)
    fake = FakeGodot(project)
    sp.run = fake
    artifact_path = tmp_path / "canonical.attribution.json"
    report = run_measurement(project, targets, recipe,
                           test_attribution=True,
                           attribution_causal=True,
                           attribution_out=str(artifact_path))
    ta = report["test_attribution"]
    assert ta["causal"]["enabled"] is True
    assert ta["causal"]["sites_rewritten"] == 2
    assert ta["causal"]["files_rewritten"] == 1
    assert ta["causal"]["by_file"][0]["file"] == "src_game/cell.gd"
    # 边界披露随产物与报告同源
    assert any("causal (R2)" in n for n in ta["notes"])
    # 上下文脚本在 GUT 期间在场、跑完清理
    assert any(fake.ctx_at_gut)
    assert not (project / "addons" / "gqt_cov_ctx.gd").exists()
    # 目标文件已复原（包装只在测量窗口生效）
    assert (project / "src_game" / "cell.gd").read_text() == CAUSAL_TARGET
    artifact = json.loads(artifact_path.read_text(encoding="utf-8"))
    assert artifact["causal"]["sites_rewritten"] == 2
    # 默认关闭路径不出现 causal 键
    report_plain = run_measurement(project, targets, recipe,
                                 test_attribution=True)
    assert report_plain["test_attribution"]["causal"]["enabled"] is False
    assert report_plain["test_attribution"]["causal"]["sites_rewritten"] == 0
