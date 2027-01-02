"""SEE-1807 B05a：账本原生续新闭环与门面薄委托（秒级合成账本 + 假执行原语）。

全部测试零真机、零子进程全量：闭环执行原语用显式假 `runner`（按公开方法契约回传合成
探针 facts、并按收到的 CSV 日志路径写合成 JSONL），覆盖 `select_and_renew` 同一次选测、
分流原语 `.feature`→`feature_key`、门面薄委托、零旧图 IO/零旧投影、全 fresh 复检与
fail-loud 不救场、`ledger_status_dict` 与新计划同源及 `scope` 单一口径。
"""

from __future__ import annotations

import inspect
import json
from pathlib import Path

import pytest

from godot_qa_toolkit import toolchain_face
from godot_qa_toolkit.attrmap import ledger_csv as lcsv
from godot_qa_toolkit.attrmap import ledger_cycle as lcyc
from godot_qa_toolkit.attrmap import ledger_entry as le
from godot_qa_toolkit.attrmap import ledger_gate as lg
from godot_qa_toolkit.attrmap import ledger_select as lsel
from godot_qa_toolkit.attrmap import ledger_store as ls
from godot_qa_toolkit.map_errors import MapContractError

from tests.support import ledger_seed as seed


class FakeRunner:
    """记录分流与插桩参数的公开契约假执行原语（可注入失败/超时）。"""

    def __init__(self, *, lines=None, verdict="green", csv_reads=None,
                 fail_uninstrumented=False, fail_instrumented=False, skip_exec=False):
        self.calls = {"inst": [], "uninst": [], "gh": []}
        self.lines = lines or {}
        self.verdict = verdict
        self.csv_reads = csv_reads or []
        self.fail_uninstrumented = fail_uninstrumented
        self.fail_instrumented = fail_instrumented
        self.skip_exec = skip_exec

    def _gut_payload(self, scripts_res):
        t2l, verdicts, ran_idents = {}, {}, []
        for s_res in scripts_res:
            ident = f"{s_res}::test_a"
            t2l[ident] = {k: list(v) for k, v in self.lines.items()}
            verdicts[ident] = {"verdict": self.verdict, "classification": None}
            ran_idents.append(ident)
        return {
            "probe_measured": False, "test_to_lines": t2l,
            "script_to_lines": {}, "test_to_functions": {},
            "script_to_functions": {}, "verdicts": verdicts,
            "ran_idents": ran_idents, "executed_scripts": list(scripts_res),
            "not_run": [], "timed_out": [],
        }

    def measure_gut_instrumented(self, project_root, instrument_rels,
                                 script_names, timeout_s, *,
                                 gut_dirs=None, run_uuid=None, recipe=None,
                                 env_extra=None, workers=None,
                                 renew_budget_s=None, machine_snapshot=None,
                                 slot_executor=None):
        self.calls["inst"].append({
            "instrument_rels": sorted(instrument_rels),
            "script_names": sorted(script_names), "timeout_s": timeout_s,
            "env_extra": dict(env_extra) if env_extra else None,
            "workers": workers})
        if self.fail_instrumented:
            return {"probe_measured": True, "test_to_lines": {},
                    "script_to_lines": {}, "verdicts": {}, "ran_idents": [],
                    "executed_scripts": [], "not_run": ["instrumented_fail"],
                    "timed_out": []}
        log_p = (env_extra or {}).get("GQT_CSV_READ_LOG") if env_extra else None
        wrote = False
        if log_p and self.csv_reads:
            Path(log_p).write_text(
                json.dumps({"heartbeat": "u", "pid": 1}) + "\n"
                + "".join(json.dumps(r) + "\n" for r in self.csv_reads),
                encoding="utf-8")
            wrote = True
        all_res = toolchain_face.gut_test_scripts(project_root)
        wanted = {Path(s).name for s in script_names}
        scripts_res = sorted({r for r in all_res if Path(r).name in wanted})
        p = self._gut_payload(scripts_res)
        p["probe_measured"] = True
        p["leg_evidence"] = {"bundles": len(instrument_rels) or 1,
                             "probes_fired": 3, "vacuous": False}
        p["csv_log_paths"] = [log_p] if wrote else []
        p["csv_completed_scripts"] = list(scripts_res) if wrote else []
        p["csv_missing_paths"] = []
        p["parallelism"] = int(workers) if workers else 1
        return p

    def measure_gut_uninstrumented(self, project_root, script_rels,
                                   timeout_s, *, csv_log_path=None,
                                   gut_dirs=None, mark_current_test=True,
                                   workers=None, renew_budget_s=None,
                                   machine_snapshot=None):
        self.calls["uninst"].append({
            "script_rels": sorted(script_rels), "mark_current_test": mark_current_test,
            "csv_log_path": csv_log_path, "workers": workers})
        assert mark_current_test is True
        if self.fail_uninstrumented:
            return {"probe_measured": False, "test_to_lines": {},
                    "script_to_lines": {}, "verdicts": {}, "ran_idents": [],
                    "executed_scripts": [], "not_run": list(script_rels),
                    "timed_out": []}
        wrote = False
        if csv_log_path:
            rows = [r for r in self.csv_reads if True]
            if rows:
                Path(csv_log_path).write_text(
                    json.dumps({"heartbeat": "u", "pid": 1}) + "\n"
                    + "".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
                wrote = True
        scripts_res = [s if s.startswith("res://") else "res://" + s
                       for s in script_rels]
        out = self._gut_payload(scripts_res)
        out["csv_log_paths"] = [csv_log_path] if wrote else []
        out["csv_completed_scripts"] = list(scripts_res) if wrote else []
        out["csv_missing_paths"] = []
        out["parallelism"] = int(workers) if workers else 1
        return out

    def measure_gherkin(self, project_root, feature_keys, instrument_rels,
                        timeout_s, *, run_uuid=None, recipe=None, shards=None,
                        renew_budget_s=None, machine_snapshot=None):
        self.calls["gh"].append({"feature_keys": sorted(feature_keys),
                                 "instrument_rels": sorted(instrument_rels),
                                 "shards": shards})
        t2l = {f"gherkin://feature/{k}::sc_1": dict(self.lines) for k in feature_keys}
        return {
            "test_to_lines": t2l, "test_to_functions": {},
            "verdicts": {i: {"verdict": "green"} for i in t2l},
            "feature_keys": list(feature_keys), "not_run": [],
        }


@pytest.fixture
def env_stub(monkeypatch):
    seed.install_fake_env(monkeypatch)
    # 默认关闭 Gherkin 的运行时开关不影响本文件显式测试：确保未设停用环境变量
    monkeypatch.delenv("GQT_MEASUREMENT_GHERKIN_DISABLED", raising=False)
    return monkeypatch


def _proj(tmp_path, *, files=None, features=("demo",), name="p"):
    return seed.make_project(tmp_path, name, files=files, features=features)


def test_split_selection_diverts_feature_to_feature_key(env_stub, tmp_path):
    proj = _proj(tmp_path, files={
        "prod.gd": seed.node_src(),
        "tests/unit/test_a.gd": seed.gut_src(["test_a"]),
        "addons/gqt_gherkin/features/login-flow.feature": "Feature: L\n",
    }, features=())
    root = str(proj)
    seed.seed_ledger(proj, [])
    sel = {"scripts": ["res://tests/unit/test_a.gd",
                       "res://addons/gqt_gherkin/features/login-flow.feature"],
           "expired_unfilled": [], "sources": {}, "instrument_targets": ["prod.gd", "data.csv"]}
    (Path(root) / "data.csv").write_text("k,v\na,1\n", encoding="utf-8")
    out = lcyc.split_selection_for_renew(root, sel)
    assert out["gut_scripts"] == ["res://tests/unit/test_a.gd"]
    assert out["gut_script_names"] == ["test_a.gd"]
    assert out["feature_keys"] == ["login_flow"], out["feature_keys"]
    assert all(not k.startswith("res://") for k in out["feature_keys"])
    assert out["instrument_targets"] == ["prod.gd"]


def test_split_selection_collects_removed_test_scripts(env_stub, tmp_path):
    proj = _proj(tmp_path, files={
        "prod.gd": seed.node_src(),
        "tests/unit/test_gone.gd": seed.gut_src(["test_a"]),
    }, features=())
    root = str(proj)
    rec = seed.make_rec(root, "res://tests/unit/test_gone.gd::test_a",
                        "res://tests/unit/test_gone.gd", {})
    seed.seed_ledger(proj, [rec])
    (proj / "tests/unit/test_gone.gd").unlink()
    out = lcyc.split_selection_for_renew(root, {"scripts": [], "instrument_targets": []})
    assert out["removed_test_scripts"] == ["tests/unit/test_gone.gd"]


def test_facade_refresh_and_select_and_renew_thin_delegate(env_stub, tmp_path, monkeypatch):
    calls = []

    def _fake_cycle(p_root, files=None, timeout_s=600, renew_budget_s=None, **kw):
        calls.append(("cycle", p_root, files, timeout_s, renew_budget_s, kw))
        return {"fresh": True, "already_fresh": True, "no_view": True}

    def _fake_combo(p_root, changed_files, timeout_s=600, renew_budget_s=None, **kw):
        calls.append(("combo", p_root, changed_files, timeout_s, renew_budget_s, kw))
        return {"selection": {}, "refresh": {}}

    monkeypatch.setattr(lcyc, "refresh_cycle", _fake_cycle)
    monkeypatch.setattr(lcyc, "select_and_renew_cycle", _fake_combo)
    root = str(tmp_path)
    out1 = le.refresh_ledger(root, files=["prod.gd"], timeout_s=123,
                             renew_budget_s=44, shard_width=8, gherkin_shards=2)
    assert out1 == {"fresh": True, "already_fresh": True, "no_view": True}
    out2 = le.select_and_renew(root, ["prod.gd"], timeout_s=77, renew_budget_s=11)
    assert out2 == {"selection": {}, "refresh": {}}
    assert calls[0][0] == "cycle" and calls[1][0] == "combo"


def test_select_and_renew_single_selection_matches_executed_set(env_stub, tmp_path, monkeypatch):
    proj = _proj(tmp_path, files={
        "prod.gd": seed.node_src(),
        "other.gd": seed.node_src(),
        "tests/unit/test_a.gd": seed.gut_src(["test_a"]),
        "tests/unit/test_other.gd": seed.gut_src(["test_a"], preloads=["other.gd"]),
    }, features=("demo",))
    root = str(proj)
    # 先用旧记录建立基线，再改 prod.gd 使记录过期
    seed.seed_ledger(proj, [
        seed.make_rec(root, "res://tests/unit/test_a.gd::test_a",
                      "res://tests/unit/test_a.gd", {"prod.gd": [2]}),
        seed.make_rec(root, "res://tests/unit/test_other.gd::test_a",
                      "res://tests/unit/test_other.gd", {"other.gd": [2]}),
    ])
    (proj / "prod.gd").write_text(seed.node_src() + "# changed\n", encoding="utf-8")
    n_calls = []
    real_sel = lsel.select_tests_for_changes

    def _counting_sel(*a, **kw):
        n_calls.append(1)
        return real_sel(*a, **kw)

    monkeypatch.setattr(lsel, "select_tests_for_changes", _counting_sel)
    fake = FakeRunner(lines={"prod.gd": [2]}, csv_reads=[])
    out = lcyc.select_and_renew_cycle(root, ["prod.gd"], runner=fake, timeout_s=120)
    assert len(n_calls) == 1, n_calls
    sel = out["selection"]
    assert set(sel) == {"scripts", "expired_unfilled", "sources"}
    assert out["refresh"]["fresh"] is True and "view" not in out["refresh"]
    assert "res://tests/unit/test_a.gd" in sel["scripts"]
    assert "res://tests/unit/test_other.gd" not in sel["scripts"]
    assert fake.calls["inst"][0]["instrument_rels"] == ["prod.gd"]
    # B06d-1 契约（R-1）：腿脚本清单以 res:// 全路径传递，杜绝 basename 撞名
    assert fake.calls["inst"][0]["script_names"] == ["res://tests/unit/test_a.gd"]
    assert fake.calls["gh"] == []  # 无 .feature 选中不跑 Gherkin


def test_closed_loop_gherkin_feature_change_only_runs_gherkin_leg(env_stub, tmp_path):
    proj = _proj(tmp_path, files={
        "prod.gd": seed.node_src(),
        "tests/unit/test_a.gd": seed.gut_src(["test_a"]),
        "addons/gqt_gherkin/features/demo.feature": "Feature: demo\n  Scenario: s0\n",
    })
    root = str(proj)
    gh_rec = ls.make_record(
        root, lane="test", arm="gherkin",
        identity="gherkin://feature/demo::t1",
        script="res://addons/gqt_gherkin/features/demo.feature",
        lines={"prod.gd": [2]}, feature_key="demo",
        feature_path="addons/gqt_gherkin/features/demo.feature")
    seed.seed_ledger(proj, [
        seed.make_rec(root, "res://tests/unit/test_a.gd::test_a",
                      "res://tests/unit/test_a.gd", {"prod.gd": [2]}),
        gh_rec,
    ])
    (proj / "addons/gqt_gherkin/features/demo.feature").write_text(
        "Feature: demo\n  Scenario: s0\n  # touch\n", encoding="utf-8")
    fake = FakeRunner(lines={"prod.gd": [2]})
    out = lcyc.select_and_renew_cycle(
        root, ["addons/gqt_gherkin/features/demo.feature"], runner=fake)
    # 纯 feature 变更只选 Gherkin（不拉 GUT）；插桩差集为空，非插桩行原样保留
    assert fake.calls["inst"] == [] and fake.calls["uninst"] == []
    assert fake.calls["gh"][0]["feature_keys"] == ["demo"]
    assert out["refresh"]["fresh"] is True


def test_refresh_ledger_zero_legacy_io_and_zero_projection(env_stub, tmp_path, monkeypatch):
    from godot_qa_toolkit.attrmap import ledger_projection, map_source

    def _boom(*a, **kw):
        raise AssertionError("legacy map/projection function must not be called")

    for mod, name in (
            (map_source, "load_map"), (map_source, "read_map_doc_soft"),
            (map_source, "default_map_path"), (map_source, "map_path"),
            (ledger_projection, "export_legacy_map"),
            (ledger_projection, "project_legacy_doc"),
            (ledger_projection, "project_tables")):
        monkeypatch.setattr(mod, name, _boom)
    real_open = open

    def _guard_open(file, *a, **kw):
        if "attribution-map.json" in str(file):
            raise AssertionError("attribution-map.json must not be opened")
        return real_open(file, *a, **kw)

    monkeypatch.setattr("builtins.open", _guard_open)

    proj = _proj(tmp_path, features=())
    root = str(proj)
    fake = FakeRunner(lines={"prod.gd": [2]})
    out = lcyc.refresh_cycle(root, files=["prod.gd"], runner=fake)
    assert out["fresh"] is True and "view" not in out
    assert not (Path(root) / ".qa-cache" / "attribution-map.json").exists()


def test_first_build_no_heads_builds_full_ledger_and_tables(env_stub, tmp_path):
    proj = _proj(tmp_path, features=())
    root = str(proj)
    fake = FakeRunner(lines={"prod.gd": [2]})
    out = lcyc.refresh_cycle(root, files=None, runner=fake)
    assert out["fresh"] is True and out["already_fresh"] is False
    st = le.freshness_state(root)
    assert st["fresh"] is True and st["present"] is True
    assert le.target_universe(root) == ["prod.gd"]
    assert le.instrumentable_lines_of(root, "prod.gd") != []
    assert ls.current_records(root, lane="test")
    # 插桩差集为生产 .gd 全集（prod.gd）
    assert fake.calls["inst"][0]["instrument_rels"] == ["prod.gd"]


def test_closed_loop_fails_loud_when_post_check_not_fresh(env_stub, tmp_path):
    proj = _proj(tmp_path, features=())
    root = str(proj)
    seed.seed_ledger(proj, [
        seed.make_rec(root, "res://tests/unit/test_a.gd::test_a",
                      "res://tests/unit/test_a.gd", {"prod.gd": [2]}),
    ])
    (proj / "prod.gd").write_text(seed.node_src() + "# unrun-drift\n", encoding="utf-8")
    fake = FakeRunner(lines={"prod.gd": [2]})
    # 显式空变更集选不到任何脚本 → 未跑记录不被洗白 → 复检仍 stale → fail-loud 不救场
    with pytest.raises(MapContractError) as ei:
        lcyc.select_and_renew_cycle(root, [], runner=fake)
    assert getattr(ei.value, "mismatches", None)
    assert lg.records_state(root)["fresh"] is False


def test_closed_loop_fails_loud_on_execution_failure(env_stub, tmp_path):
    proj = _proj(tmp_path, features=())
    root = str(proj)
    seed.seed_ledger(proj, [
        seed.make_rec(root, "res://tests/unit/test_a.gd::test_a",
                      "res://tests/unit/test_a.gd", {"prod.gd": [2]})])
    (proj / "prod.gd").write_text(seed.node_src() + "# prod changed\n", encoding="utf-8")
    fake = FakeRunner(fail_instrumented=True)
    with pytest.raises(MapContractError, match="not_run|failed to execute"):
        lcyc.select_and_renew_cycle(root, ["prod.gd"], runner=fake)


def test_ledger_status_dict_plan_source_and_scope_no_rerun_plan(env_stub, tmp_path, monkeypatch):
    def _boom(*a, **kw):
        raise AssertionError("ledger_status_dict must not call legacy rerun_plan")

    monkeypatch.setattr(lg, "rerun_plan", _boom)
    proj = _proj(tmp_path, features=())
    root = str(proj)
    st_missing = le.freshness_state(root)
    assert st_missing["present"] is False and st_missing["would_refresh"] == "create"
    assert st_missing["scope"] == []

    seed.seed_ledger(proj, [
        seed.make_rec(root, "res://tests/unit/test_a.gd::test_a",
                      "res://tests/unit/test_a.gd", {"prod.gd": [2]}),
    ])
    st_fresh = le.freshness_state(root)
    assert st_fresh["fresh"] is True and st_fresh["would_refresh"] is None

    (proj / "prod.gd").write_text(seed.node_src() + "# stale\n", encoding="utf-8")
    st_stale = le.freshness_state(root)
    h_s, recs_s = lg.load_inputs(root)
    expected_brief = lcyc.plan_brief(lg.records_state(root), h_s, recs_s)
    assert (st_stale["would_refresh"], st_stale["reason"]) == tuple(expected_brief)
    assert st_stale["would_refresh"] is not None and st_stale["reason"]
    assert st_stale["scope"] == sorted({m["kind"] for m in st_stale["mismatches"] if m.get("kind")})


def test_refresh_cycle_files_none_auto_stale_and_already_fresh_noop(env_stub, tmp_path):
    proj = _proj(tmp_path, features=("demo",))
    root = str(proj)
    gh_rec = ls.make_record(
        root, lane="test", arm="gherkin",
        identity="gherkin://feature/demo::t1",
        script="res://addons/gqt_gherkin/features/demo.feature",
        lines={}, feature_key="demo",
        feature_path="addons/gqt_gherkin/features/demo.feature")
    # seed 前先落盘一条 Gherkin 记录，随后改 .feature 让 Gherkin 记录 stale
    seed.seed_ledger(proj, [gh_rec])
    (proj / "addons/gqt_gherkin/features/demo.feature").write_text(
        "Feature: demo\n  Scenario: s0\n  # changed\n", encoding="utf-8")
    # fresh 子项目先验证 already_fresh noop（另一独立项目）
    proj_fresh = _proj(tmp_path, name="pf", features=())
    root_fresh = str(proj_fresh)
    seed.seed_ledger(proj_fresh, [
        seed.make_rec(root_fresh, "res://tests/unit/test_a.gd::test_a",
                      "res://tests/unit/test_a.gd", {"prod.gd": [2]})])
    noop = lcyc.refresh_cycle(root_fresh, files=None, runner=FakeRunner())
    assert noop["fresh"] is True and noop["already_fresh"] is True
    assert noop["executor"]["channel"] == "noop"

    # files=None 非 fresh 走 _auto_changed_rels（含 stale Gherkin feature rel）
    fake = FakeRunner(lines={"prod.gd": [2]})
    out = lcyc.refresh_cycle(root, files=None, runner=fake)
    assert out["fresh"] is True and out["already_fresh"] is False
    assert fake.calls["gh"] and fake.calls["gh"][0]["feature_keys"] == ["demo"]
    assert fake.calls["inst"] == []


def test_facade_refresh_ledger_public_runner_factory_patch(env_stub, tmp_path, monkeypatch):
    from godot_qa_toolkit.measurement import ledger_legs

    proj = _proj(tmp_path, features=())
    root = str(proj)
    fake = FakeRunner(lines={"prod.gd": [2]})
    monkeypatch.setattr(ledger_legs, "LedgerLegRunner", lambda: fake)
    out = le.refresh_ledger(root, files=["prod.gd"], timeout_s=90)
    assert out["fresh"] is True and "view" not in out
    assert fake.calls["inst"][0]["instrument_rels"] == ["prod.gd"]


def test_ingest_probe_facts_remove_deleted_csv_from_store_and_inputs(env_stub, tmp_path):
    csv_rel = "data/del_csv.csv"
    proj = seed.make_project(tmp_path, features=(), files={
        csv_rel: "k,v\na,1\n", "prod.gd": seed.node_src(),
        "tests/unit/test_a.gd": seed.gut_src(["test_a"])})
    root = str(proj)
    lcsv.merge_csv_reads(root, [{
        "script": "tests/unit/test_a.gd", "table": csv_rel,
        "line": 2, "row_key": "a"}])
    rec = ls.make_record(root, lane="test", arm="gut_full",
                         identity="res://tests/unit/test_a.gd::test_a",
                         script="res://tests/unit/test_a.gd",
                         lines={"prod.gd": [2]}, csv_read_rels=[csv_rel])
    seed.seed_ledger(proj, [rec])
    (proj / csv_rel).unlink()
    from godot_qa_toolkit.attrmap import ledger_writeback as lwb

    lwb.ingest_probe_facts(root, {}, removed_rels=[csv_rel])
    cr = lcsv.load_csv_reads(root)
    assert csv_rel not in cr["tables"]
    assert csv_rel not in cr["by_script"].get("tests/unit/test_a.gd", {})
    r_now = ls.current_records(root)[0]
    assert csv_rel not in r_now["input_files"]
    assert lg.records_state(root)["fresh"] is True


def _csv_read_jsonl(script_res, table, row_key):
    return {"identity": f"{script_res}::test_a", "script": script_res,
            "test": "test_a", "table": table, "line": 2, "row_key": row_key}


def test_n2_instrumented_runs_once_with_env_extra_and_harvests_csv(env_stub, tmp_path):
    csv_rel = "data/n2.csv"
    proj = _proj(tmp_path, features=(), files={
        "prod.gd": seed.node_src(), csv_rel: "k,v\nr_old,1\nr_new,2\n",
        "tests/unit/test_a.gd": seed.gut_src(["test_a"])})
    root = str(proj)
    lcsv.merge_csv_reads(root, [_csv_read_jsonl("res://tests/unit/test_a.gd", csv_rel, "r_old")])
    seed.seed_ledger(proj, [
        seed.make_rec(root, "res://tests/unit/test_a.gd::test_a",
                      "res://tests/unit/test_a.gd", {"prod.gd": [2]})])
    (proj / "prod.gd").write_text(seed.node_src() + "# prod v2\n", encoding="utf-8")
    (proj / csv_rel).write_text("k,v\nr_old,1\nr_new,2\n", encoding="utf-8")

    fake = FakeRunner(lines={"prod.gd": [3]}, csv_reads=[
        _csv_read_jsonl("res://tests/unit/test_a.gd", csv_rel, "r_new")])
    out = lcyc.select_and_renew_cycle(root, ["prod.gd", csv_rel], runner=fake)
    assert out["refresh"]["fresh"] is True
    # 插桩分支只跑一次插桩腿，不再白跑第二遍非插桩腿
    assert len(fake.calls["inst"]) == 1
    assert fake.calls["uninst"] == [], fake.calls["uninst"]
    env_x = fake.calls["inst"][0]["env_extra"]
    assert env_x and str(env_x.get("GQT_CSV_READ_LOG", "")).endswith(".jsonl")
    assert Path(env_x["GQT_CSV_READ_LOG"]).is_absolute()
    # 行覆盖与 CSV 读表日志一次插桩运行同时产出写回
    cur = {r["identity"]: r for r in ls.current_records(root, lane="test")}
    r_a = cur["res://tests/unit/test_a.gd::test_a"]
    assert r_a["lines"]["prod.gd"] == [3]
    cr = lcsv.load_csv_reads(root)
    assert cr["by_script"]["tests/unit/test_a.gd"][csv_rel]["row_keys"] == ["r_new"]
    assert r_a["input_files"][csv_rel] and lg.records_state(root)["fresh"] is True


def test_n2_no_instrument_targets_runs_uninstrumented_once_writes_verdict(env_stub, tmp_path):
    csv_rel = "data/n2b.csv"
    proj = _proj(tmp_path, features=(), files={
        "prod.gd": seed.node_src(), "other.gd": seed.node_src(), csv_rel: "k,v\nr1,1\n",
        "tests/unit/test_a.gd": seed.gut_src(["test_a"]),
        "tests/unit/test_b.gd": seed.gut_src(["test_a"])})
    root = str(proj)
    lcsv.merge_csv_reads(root, [_csv_read_jsonl("res://tests/unit/test_a.gd", csv_rel, "r1")])
    # 2 条 GUT 记录仅 test_a 因读 CSV 过期 → 非全量（普通差集）且 CSV 变更插桩目标为空 → 走非插桩腿
    seed.seed_ledger(proj, [
        seed.make_rec(root, "res://tests/unit/test_a.gd::test_a",
                      "res://tests/unit/test_a.gd", {"prod.gd": [2]}),
        seed.make_rec(root, "res://tests/unit/test_b.gd::test_a",
                      "res://tests/unit/test_b.gd", {"other.gd": [2]})])
    (proj / csv_rel).write_text("k,v\nr1,9\n", encoding="utf-8")

    fake = FakeRunner(verdict="red", csv_reads=[
        _csv_read_jsonl("res://tests/unit/test_a.gd", csv_rel, "r1")])
    out = lcyc.select_and_renew_cycle(root, [csv_rel], runner=fake)
    assert out["refresh"]["instrumented_files"] == []
    assert fake.calls["inst"] == []
    assert len(fake.calls["uninst"]) == 1
    assert fake.calls["uninst"][0]["mark_current_test"] is True
    assert fake.calls["uninst"][0]["csv_log_path"]
    r_a = ls.current_records(root, lane="test")[0]
    assert r_a["verdict"] == "red"  # 非插桩腿 verdict 正常写回
    assert out["refresh"]["fresh"] is True and lg.records_state(root)["fresh"] is True


def test_n3_plan_brief_shared_full_increment_and_status_no_select(env_stub, tmp_path, monkeypatch):
    # 全量条件：账本全部 GUT test 记录均过期 → would_refresh="full" 且闭环 channel="full_measurement"
    proj = _proj(tmp_path, features=(), files={
        "prod.gd": seed.node_src(), "tests/unit/test_a.gd": seed.gut_src(["test_a"])})
    root = str(proj)
    seed.seed_ledger(proj, [
        seed.make_rec(root, "res://tests/unit/test_a.gd::test_a",
                      "res://tests/unit/test_a.gd", {"prod.gd": [2]})])
    (proj / "prod.gd").write_text(seed.node_src() + "# all gut stale\n", encoding="utf-8")

    assert "selection" not in inspect.signature(lcyc.plan_brief).parameters
    h, recs = lg.load_inputs(root)
    st = lg.records_state(root)
    brief_full = lcyc.plan_brief(st, h, recs)
    assert brief_full[0] == "full", brief_full

    def _no_select(*a, **kw):
        raise AssertionError("ledger_status_dict must not run select_tests_for_changes")

    with monkeypatch.context() as m:
        m.setattr(lsel, "select_tests_for_changes", _no_select)
        fs_full = le.freshness_state(root)
        assert fs_full["would_refresh"] == "full" and fs_full["reason"]

    out_full = lcyc.refresh_cycle(root, files=None, runner=FakeRunner(lines={"prod.gd": [2]}))
    assert out_full["executor"]["channel"] == "full_measurement"
    assert le.freshness_state(root)["would_refresh"] is None  # fresh → None

    # 普通差集对照：2 条 GUT 记录只 1 条过期 → would_refresh="increment" 且闭环 channel="incremental"
    proj2 = _proj(tmp_path, name="inc", features=(), files={
        "prod.gd": seed.node_src(), "other.gd": seed.node_src(),
        "tests/unit/test_a.gd": seed.gut_src(["test_a"]),
        "tests/unit/test_b.gd": seed.gut_src(["test_a"])})
    root2 = str(proj2)
    seed.seed_ledger(proj2, [
        seed.make_rec(root2, "res://tests/unit/test_a.gd::test_a",
                      "res://tests/unit/test_a.gd", {"prod.gd": [2]}),
        seed.make_rec(root2, "res://tests/unit/test_b.gd::test_a",
                      "res://tests/unit/test_b.gd", {"other.gd": [2]})])
    (proj2 / "prod.gd").write_text(seed.node_src() + "# one of two stale\n", encoding="utf-8")
    h2, recs2 = lg.load_inputs(root2)
    st2 = lg.records_state(root2)
    assert lcyc.plan_brief(st2, h2, recs2)[0] == "increment"
    with monkeypatch.context() as m:
        m.setattr(lsel, "select_tests_for_changes", _no_select)
        assert le.freshness_state(root2)["would_refresh"] == "increment"
    fake2 = FakeRunner(lines={"prod.gd": [2]})
    out_inc = lcyc.refresh_cycle(root2, files=None, runner=fake2)
    assert out_inc["executor"]["channel"] == "incremental"
