"""§SPEC-059（SEE-1659 Final Review 退回项 FR-1 ~ FR-7）常驻测试。

每条判据在起点 `c39caf3` 上先红、交付头绿；修法从根因（决策 24），
不加防线（决策 9 默认行为不变）。夹具沿用 `map_contract_fixtures`
（决策 19：身份/指纹由真实产物派生）。
"""


from __future__ import annotations

import json
import tempfile
from pathlib import Path

from tests.unit.map_contract_fixtures import _make_project
import godot_qa_toolkit.gutexec.cold as _gqt_cold
from tests.support.gut_leg_fake import wrap_gut_fake as _wrap_gut_fake


def _cmp_project(tmp_path: Path) -> Path:
    """带单根 feature 的最小项目：对照函数走真实编译/重放/清理阶梯
    （compile_preflight 零 Godot；重放要求 GUT runner 入口在场）。"""
    proj = _make_project(tmp_path)
    gut = proj / "addons" / "gut"
    gut.mkdir(parents=True, exist_ok=True)
    (gut / "gut_cmdln.gd").write_text("# stub\n", encoding="utf-8")
    feat = proj / "addons" / "gqt_gherkin" / "features" / "cmp.feature"
    feat.write_text(
        "Feature: C\n  Scenario: s\n    Then hp is 1\n", encoding="utf-8")
    return proj


class _FakeGutResult:
    """`_run_one_gut` 替身的最小返回形态（对照函数本身不打桩）。"""

    def __init__(self, returncode: int, stdout: str = "pass [passed]\n",
                 stderr: str = "") -> None:
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


def _stub_gut(monkeypatch, returncode: int, stdout: str = "pass [passed]\n",
              stderr: str = "", obs: list | None = None) -> None:
    import godot_qa_toolkit.measurement.shadowio as shadowio

    def _fake_gut(*a, **k):
        if obs is not None:
            env = k.get("env") or {}
            xdg = env.get("XDG_DATA_HOME")
            argv = a[1] if len(a) > 1 else (k.get("gut_args") or [])
            obs.append({
                "xdg_key_present": "XDG_DATA_HOME" in env,
                "xdg_isdir": bool(xdg and Path(str(xdg)).is_dir()),
                "xdg_prefix_ok": bool(
                    xdg and Path(str(xdg)).name.startswith("gqt-gh-cmp-")),
                "argv": [str(x) for x in argv],
            })
        return _FakeGutResult(returncode, stdout, stderr), None

    monkeypatch.setattr(shadowio, "_run_one_gut", _fake_gut)


def _run_comparison(proj: Path, monkeypatch, returncode: int = 0,
                    keys=("cmp",), stdout: str = "pass [passed]\n",
                    stderr: str = "", obs: list | None = None) -> dict:
    from godot_qa_toolkit.measurement.arms import \
        _gherkin_uninstrumented_comparison

    _stub_gut(monkeypatch, returncode, stdout=stdout, stderr=stderr, obs=obs)
    return _gherkin_uninstrumented_comparison(proj, list(keys), 60)


def _suite_leftovers(proj: Path) -> list[str]:
    gen = proj / "gherkin" / "generated"
    if not gen.is_dir():
        return []
    return sorted(p.name for p in gen.glob(".gqt-run-*"))


