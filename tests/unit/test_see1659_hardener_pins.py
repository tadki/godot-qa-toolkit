"""SEE-1659 hardener 轮新钉（§SPEC-012/023，起点 `ddc3bc6`，只改测试）。

本文件收口五组判据（每条测试的判据来源见 docstring）：
- Final Review @`c39caf3` 提给硬化轮的结构钉：生产调用方调
  `resolve_selection` 恒 `renew=False`（checker：`tests/integration/
  check_see1659_renew_pin.py`，补 S4 只拒 True 不拒漏传的缺口）；
- §SPEC-058 挂点 (c)：`amb._increment_apply` 旧续新腿上的
  `.qa-cache/.gitignore` 写入行为钉（生产不可达性由结构钉守着——
  本钉只钉「可达时行为正确」，两钉合起来才是挂点 (c) 的完整判据）；
- §SPEC-059c（FR-3）正面：显式 `--tests` 入口的早续新保留（此前只有
  反面真机取证，无常驻测试）；
- planning `_ensure_shared_baseline` 的冷跑兜底车道钉（cold 源
  `--select full` + jobs>1 的共享基线；地图源下由 executor 预填充
  None 键使其不触发——不可达性属 FR-4 修复面的等价证明素材）；
- C3-R32 两处范围外改动（L-D）常驻钉：① `prod_new` 宇宙外过滤、
  ② 存储工具链哈希缺席时漂移被掩蔽（QA-R9 实测形态，钉住现状）；
- HIGH-N1 修复面的 `_red_feature_keys` 直测（此前仅经真实腿间接覆盖）；
- L-AA feature 腿对照侧常驻钉：对照判绿必须有执行证据（executions
  里 rc==0 的记录），green ⊆ executed-rc0。
"""

from __future__ import annotations
from godot_qa_toolkit.attrmap import map_source as ams
from godot_qa_toolkit.attrmap import map_build as amb

import json
import subprocess
import sys
from pathlib import Path

from tests.unit.map_contract_fixtures import (
    _fresh_doc,
    _make_project,
    _write_map,
)

CHECKER = (Path(__file__).resolve().parents[1] / "integration"
           / "check_see1659_renew_pin.py")


def test_renew_pin_structure_all_pass():
    """生产调用面 renew 显式 False 结构钉（R1/R2 全 PASS、末行
    `RENEW-PIN PASS`、exit 0）。判据：Final Review @`c39caf3`
    「钉一条生产调用方调 resolve_selection 恒 renew=False 的结构钉」。"""
    proc = subprocess.run([sys.executable, str(CHECKER)],
                          capture_output=True, text=True, timeout=120)
    assert proc.returncode == 0, \
        f"renew 结构钉回退（生产调用面出现漏传/True）:\n{proc.stdout}\n" \
        f"{proc.stderr}"
    lines = [ln for ln in proc.stdout.strip().splitlines() if ln.strip()]
    assert lines[-1] == "RENEW-PIN PASS", lines[-3:]


def test_spec058c_old_renewal_leg_writes_self_ignore(tmp_path, monkeypatch):
    """§SPEC-058 挂点 (c)：`_increment_apply`（旧续新腿）增量落盘后同样补
    `.qa-cache/.gitignore`。该腿生产不可达（renew=False 结构钉守着），
    本测直接调 `_increment_apply` 钉行为——删掉 ：567 的挂点调用本测即红，
    挂点不被静默移除。"""
    import godot_qa_toolkit.measurement.increment as inc_mod
    import godot_qa_toolkit.mutation.truth_select as ts

    proj = _make_project(tmp_path)
    map_file = _write_map(proj, _fresh_doc(proj))

    def fake_increment(project_root, targets, recipe, path, changed, tmp,
                       *a, **k):
        Path(tmp).write_text(
            json.dumps(_fresh_doc(proj), ensure_ascii=False),
            encoding="utf-8")
        return {"mode": "increment"}

    monkeypatch.setattr(inc_mod, "run_attribution_increment", fake_increment)
    amb._increment_apply(str(proj), str(map_file), ["prod.gd"], 60, 0.0)
    gi = proj / ".qa-cache" / ".gitignore"
    assert gi.is_file(), "旧续新腿增量落盘后必须补自含忽略文件"
    assert gi.read_text(encoding="utf-8").strip() == "*"


