"""test_c3_integration_see1631 后半主题簇（逐字搬移，SEE-1831②）——与主文件共享夹具与契约口径

SEE-1631 C3 步③：mutation 接入行为判据（§SPEC-032 判据④⑤）。
"""



from __future__ import annotations
from godot_qa_toolkit.attrmap import map_build as amb, map_source as ams

import json

import pytest


import os
from pathlib import Path

def _r2_project(tmp_path) -> "object":
    proj = tmp_path / "proj"
    proj.mkdir(parents=True, exist_ok=True)
    (proj / "project.godot").write_text("config_version=5\n")
    (proj / "calc.gd").write_text("extends Node\nfunc f(a):\n\treturn a\n")
    (proj / "tests" / "unit").mkdir(parents=True)
    (proj / "tests" / "unit" / "test_a.gd").write_text(
        'extends GutTest\nconst C = preload("res://calc.gd")\n'
        "func test_a():\n\tassert_eq(C.new().f(1), 1)\n")
    (proj / ".gutconfig.json").write_text(json.dumps(
        {"dirs": ["res://tests/unit"], "include_subdirs": True,
         "prefix": "test_"}))
    return proj

def _r2_stale_invalid_arm_map(tmp_path):
    """构造 otherwise-fresh 但保留 invalid gherkin 臂边的 map（§SPEC-015
    视图断言触发面）。"""
    import hashlib as _hl

    proj = _r2_project(tmp_path)
    from tests.unit.attribution_fixtures import install_recipe
    from tests.unit.gherkin_fixtures import ensure_addon_metadata
    install_recipe(proj)
    ensure_addon_metadata(proj)
    from godot_qa_toolkit.attrmap.map_source import _fresh_recipe_hash
    map_file = proj / ".qa-cache" / "attribution-map.json"
    map_file.parent.mkdir(parents=True, exist_ok=True)
    doc = {"schema_version": "test-attribution/7",
           "recipe_hash_pristine": _fresh_recipe_hash(str(proj)),
           "project_root": str(proj),
           "file_sha256": {"calc.gd": _hl.sha256(
               (proj / "calc.gd").read_bytes()).hexdigest()},
           "target_files": ["calc.gd"],
           "tests_face": {"tests/unit/test_a.gd": _hl.sha256(
               (proj / "tests" / "unit" / "test_a.gd")
               .read_bytes()).hexdigest()},
           "arms": {"gut_full": {"test_to_lines": {}},
                    "gherkin": {"test_to_lines": {"x": {}}}},
           "arms_state": {"gut_full": {"state": "valid", "bundles": 1,
                                       "pairs": 1, "probes_fired": 1,
                                       "vacuous": False},
                          "gherkin": {"state": "invalid"}},
           "instrumentable_lines": {"calc.gd": [1]},
           "test_verdicts": {}}
    map_file.write_text(json.dumps(doc), encoding="utf-8")
    return proj, map_file

def test_r2_explicit_map_failure_keeps_user_file(tmp_path, monkeypatch):
    """C3-R3 项2：显式 map 续新失败 → 用户那份文件字节不变。"""
    import hashlib as _hl

    from godot_qa_toolkit.attrmap import map_contract as mc

    proj = _r2_project(tmp_path)
    user_map = tmp_path / "my-map.json"
    user_map.write_text('{"schema_version": "test-attribution/7"}',
                        encoding="utf-8")
    before = _hl.sha256(user_map.read_bytes()).hexdigest()
    monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
    monkeypatch.setenv("GQT_ATTRIBUTION_MAP", str(user_map))
    monkeypatch.setattr(amb, "_ensure_generate",
                        lambda *a, **k: (_ for _ in ()).throw(
                            ams.MutationSelectionError(
                                "attribution_generate_failed: boom")))
    with pytest.raises(Exception):
        mc.prepare_map_for_baseline(str(proj), ["calc.gd"], timeout_s=60)
    assert user_map.is_file(), "用户显式 map 不得被销毁"
    assert _hl.sha256(user_map.read_bytes()).hexdigest() == before