def test_fr1_comparison_green_leaves_zero_suite_dir(tmp_path, monkeypatch):
    """§SPEC-059a（FR-1）：不插桩对照（对照绿路径）结束后项目内零
    `.gqt-run-*` 残留——私有 suite 目录必须带所有权标记创建
    （`create_suite_dir`），否则 `cleanup_suite_dir` 判「调用方持有」
    永不删除。"""
    proj = _cmp_project(tmp_path)
    verdict = _run_comparison(proj, monkeypatch, returncode=0)
    assert verdict["green"] == {"cmp"}, verdict
    leftovers = _suite_leftovers(proj)
    assert leftovers == [], f"对照结束后必须零 .gqt-run-* 残留: {leftovers}"

    import tempfile as _tf
    import shutil as _sh
    import pytest as _pytest
    from pathlib import Path as _Path
    _hwork = _Path(_tf.mkdtemp(prefix='h_cmp_'))
    _mp_local = _pytest.MonkeyPatch()
    try:
        obs_a = []
        proj_a = _cmp_project(_hwork / 'ca')
        v_a = _run_comparison(proj_a, _mp_local, returncode=0, obs=obs_a)
        assert len(v_a['executions']) == 1, v_a['executions']
        assert v_a['executions'][0]['key'] == 'cmp', v_a['executions']
        assert v_a['executions'][0]['rc'] == 0, v_a['executions']
        assert len(obs_a) == 1, obs_a
        assert obs_a[0]['xdg_key_present'] is True, obs_a
        assert obs_a[0]['xdg_isdir'] is True, obs_a
        assert obs_a[0]['xdg_prefix_ok'] is True, obs_a
        toks = [a.split('.gqt-run-cmp-')[1].split('/')[0] for a in obs_a[0]['argv'] if '.gqt-run-cmp-' in a]
        assert [len(t) for t in toks] == [12], toks
        proj_b1 = _cmp_project(_hwork / 'cb1')
        red_out_1 = 'res://tests/unit/test_x.gd\n* test_a\n[Failed] test_a\nRun Summary\n'
        v_b1 = _run_comparison(proj_b1, _mp_local, returncode=1, stdout=red_out_1, stderr='')
        assert sorted(v_b1['red']) == ['cmp'], v_b1
        assert v_b1['no_evidence'] == set(), v_b1
        proj_b2 = _cmp_project(_hwork / 'cb2')
        red_out_2 = 'res://tests/unit/test_x.gd\n* test_a\n[Failed] test_a\nRun Summary\n'
        v_b2 = _run_comparison(proj_b2, _mp_local, returncode=1, stdout='plain non-pair line\n', stderr=red_out_2)
        assert sorted(v_b2['red']) == ['cmp'], v_b2
        assert v_b2['no_evidence'] == set(), v_b2
        proj_pre = _cmp_project(_hwork / 'cpre')
        (proj_pre / 'addons' / 'gqt_gherkin' / 'schema.json').write_text('{"schema": "gqt-gherkin-addon/999", "requires_gqt": "0.0.1"}', encoding='utf-8')
        v_pre = _run_comparison(proj_pre, _mp_local, returncode=0)
        assert v_pre['no_evidence'] == {'cmp'}, v_pre
        assert v_pre['executions'][0]['error'].startswith('preflight:'), v_pre['executions']
    finally:
        _mp_local.undo()
        _sh.rmtree(_hwork, ignore_errors=True)


def test_fr1_comparison_compile_failure_leaves_zero_suite_dir(
        tmp_path, monkeypatch):
    """§SPEC-059a（FR-1）失败路径：对照编译失败（不可解析 feature →
    SuiteError → 全员 no_evidence）同样零残留（finally 清理阶梯必须
    生效）。"""
    proj = _cmp_project(tmp_path)
    (proj / "addons" / "gqt_gherkin" / "features" / "cmp.feature").write_text(
        "Then hp is 1\n", encoding="utf-8")
    _stub_gut(monkeypatch, 0)
    from godot_qa_toolkit.measurement.arms import \
        _gherkin_uninstrumented_comparison

    verdict = _gherkin_uninstrumented_comparison(proj, ["cmp"], 60)
    assert verdict["no_evidence"] == {"cmp"}, verdict
    leftovers = _suite_leftovers(proj)
    assert leftovers == [], f"失败路径同样必须零残留: {leftovers}"

    assert len(verdict['executions']) == 1, verdict['executions']
    assert verdict['executions'][0]['key'] == 'cmp', verdict['executions']
    assert verdict['executions'][0]['rc'] is None, verdict['executions']
    assert isinstance(verdict['executions'][0]['error'], str), verdict['executions']


def test_fr2_comparison_xdg_tempdir_removed(tmp_path, monkeypatch):
    """§SPEC-059b（FR-2）：对照用的每 key XDG 临时目录（`gqt-gh-cmp-*`）
    用后即删（§SPEC-051 删除阶梯与两臂同款）——此前每个红 feature 每次
    对照在系统临时目录泄漏一个。本测不打桩对照函数本身。"""
    import shutil

    proj = _cmp_project(tmp_path)
    # 本测自含：先清掉历史泄漏（同前缀只可能是本函数创建的），排除跨
    # run 残留制造假红
    tmp = Path(tempfile.gettempdir())
    for p in tmp.glob("gqt-gh-cmp-*"):
        shutil.rmtree(p, ignore_errors=True)
    verdict = _run_comparison(proj, monkeypatch, returncode=0)
    assert verdict["green"] == {"cmp"}, verdict
    left = sorted(p.name for p in tmp.glob("gqt-gh-cmp-*"))
    assert left == [], f"对照 XDG 临时目录必须用后即删: {left}"