def test_fr3_tests_entry_keeps_early_renewal(tmp_path, monkeypatch, capsys):
    """§SPEC-059c（FR-3）正面：显式 `--tests` 入口保留早续新——gate 排在
    单文件目标校验之前（与默认入口相反的顺序），stale 地图 + 写错的目标
    也先续新（QA-R17 真机面 `r17-c-tests-earlyrenew.json` 的常驻形态）。"""
    from types import SimpleNamespace

    import godot_qa_toolkit.cli as cli_mod
    import godot_qa_toolkit.attrmap.map_contract as mc

    proj = _make_project(tmp_path)
    _write_map(proj, _fresh_doc(proj))
    (proj / "prod.gd").write_text(
        "extends Node\nfunc f(a):\n\treturn a\n", encoding="utf-8")
    calls: list = []

    def spy_refresh(root, files, timeout_s=600):
        calls.append((root, tuple(files)))
        raise mc.MapContractError("early renewal probe: gate ran before "
                                  "target check")

    monkeypatch.setattr(mc, "refresh", spy_refresh)
    monkeypatch.setenv("GQT_MUTATION_BASELINE_SOURCE", "map")
    monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
    args = SimpleNamespace(
        project_root=str(proj), files=[str(proj / "nope.gd")],
        select_mode="line", dry_run=False, timeout=600,
        tests=["res://tests/unit/test_a.gd"])
    rc = cli_mod._prepare_mapping_face(args, None)
    assert len(calls) == 1, \
        f"--tests 入口必须先走 gate 早续新（refresh 调用 {len(calls)} 次）"
    assert rc is not None, "probe 异常必须以具名 JSON 出口"


def test_planning_shared_baseline_cold_fallback_pinned(monkeypatch):
    """planning `_ensure_shared_baseline` 冷跑兜底车道（cold 源 `--select
    full` + 并行度>1 的共享基线；地图源下 executor 以 None 键预填充使该
    分支不触发）。四格：缺 None 键 + jobs>1 → 恰一次冷跑并落键；已有 →
    零冷跑；scoped glob 缺失 → 返回 None 零冷跑；jobs=1 → 零冷跑。"""
    import godot_qa_toolkit.mutation.executor as executor_mod
    import godot_qa_toolkit.mutation.planning as planning_mod

    calls: list = []

    def fake_snapshot(project_root, tests_glob, timeout_s):
        calls.append((project_root, tests_glob, timeout_s))
        return {"rc": 0, "failures": []}

    # `_x` 经 executor 模块命名空间解析共享 helper（patch seam）
    monkeypatch.setattr(executor_mod, "_run_baseline_snapshot", fake_snapshot)
    # 四格共用断言：baselines dict 原地补 None 键，返回值即快照
    baselines: dict = {}
    got = planning_mod._ensure_shared_baseline("/p", None, 2, 60, baselines)
    assert len(calls) == 1 and calls[0][1] is None, calls
    assert got == {"rc": 0, "failures": []} and baselines[None] is got
    baselines = {None: {"rc": 0}}
    got = planning_mod._ensure_shared_baseline("/p", None, 2, 60, baselines)
    assert got == {"rc": 0} and len(calls) == 1, "已有快照不得再冷跑"
    got = planning_mod._ensure_shared_baseline("/p", "res://tests/**", 2,
                                               60, {})
    assert got is None and len(calls) == 1, \
        "scoped glob 缺失不在此车道冷跑（逐文件基线自跑）"
    got = planning_mod._ensure_shared_baseline("/p", None, 1, 60, {})
    assert got is None and len(calls) == 1, \
        "串行不需要父层共享快照，不得冷跑"