@pytest.mark.parametrize("extra", [
    [],
    ["--select", "fn"],
    ["--select", "full"],
    ["--tests", "res://tests/unit/"],
], ids=["line", "fn", "full", "tests"])
def test_r2_mapview_violation_named_json_all_entries(
        tmp_path, monkeypatch, capsys, extra):
    """C3-R3 项1：四种 mutation 入口下 MapView 断言触发 → 具名 JSON
    （零 traceback）——不打桩 _prepare_mapping_face 真实路径。"""
    proj, _map_file = _r2_stale_invalid_arm_map(tmp_path)
    monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
    from godot_qa_toolkit import cli as cli_mod
    from godot_qa_toolkit import projectroot as pr_mod
    monkeypatch.setattr(pr_mod, "ensure_import_cache",
                        lambda project_root, **_kw: None)
    args = cli_mod.build_parser().parse_args([
        "mutation", str(proj / "calc.gd"),
        "--project-root", str(proj),
        "--budget", "2", "--auto-prepare"] + extra)
    rc = cli_mod.cmd_mutation(args)
    captured = capsys.readouterr()
    assert "Traceback" not in captured.err, captured.err[-600:]
    if captured.out.strip():
        payload = json.loads(captured.out)
        assert payload.get("tool") == "mutation"
        if payload.get("ok") is False:
            assert payload.get("summary", {}).get("error") or payload.get(
                "failures"), "失败必须具名"
    assert rc in (0, 1, 2)

def test_r4_new_test_file_makes_map_stale(tmp_path, monkeypatch):
    """C3-R4 项1：新增测试文件（当前 GUT 面多出）→ map 判过期（新增
    必须续新跑进去，否则 full 面把新测失败当新失败 → 假 kill）。"""
    from godot_qa_toolkit.attrmap import map_fresh as mf

    proj = _r2_project(tmp_path)
    map_file = proj / ".qa-cache" / "attribution-map.json"
    map_file.parent.mkdir(parents=True, exist_ok=True)
    doc = {"schema_version": "test-attribution/7",
           "recipe_hash_pristine": None, "project_root": str(proj),
           "file_sha256": {}, "target_files": [], "tests_face": {},
           "instrumentable_lines": {},
           "arms": {"gut_full": {"test_to_lines": {}}},
           "arms_state": {"gut_full": {"state": "valid", "bundles": 1,
                                       "pairs": 1, "probes_fired": 1,
                                       "vacuous": False}},
           "test_verdicts": {}}
    map_file.write_text(json.dumps(doc), encoding="utf-8")
    # 新增一个测试文件 → 面集合变大
    (proj / "tests" / "unit" / "test_new_red.gd").write_text(
        "extends GutTest\nfunc test_new():\n\tfail_test(\"new red\")\n")
    with pytest.raises(mf.BaselineSourceError) as ei:
        mf.assert_map_fresh(str(proj), doc, [])
    assert "tests_face drift" in str(ei.value)
    assert "added:tests/unit/test_new_red.gd" in str(ei.value)