def test_fr3_default_entry_renewal_after_target_check(tmp_path, monkeypatch,
                                                      capsys):
    """§SPEC-059c（FR-3）：经默认入口（cli.main）触发——写错的单文件
    目标必须先于任何地图续新被具名拒绝（refresh 零调用），直接报
    target not found。SEE-1667 SCAN-18 后该校验在 plan 门之前，钉保持
    经生产入口驱动（复核返工目标5：恢复直接钉——续新 spy 若被触达即
    本判据红）。"""
    import godot_qa_toolkit.cli as cli_mod
    import godot_qa_toolkit.attrmap.map_contract as mc

    proj = _make_project(tmp_path)
    calls: list = []

    def spy_refresh(root, files, timeout_s=600):
        calls.append((root, tuple(files)))
        raise mc.MapContractError(
            "renewal probe: must not run before target check")

    monkeypatch.setattr(mc, "refresh", spy_refresh)
    monkeypatch.setenv("GQT_MUTATION_BASELINE_SOURCE", "map")
    monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
    rc = cli_mod.main(["mutation", str(proj / "nope.gd"),
                       "--project-root", str(proj),
                       "--budget", "5", "--timeout", "60"])
    assert calls == [], \
        f"默认入口写错目标不得触发地图续新（refresh 调用 {len(calls)} 次）"
    out = capsys.readouterr().out
    assert "target not found" in out, out
    payload = json.loads(out)
    assert payload["ok"] is False
    assert rc != 0


class _SerialPool:
    def __init__(self, max_workers=None):
        self.max_workers = max_workers

    def map(self, fn, iterable):
        return [fn(x) for x in iterable]

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _map_project_with_sites(tmp_path):
    """带可变异位点与红判定行的地图项目（身份取自真实产物的夹具工厂，
    决策 19）：prod.gd 有变异位点、tests_face 命中 test_a.gd、判定表
    记一行红——full-face 基线红集合的生效判据用。"""
    from tests.unit.map_contract_fixtures import (
        _fresh_doc,
        _make_project,
        _write_map,
    )

    proj = _make_project(tmp_path)
    (proj / "prod.gd").write_text(
        "func f(a):\n\tif a:\n\t\treturn a\n\treturn 0\n", encoding="utf-8")
    doc = _fresh_doc(proj)
    doc["test_verdicts"] = {
        "res://tests/unit/test_a.gd::test_a": {"verdict": "red"}}
    _write_map(proj, doc)
    return proj


def test_fr4_select_full_map_source_no_cold_baseline(tmp_path, monkeypatch):
    """§SPEC-059d（FR-4）：`--select full` 地图源 + 并行度 > 1 → 零次
    冷跑未插桩全脸基线（`_run_baseline_snapshot` 零调用），且基线红
    集合照常生效（`_BASELINE_RED_MAP` 收到地图红行）。此前基线快照以
    目标路径当键、目标路径又当红集过滤前缀——消费方按 None 取不到 →
    冷跑一次，红集还被滤空。"""
    import godot_qa_toolkit.mutation.executor as executor
    import godot_qa_toolkit.mutation.runner as runner_mod

    proj = _map_project_with_sites(tmp_path)
    monkeypatch.setenv("GQT_MUTATION_BASELINE_SOURCE", "map")
    monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
    cold_calls: list = []

    def spy_cold(root, g, t):
        cold_calls.append((root, g))
        return {"rc": 0, "tail": "", "elapsed": 1.0}

    monkeypatch.setattr(executor, "_run_baseline_snapshot", spy_cold)
    monkeypatch.setattr(executor, "prewarm_import", lambda root: None)
    monkeypatch.setattr(_gqt_cold, "run_once",
                        _wrap_gut_fake(lambda root, timeout_s=60, tests_glob=None:
                        (0, "pass [passed]")))
    monkeypatch.setattr(runner_mod, "_BASELINE_RED_MAP", set())
    d = executor.run_mutation_files(
        [str(proj / "prod.gd")], str(proj), budget=50, timeout_s=30,
        tests_glob=None, jobs=2, select_mode="full")
    assert cold_calls == [], \
        f"full-face 地图源不得冷跑未插桩全脸基线: {cold_calls}"
    assert d.get("ok") is not None, d
    red_map = runner_mod._BASELINE_RED_MAP
    assert ("res://tests/unit/test_a.gd", "test_a") in red_map, \
        f"基线红集合必须照常生效: {sorted(red_map)}"