def test_red_feature_keys_maps_failing_tests_to_feature_keys():
    """HIGH-N1 修复面直测（`increment_runner._red_feature_keys`，此前仅经
    真实腿间接覆盖）：failing_tests（编译 test 名）经 identities 归属回
    feature key；空失败集 → 空集；未知失败名忽略；同名先到先得
    (setdefault)。"""
    from godot_qa_toolkit.measurement.increment_runner import \
        _red_feature_keys

    identities = {
        "feat_a": [{"test_name": "t1"}, {"test_name": "t2"}],
        "feat_b": [{"test_name": "t3"}],
    }
    assert _red_feature_keys([], identities, [
        {"failing_tests": ["t1", "t3"]}]) == {"feat_a", "feat_b"}
    assert _red_feature_keys([], identities, []) == set()
    assert _red_feature_keys([], identities,
                            [{"failing_tests": []}]) == set()
    assert _red_feature_keys([], identities, [
        {"failing_tests": ["ghost"]}]) == set()
    assert _red_feature_keys([], identities, [
        {"failing_tests": None}, {"failing_tests": ["t2"]}]) == {"feat_a"}
    dup = {"k1": [{"test_name": "t"}], "k2": [{"test_name": "t"}]}
    assert _red_feature_keys([], dup, [{"failing_tests": ["t"]}]) == {"k1"}
    assert _red_feature_keys([], identities, None) == set()


def test_ld1_prod_new_filtered_by_universe(monkeypatch):
    """L-D①（C3-R32 范围外改动）常驻钉：`_filter_prod_new_by_universe`
    把宇宙外目标剔出 prod_new（不触发全量重建，选面门以
    target_not_in_map_universe 形态命中）；宇宙内成员原样保留；
    universe 探测失败（ScopeError）→ 不过滤（现状语义）。"""
    import godot_qa_toolkit.measurement.classify as classify_mod
    from godot_qa_toolkit.measurement.increment import \
        _filter_prod_new_by_universe

    monkeypatch.setattr(classify_mod, "gd_universe",
                        lambda root: ["res://in.gd"])
    classes = {"prod_new": ["in.gd", "out.gd"]}
    _filter_prod_new_by_universe(Path("/p"), classes)
    assert classes["prod_new"] == ["in.gd"], classes

    def scope_error(root):
        raise classify_mod.ScopeError("no scope")

    monkeypatch.setattr(classify_mod, "gd_universe", scope_error)
    classes = {"prod_new": ["in.gd", "out.gd"]}
    _filter_prod_new_by_universe(Path("/p"), classes)
    assert classes["prod_new"] == ["in.gd", "out.gd"], classes


def test_ld2_missing_stored_hash_masks_toolchain_drift(tmp_path,
                                                       monkeypatch):
    """L-D②（C3-R32 范围外改动）常驻钉：存储 `report_recipe_hash` 缺席/
    空串 → 工具链漂移探测跳过（QA-R9 实测掩蔽形态，现状钉）。红锚对照：
    存储非空且现算不同 → 具名漂移因素（两侧咬合，防「探测整段被删」的
    假绿）。"""
    import godot_qa_toolkit.mutation.truth_select as ts
    from godot_qa_toolkit.attrmap.map_contract import \
        _report_hash_drift_reason

    proj = _make_project(tmp_path)
    monkeypatch.setattr(ams, "_current_report_recipe_hash",
                        lambda root: "drifted0123456789")

    doc = _fresh_doc(proj)
    del doc["report_recipe_hash"]
    assert _report_hash_drift_reason(str(proj), doc) is None, \
        "存储哈希缺席必须跳过漂移探测（掩蔽形态现状）"

    doc["report_recipe_hash"] = ""
    assert _report_hash_drift_reason(str(proj), doc) is None, \
        "空串存储同样跳过（isinstance 门）"

    doc["report_recipe_hash"] = "storedabcdef012345"
    reason = _report_hash_drift_reason(str(proj), doc)
    assert reason is not None and "stored" in reason and "drifted" in reason, \
        reason