def test_r4_production_content_drift_makes_map_stale(tmp_path, monkeypatch):
    """C3-R4 项2：生产内容（场景/资源/数据文本）内容变更/新增 → map 判
    过期（与生产 .gd 同一套逻辑；§SPEC-029 表第 5/6 行）。"""
    import hashlib as _hl

    from godot_qa_toolkit.attrmap import map_fresh as mf

    proj = _r2_project(tmp_path)
    (proj / "resources").mkdir(exist_ok=True)
    (proj / "resources" / "data.csv").write_text("a,b\n")
    (proj / ".gqt-scope.json").write_text(json.dumps({
        "production": {"include": [{"kind": "dir", "value": "resources"},
                                   {"kind": "file", "value": "calc.gd"}]}}))
    from godot_qa_toolkit.coverlink import current_tests_face
    doc = {"schema_version": "test-attribution/7",
           "recipe_hash_pristine": None, "project_root": str(proj),
           "file_sha256": {}, "target_files": [],
           "tests_face": current_tests_face(str(proj)),
           "instrumentable_lines": {},
           "arms": {"gut_full": {"test_to_lines": {}}},
           "arms_state": {"gut_full": {"state": "valid", "bundles": 1,
                                       "pairs": 1, "probes_fired": 1,
                                       "vacuous": False}},
           "production_content_sha256": {
               "resources/data.csv": _hl.sha256(b"a,b\n").hexdigest()},
           "test_verdicts": {}}
    # 内容变更 → 过期
    (proj / "resources" / "data.csv").write_text("a,c\n")
    with pytest.raises(mf.BaselineSourceError) as ei:
        mf.assert_map_fresh(str(proj), doc, [])
    assert "production content drift" in str(ei.value)
    # 新增生产内容 → 过期
    doc["production_content_sha256"]["resources/data.csv"] = _hl.sha256(
        (proj / "resources" / "data.csv").read_bytes()).hexdigest()
    (proj / "resources" / "more.csv").write_text("x\n")
    with pytest.raises(mf.BaselineSourceError) as ei:
        mf.assert_map_fresh(str(proj), doc, [])
    assert "production content drift" in str(ei.value)

def test_r4_new_test_identity_enters_verdict_table():
    """C3-R4 项1：新增测试脚本被续新跑过后，其身份必须进 verdict 表
    （红 → 进基线红集 → mutation 判定物理跳过，不再当新失败假 kill）。"""
    from godot_qa_toolkit.measurement.increment import (
        _merged_test_verdicts,
    )

    baseline = {"test_verdicts": {
        "test_old.gd::test_ok": {"verdict": "green"}}}
    executions = [{"script": "tests/unit/test_new_red.gd", "rc": 1,
                   "out": "* test_new_red\n[Failed] test_new_red\n"}]
    baseline["tests_face"] = {
        "tests/unit/test_new_red.gd": "sha",
        "tests/unit/test_old.gd": "sha"}
    merged = _merged_test_verdicts(
        baseline, executions, rerun_scripts={"test_new_red.gd"},
        dropped_scripts=set(), removed_rels=set(), fresh_gherkin=None,
        gherkin_rerun=set(), gherkin_dropped=set(),
        tests_face=baseline["tests_face"])
    assert merged is not None
    assert merged["test_new_red.gd::test_new_red"]["verdict"] == "red"
    # 基线身份逐位继承
    assert merged["test_old.gd::test_ok"] == {"verdict": "green"}

def test_r7_new_passing_universe_identity_green():
    """C3-R7 退回1：重跑脚本里新出现、执行通过的宇宙身份必须以 green 进
    判定表（§SPEC-025：判定表覆盖行事实宇宙）——C3-R6 修法曾把 51de7e3
    的补绿去掉，触达产品代码的新通过测试从增量产物里消失。"""
    from godot_qa_toolkit.measurement.increment import (
        _merged_test_verdicts,
    )

    baseline = {"test_verdicts": {
        "test_old.gd::test_ok": {"verdict": "green"}}}
    # C3-R26（D2）：真跑通过的账带脚本头与通过标记（零执行证据 =
    # 保守红第五形态）
    executions = [{"script": "tests/unit/test_new_green.gd", "rc": 0,
                   "out": "res://tests/unit/test_new_green.gd\n"
                          "* test_cov_a\n* test_cov_b\nRun Summary\n"}]
    baseline["tests_face"] = {
        "tests/unit/test_new_green.gd": "sha",
        "tests/unit/test_old.gd": "sha"}
    merged = _merged_test_verdicts(
        baseline, executions, rerun_scripts={"test_new_green.gd"},
        dropped_scripts=set(), removed_rels=set(), fresh_gherkin=None,
        gherkin_rerun=set(), gherkin_dropped=set(),
        tests_face=baseline["tests_face"],
        arm_identities=["test_new_green.gd::test_cov_a",
                        "test_new_green.gd::test_cov_b"])
    assert merged is not None
    assert merged["test_new_green.gd::test_cov_a"] == {"verdict": "green"}
    assert merged["test_new_green.gd::test_cov_b"] == {"verdict": "green"}
    # 基线身份逐位继承
    assert merged["test_old.gd::test_ok"] == {"verdict": "green"}