# ───────────────── FR-5 / FR-6 共用：feature 臂基线夹具 ─────────────────

MAP_REL = ".qa-cache/attribution-map.json"
_GH_KEYS = ("demo", "demo2")
_GH_IDS = ("gherkin://feature/demo::t1", "gherkin://feature/demo2::t2")


def _gherkin_baseline_project(tmp_path):
    """真实产物形态夹具（`map_contract_fixtures` 派生，决策 19）：feature
    臂 valid、两个 feature 的 gherkin 身份在判定表（基线绿）。"""
    from tests.unit.map_contract_fixtures import (
        _fresh_doc,
        _make_project,
        _write_map,
    )

    proj = _make_project(tmp_path)
    doc = _fresh_doc(proj)
    i1, i2 = _GH_IDS
    doc["arms"]["gherkin"] = {
        "feature_to_lines": {"demo": {"prod.gd": [7]},
                             "demo2": {"prod.gd": [7]}},
        "test_to_lines": {i1: {"prod.gd": [7]}, i2: {"prod.gd": [7]}},
        "pairs": 2}
    doc.setdefault("arms_state", {})["gherkin"] = {
        "state": "valid", "invalid_reason": None, "invalid_evidence": None,
        "partial": False, "excluded_tests": [], "bundles": 1, "pairs": 2,
        "probes_fired": 5, "vacuous": False}
    doc.setdefault("test_verdicts", {})[i1] = {"verdict": "green"}
    doc["test_verdicts"][i2] = {"verdict": "green"}
    (proj / "addons" / "gqt_gherkin" / "features" / "demo.feature") \
        .write_text("Feature: D\n  Scenario: s1\n    Then hp is 1\n",
                    encoding="utf-8")
    (proj / "addons" / "gqt_gherkin" / "features" / "demo2.feature") \
        .write_text("Feature: D2\n  Scenario: s2\n    Then hp is 1\n",
                    encoding="utf-8")
    _write_map(proj, doc)
    return proj, doc


def _increment_classes(**over):
    out = {k: [] for k in (
        "test_changed", "test_new", "test_removed", "prod_changed",
        "prod_new", "prod_removed", "content_changed", "content_new",
        "content_removed", "feature_changed", "feature_new",
        "feature_removed", "untracked_removed", "unknown")}
    out.update(over)
    return out


def _plan_rerun_features(gut_rerun, dropped):
    from godot_qa_toolkit.map_plan import (
        ArmPlan,
        PlanInputs,
        RefreshPlan,
    )

    return RefreshPlan(
        gut=ArmPlan("increment", rerun=tuple(gut_rerun)),
        feature=ArmPlan("rerun", rerun=tuple(dropped)),
        inputs=PlanInputs(gut_rerun=tuple(gut_rerun),
                          classes=_increment_classes(
                              feature_changed=list(dropped)),
                          since_full=0,
                          feature_rerun=tuple(dropped)))


def _plan_clean_all_features(gut_rerun, dropped):
    from godot_qa_toolkit.map_plan import (
        ArmPlan,
        PlanInputs,
        RefreshPlan,
    )

    return RefreshPlan(
        gut=ArmPlan("increment", rerun=tuple(gut_rerun)),
        feature=ArmPlan("clean"),
        inputs=PlanInputs(gut_rerun=tuple(gut_rerun),
                          classes=_increment_classes(
                              feature_removed=list(dropped)),
                          since_full=0,
                          feature_dropped=tuple(dropped)))