def test_ld2_status_fresh_when_stored_hash_absent(tmp_path, monkeypatch):
    """L-D② 端到端面：存储哈希缺席 + 现算哈希必然不同 → `status` 仍判
    fresh（QA-R9 真机实测的掩蔽形态在 status 级成立）。"""
    import godot_qa_toolkit.mutation.truth_select as ts
    from godot_qa_toolkit.attrmap.map_contract import status

    proj = _make_project(tmp_path)
    doc = _fresh_doc(proj)
    del doc["report_recipe_hash"]
    _write_map(proj, doc)
    monkeypatch.setattr(ams, "_current_report_recipe_hash",
                        lambda root: "drifted0123456789")
    st = status(str(proj), [])
    assert st.get("fresh") is True, st
    factors = [f for f in (st.get("factors") or [])
               if "report_recipe_hash" in str(f)]
    assert factors == [], factors


def test_ld2_status_full_when_stored_hash_drifts(tmp_path, monkeypatch):
    """L-D② 红锚（端到端对照侧）：存储非空且现算不同 → `status` 判不新鲜
    并带 report_recipe_hash 因素（探测链没被整段删掉的证明）。"""
    import godot_qa_toolkit.mutation.truth_select as ts
    from godot_qa_toolkit.attrmap.map_contract import status

    proj = _make_project(tmp_path)
    doc = _fresh_doc(proj)
    doc["report_recipe_hash"] = "storedabcdef012345"
    _write_map(proj, doc)
    monkeypatch.setattr(ams, "_current_report_recipe_hash",
                        lambda root: "drifted0123456789")
    st = status(str(proj), [])
    assert st.get("fresh") is not True, st
    blob = json.dumps(st, ensure_ascii=False)
    assert "report_recipe_hash" in blob, blob


def test_laa_feature_comparison_green_requires_executed_record(
        tmp_path, monkeypatch):
    """L-AA 常驻钉（feature 腿对照侧）：对照判绿必须有该 feature 的执行
    证据——`executions` 里 rc==0 的记录；green ⊆ executed-rc0。双 key 面：
    rc=0 与 rc=1+可解析失败对各一格，判错路（无条件判绿 / 无执行记录判绿）
    本测即红。"""
    from tests.unit.test_spec059_final_review_fr_see1659 import (
        _FakeGutResult,
        _cmp_project,
    )

    import godot_qa_toolkit.measurement.arms as arms_mod
    import godot_qa_toolkit.measurement.orchestrator as orch

    proj = _cmp_project(tmp_path)
    feats = proj / "addons" / "gqt_gherkin" / "features"
    src = (feats / "cmp.feature").read_text(encoding="utf-8")
    (feats / "cmp_ok.feature").write_text(src, encoding="utf-8")
    (feats / "cmp_red.feature").write_text(src, encoding="utf-8")
    calls = {"n": 0}

    def fake_gut(*a, **k):
        calls["n"] += 1
        if calls["n"] == 1:
            return _FakeGutResult(0), None
        res = _FakeGutResult(1)
        res.stdout = ("res://gherkin/generated/cmp_red/test_cmp.gd\n"
                      "- test_s\n[Failed] (took 0.01s)\n")
        return res, None

    monkeypatch.setattr(orch, "_run_one_gut", fake_gut)
    verdict = arms_mod._gherkin_uninstrumented_comparison(
        proj, ["cmp_ok", "cmp_red"], 60)
    executed_rc0 = {e["key"] for e in verdict["executions"]
                    if e.get("rc") == 0}
    assert verdict["green"] == {"cmp_ok"}, verdict
    assert verdict["red"] == {"cmp_red"}, verdict
    assert verdict["green"] <= executed_rc0, \
        f"判绿必须有 rc==0 执行记录: green={verdict['green']} " \
        f"executed={executed_rc0}"
    all_keys = {e["key"] for e in verdict["executions"]}
    assert {"cmp_ok", "cmp_red"} <= all_keys, verdict