def test_r8_mixed_new_identities_per_test_verdict():
    """C3-R8 退回2：新脚本里通过与失败并存 → 逐测试判定（失败名可解析
    时 name in failing），通过记 green；§SPEC-047（SEE-1656）：全部不可
    解析（rc!=0 无失败名）=「没跑成」→ 分区判 not_run、续新作废、判定
    不补表（取代原「整脚本保守红」）。"""
    from godot_qa_toolkit.measurement.increment import (
        _merged_test_verdicts,
        _partition_rerun_executions,
    )

    baseline = {"test_verdicts": {
                    "test_old.gd::test_ok": {"verdict": "green"}},
                "tests_face": {
                    "tests/unit/test_mixed.gd": "sha",
                    "tests/unit/test_old.gd": "sha"}}
    executions = [{"script": "tests/unit/test_mixed.gd", "rc": 1,
                   "out": "* test_mixed_pass\n* test_mixed_fail\n"
                          "[Failed] test_mixed_fail\n"}]
    merged = _merged_test_verdicts(
        baseline, executions, rerun_scripts={"test_mixed.gd"},
        dropped_scripts=set(), removed_rels=set(), fresh_gherkin=None,
        gherkin_rerun=set(), gherkin_dropped=set(),
        tests_face=baseline["tests_face"],
        arm_identities=["test_mixed.gd::test_mixed_pass",
                        "test_mixed.gd::test_mixed_fail"])
    assert merged["test_mixed.gd::test_mixed_pass"] == {"verdict": "green"}
    assert merged["test_mixed.gd::test_mixed_fail"]["verdict"] == "red"
    assert merged["test_mixed.gd::test_mixed_fail"]["classification"] == "new"
    # §SPEC-047（SEE-1656 决策 28 改判）：全部不可解析（无失败名、rc!=0）
    # =「没跑成」——分区判 not_run、这一轮续新作废；判定合并只消费
    # 「跑成了」的账，该脚本身份继承基线判定（不出保守红行）
    execs2 = [{"script": "tests/unit/test_mixed.gd", "rc": 1,
               "out": "boom"}]
    ran, timed_out, not_run = _partition_rerun_executions(execs2)
    assert ran == [] and timed_out == [] and \
        not_run[0]["shape"] == "rc_nonzero_no_failing_names", \
        (ran, timed_out, not_run)
    merged2 = _merged_test_verdicts(
        baseline, ran, rerun_scripts={"test_mixed.gd"},
        dropped_scripts=set(), removed_rels=set(), fresh_gherkin=None,
        gherkin_rerun=set(), gherkin_dropped=set(),
        tests_face=baseline["tests_face"],
        arm_identities=["test_mixed.gd::test_mixed_pass",
                        "test_mixed.gd::test_mixed_fail"])
    # 新身份的判定只从「跑成了」的账补表——没跑成轮不出行、不凭空记绿
    assert set(merged2) == set(baseline["test_verdicts"]), merged2

def test_r8_deleted_test_enters_change_face(tmp_path):
    """C3-R8 退回1：tests_face 里记录、盘上已删的测试文件必须进增量变更
    面（只记 drift 会让 refresh 走全量重建或增量后复检仍过期）；生产
    .gd 删除同走该面（因素表第 3 行 → prod_removed）。"""
    from godot_qa_toolkit.attrmap.map_fresh import _map_drift

    (tmp_path / "project.godot").write_text("config_version=5\n")
    doc = {"tests_face": {"tests/unit/test_gone.gd": "sha"},
           "file_sha256": {"src/prod_gone.gd": "sha"},
           "production_content_sha256": {}}
    changed, drift = _map_drift(doc, str(tmp_path), [])
    assert "tests/unit/test_gone.gd" in changed
    assert "removed:tests/unit/test_gone.gd" in drift
    assert "src/prod_gone.gd" in changed
    assert "removed:src/prod_gone.gd" in drift