def _run_locked_increment(proj, doc, *, plan_factory, gut_arm="ok",
                          dropped_features=()):
    """经 `run_attribution_increment` 主流程执行一轮增量（GUT 臂替身注入；
    `gut_arm="fail"` 时 gherkin 腿真身走 `_gherkin_leg_run` 的具名失败
    路径），产物从 out_path 读回。"""
    import godot_qa_toolkit.measurement.increment as inc
    import godot_qa_toolkit.measurement.increment_runner as irr
    from godot_qa_toolkit.gherkin.run import GherkinRunError

    baseline_path = proj / "baseline.json"
    payload = json.loads(json.dumps(doc))
    gut = payload.setdefault("arms", {}).setdefault("gut_full", {})
    gut.setdefault("test_to_files", {})
    gut.setdefault("test_to_functions", {})
    gut.setdefault("script_to_functions", {})
    baseline_path.write_text(json.dumps(payload), encoding="utf-8")
    out_path = proj / "renewed.json"

    def fake_gut_arm(root, target_files, recipe, rerun, timeout_s, causal):
        return 0.0, {k: {} for k in (
            "test_to_files", "test_to_functions", "script_to_files",
            "script_to_functions", "test_to_lines", "script_to_lines")}, \
            [], {}

    orig_arm = inc._run_increment_arm
    orig_leg = irr.run_gherkin_increment_leg
    inc._run_increment_arm = fake_gut_arm
    if gut_arm == "fail":
        def red_leg(*_a, **_k):
            raise GherkinRunError("gherkin leg probe failure (FR-5)")
        irr.run_gherkin_increment_leg = red_leg
    else:
        irr.run_gherkin_increment_leg = orig_leg
    try:
        inc.run_attribution_increment(
            str(proj), [str(proj / "prod.gd")],
            {"recipe_hash": payload["report_recipe_hash"]}, baseline_path,
            [], out_path, timeout_s=60,
            plan=plan_factory(gut_rerun=("test_a.gd",),
                              dropped=dropped_features))
    finally:
        inc._run_increment_arm = orig_arm
        irr.run_gherkin_increment_leg = orig_leg
    assert out_path.is_file(), "增量产物必须落盘"
    return json.loads(out_path.read_text(encoding="utf-8"))


def test_fr5_failed_feature_leg_ledger_keeps_planned_keys(tmp_path):
    """§SPEC-059e（FR-5）：feature 增量腿失败的那一轮，落盘台账仍记
    计划的重跑键（`gherkin_rerun_features`）——此前早退分支未并键，
    C-11 只在辅助函数返回值上成立，产物里是 `[]`。经
    `run_attribution_increment` 主流程断言落盘台账。"""
    proj, doc = _gherkin_baseline_project(tmp_path)
    artifact = _run_locked_increment(
        proj, doc,
        plan_factory=_plan_rerun_features,
        gut_arm="fail",
        dropped_features=_GH_KEYS)
    ledger = artifact.get("increment") or {}
    assert ledger.get("gherkin_rerun_features") == sorted(_GH_KEYS), ledger
    assert ledger.get("gherkin_dropped_features") == [], ledger


def test_fr6_all_features_deleted_leaves_no_ghost_arm(tmp_path):
    """§SPEC-059f（FR-6）：一次删光全部 feature 后，产物不残留这些
    feature 的臂事实——合并结果为空 ≠ 基线无臂，不得回落继承基线臂
    （幽灵臂：判定表已删、arms.gherkin 还是旧事实、status 仍报新鲜）。
    目标形态：决策表 R9「仅删除」格（删除键移除、0 行、状态保持原状）；
    表内无「盘上零 feature」专格——与全量路径同场景（盘上零 feature →
    arms.gherkin 键不出场，X56 不凭空造臂）一致。"""
    proj, doc = _gherkin_baseline_project(tmp_path)
    for k in _GH_KEYS:
        (proj / "addons" / "gqt_gherkin" / "features" / f"{k}.feature") \
            .unlink()
    artifact = _run_locked_increment(
        proj, doc,
        plan_factory=_plan_clean_all_features,
        gut_arm="ok",
        dropped_features=_GH_KEYS)
    assert artifact["arms"].get("gherkin") is None, \
        "全删后 arms.gherkin 键必须不出场（幽灵臂）"
    for ident in _GH_IDS:
        assert ident not in (artifact.get("test_verdicts") or {}), \
            f"已删 feature 的判定行必须剔除: {ident}"
    state = (artifact.get("arms_state") or {}).get("gherkin") or {}
    assert state.get("state") == "valid", \
        f"R9：状态保持原状（基线 valid），实际 {state}"