def test_r5_increment_failure_keeps_old_bytes(tmp_path, monkeypatch):
    """C3-R5 项1 补充：增量产物校验不过 → 旧图字节不变（tmp 丢弃）。"""
    import hashlib as _hl

    from godot_qa_toolkit.attrmap import verdict_source as vs

    proj = _r2_project(tmp_path)
    map_file = proj / ".qa-cache" / "attribution-map.json"
    map_file.parent.mkdir(parents=True, exist_ok=True)
    map_file.write_text('{"schema_version": "test-attribution/7"}',
                        encoding="utf-8")
    before = _hl.sha256(map_file.read_bytes()).hexdigest()
    monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
    from godot_qa_toolkit.measurement import increment as _inc
    monkeypatch.setattr(_inc, "run_attribution_increment",
                        lambda *a, **k: (_ for _ in ()).throw(
                            _inc.IncrementError("increment failed: boom")))
    with pytest.raises(Exception):
        vs._prepare_increment_renewal(
            {"target_files": ["calc.gd"]}, str(proj),
            str(map_file), ["calc.gd"], timeout_s=60)
    assert _hl.sha256(map_file.read_bytes()).hexdigest() == before
    assert not list(map_file.parent.glob("*.renew-tmp")), "tmp 须清理"

def test_r9_env_switches_restored_after_serial_mutation(monkeypatch,
                                                        tmp_path):
    """C3-R9 退回4（§SPEC-034）迁移钉（SEE-1773 A3）：开关上收
    run_switches 会话槽后，串行 mutation 无论旗标为何都不触碰进程环境
    （旧通道是写 env 再 finally 恢复；新通道零写）——同进程后续操作天然
    不再带上前一个命令的开关。旗标→消费点的注入语义由 cmd_mutation 层
    槽包裹钉（test_see1667_intolerant_wiring_u2 / test_see1773_run_switches）
    承担；本测试直接调串行入口（SEE-1814 起为 executor 公开入口
    run_mutation_serial），槽为空，域消费点按 env 用户配置面回退。"""
    import os

    
    from godot_qa_toolkit import run_switches as rs_mod
    from godot_qa_toolkit.mutation import executor as executor_mod

    seen: dict = {}

    def fake_run_mutation(**kwargs):
        seen["slot"] = rs_mod.get_active_switches()
        return {"summary": {"jobs": 1}}

    monkeypatch.setattr(executor_mod, "run_mutation", fake_run_mutation)
    os.environ.pop("GQT_MUTATION_CHECK_BASELINE", None)
    os.environ.pop("GQT_MEASUREMENT_FAIL_ON_RED_BASELINE", None)
    # 原实参逐项对应：dry-run、budget=1、timeout=1、默认选面 line、旗标缺省。
    result = executor_mod.run_mutation_serial(
        "x.gd", str(tmp_path), budget=1, timeout_s=1, dry_run=True,
        mutation_warning=None, timeout_factor=1.0, mutate_all=False,
        binary_kind="gdscript", select_mode="line")
    assert seen == {"slot": None}
    assert result["summary"]["jobs"] == 1
    assert "GQT_MUTATION_CHECK_BASELINE" not in os.environ
    assert "GQT_MEASUREMENT_FAIL_ON_RED_BASELINE" not in os.environ
    assert rs_mod.get_active_switches() is None

def test_r9_env_map_restored_after_auto_map_build(tmp_path, monkeypatch):
    """C3-R20 迁移（定案 20 / §SPEC-034）：GQT_ATTRIBUTION_MAP 环境变量
    通道退役——自动建图不读、不写、不恢复该变量（进程环境零接触），
    地图唯一、位置由代码决定。"""
    import os

    calls: dict = {}

    def fake_generate(*_a, **_k):
        out = tmp_path / ".qa-cache" / "attribution-map.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text("{}", encoding="utf-8")
        calls["during"] = os.environ.get("GQT_ATTRIBUTION_MAP")
        return str(out)

    mode_stub = lambda: "auto"
    monkeypatch.setattr(ams, "mode", mode_stub)
    monkeypatch.setattr(amb, "_ensure_generate", fake_generate)
    monkeypatch.setattr(ams, "_default_map_reuse",
                        lambda *_a, **_k: (None, ""))
    monkeypatch.setenv("GQT_ATTRIBUTION_MAP", "/explicit/preset.json")
    got = amb.ensure_map(str(tmp_path), ["x.gd"], force=True)
    assert got == str(tmp_path / ".qa-cache" / "attribution-map.json")
    # 通道退役：建图全程不读也不改该变量（预设值原样保留，仅是死值）
    assert calls["during"] == "/explicit/preset.json"
    assert os.environ.get("GQT_ATTRIBUTION_MAP") == "/explicit/preset.json"

def test_r10_loop_baseline_returns_synthesized_snapshot(tmp_path,
                                                        monkeypatch):
    """C3-R10 退回4：--select full 入口的 _loop_baseline 在 precomputed
    缺席时于函数内部合成 map 基线——回传给调用方（第 5 元素），调用方
    才能把 snapshot 交给 _map_parity_gate（负对照生效的行为前提）。"""
    from godot_qa_toolkit.mutation import runner

    snap = {"rc": 0, "tail": "", "elapsed": 0.0, "source": "map"}
    monkeypatch.setattr(runner, "_synthesized_map_baseline",
                        lambda *_a, **_k: snap)
    (tmp_path / "target.gd").write_text("extends RefCounted\n")
    bf, dirty, reused, elapsed, returned = runner._loop_baseline(
        str(tmp_path), tmp_path / "target.gd", str(tmp_path), None,
        timeout_s=30, precomputed_baseline=None, timeout_factor=1.0)
    assert returned is snap
    assert reused is True

def test_r10_cli_main_restores_proc_env(monkeypatch, tmp_path):
    """C3-R20 迁移（定案 20 / §SPEC-034）CLI 入口层：显式 --attribution-map
    退役；cli.main 调用结束后进程环境不残留 map/check-baseline 通道
    变量——其后的默认调用 mapping 路径与各自新进程一致。"""
    import os

    import godot_qa_toolkit.cli as cli_mod

    (tmp_path / "project.godot").write_text("config_version=5\n")

    for key in ("GQT_MUTATION_CHECK_BASELINE", "GQT_ATTRIBUTION_MAP",
                "GQT_ATTRIBUTION_MAP_MODE"):
        os.environ.pop(key, None)
    # C3-R20 迁移（定案 20）：--attribution-map 退役 → argparse exit 2；
    # 用法错同样不得向进程环境写入 map 通道变量
    argv_explicit = ["mutation", "x.gd", "--dry-run",
                     "--attribution-map", str(tmp_path / "explicit-map.json"),
                     "--project-root", str(tmp_path)]
    try:
        cli_mod.main(argv_explicit)
        raised = False
    except SystemExit as ei:
        raised = ei.code == 2
    assert raised, "显式 --attribution-map 必须是 argparse 用法错"
    assert os.environ.get("GQT_ATTRIBUTION_MAP") is None
    argv_default = ["mutation", "x.gd", "--dry-run",
                    "--project-root", str(tmp_path)]
    rc2 = cli_mod.main(argv_default)
    assert rc2 in (0, 1, 2)
    # 默认调用不残留任何 map 路径
    assert os.environ.get("GQT_ATTRIBUTION_MAP") is None
    argv_check = ["mutation", "x.gd", "--dry-run", "--check-baseline",
                  "--project-root", str(tmp_path)]
    rc3 = cli_mod.main(argv_check)
    assert rc3 in (0, 1, 2)
    assert os.environ.get("GQT_MUTATION_CHECK_BASELINE") is None
