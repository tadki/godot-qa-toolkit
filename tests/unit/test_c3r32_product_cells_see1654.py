"""SEE-1654 C3-R32（决策表定稿 §3.1 步①）：红锚测试——行为面「修正现
head」格在 `85f5924` 上为红、最终 head 全绿（步②③实现）。

覆盖（决策表 §5 行为变化清单 + §2.2 B 表）：

- C-2：缺 `feature_sha256` 键 × 其它强制因素（校准到期 / 新增生产文件）
  → 两臂全量（85f5924：臂级先手压掉一切 / 新文件零测量）
- C-8：校准到期 × feature 重跑面超限 → 两臂全量（85f5924：feature 上限
  在 `_fallback_reason` 早退链先手返回 → 臂级、校准被跳过）
- C-3：腿失败 → `arms_state.gherkin` 9 键（§2.4 invalid 档逐键定值）
- C-4：腿失败族补 `MeasurementError`
- C-6/I7：增量管线视图构造先于 `os.replace`——失败路径旧图字节不变
- C-7：臂级全量的校准计数 +1（O-7）
- C-11：腿失败轮台账记计划键（`gherkin_rerun_features` 非空）
- C-14：不可定位变更 → 台账 `increment.reason` 具名（summary.reason 源）
- C-15/I9：不可继承/无臂基线 × 仅删除 → feature_removed 分类（分类键集
  = `arms.gherkin` 键 ∪ `feature_sha256` 键），不再判不可定位变更
- C-16/I8：臂级全量 = 整臂替换——幽灵键（基线有盘上无）剔除、缺键路径
  补记 `gherkin_dropped_features`（O-8）
- C-17/X56：无臂基线 × GUT 单侧漂移 → `arms.gherkin` 不出场（不凭空造
  invalid 臂——显式钉住）
- A-20/R10：违例形态（invalid 却有边，§SPEC-015）→ feature 域臂级
  （85f5924：两臂全量）

夹具（决策 19）：身份字符串取真实编译命名函数派生
（`gherkin_verdict_fixtures`）；地图文档复用 test_c3r19 的真实形态工厂。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest


# ---------------------------------------------------------------------------
# 夹具（真实形态：test_c3r19 工厂 + 真实编译命名派生身份）
# ---------------------------------------------------------------------------

def _make_project(tmp_path: Path) -> Path:
    import sys as _sys

    _sys.path.insert(0, str(Path(__file__).parent))
    from test_c3r19_map_contract_fixes_see1645 import _make_project

    return _make_project(tmp_path)


def _fresh_doc(proj: Path) -> dict:
    import sys as _sys

    _sys.path.insert(0, str(Path(__file__).parent))
    from test_c3r19_map_contract_fixes_see1645 import _fresh_doc

    return _fresh_doc(proj)


def _write_map(proj: Path, doc: dict) -> Path:
    import sys as _sys

    _sys.path.insert(0, str(Path(__file__).parent))
    from test_c3r19_map_contract_fixes_see1645 import _write_map

    return _write_map(proj, doc)


def _gh_ident() -> str:
    """真实形态 gherkin 身份（第二段 = 编译命名函数派生；feature 段 =
    demo，与夹具 feature 键一致）。"""
    import sys as _sys

    _sys.path.insert(0, str(Path(__file__).parent))
    from gherkin_verdict_fixtures import _test_name

    return f"gherkin://feature/demo::{_test_name('50×50 最坏混合布局单秒稳态求解 p95 预算')}"


def _gh_arm(keys: "list[str]") -> dict:
    """真实形态 feature 臂行事实：feature 键与身份第一段一致，身份第二
    段 = 真实编译命名函数派生（决策 19）。"""
    import sys as _sys

    _sys.path.insert(0, str(Path(__file__).parent))
    from gherkin_verdict_fixtures import _test_name

    test_name = _test_name("50×50 最坏混合布局单秒稳态求解 p95 预算")
    return {
        "feature_to_lines": {k: {"prod.gd": [7]} for k in keys},
        "test_to_lines": {f"gherkin://feature/{k}::{test_name}":
                          {"prod.gd": [7]} for k in keys},
        "pairs": len(keys),
    }


def _arm_reason(kwargs: dict) -> "str | None":
    """腿调用 kwarg 的原因提取（85f5924 形态 `gherkin_arm_full_reason` /
    计划形态 `plan`——两种形参面下同一断言成立）。"""
    plan = kwargs.get("plan")
    if plan is not None:
        return getattr(getattr(plan, "feature", None), "reason", None)
    return kwargs.get("gherkin_arm_full_reason")


def _plan_of(kwargs: "dict | None"):
    return (kwargs or {}).get("plan")


def _strip_gherkin_arm(doc: dict) -> dict:
    """从文档剥离 feature 臂（无臂基线形态：arms.gherkin 与
    arms_state.gherkin 均不出场）。"""
    out = {**doc, "arms": {k: v for k, v in (doc.get("arms") or {}).items()
                           if k != "gherkin"},
           "arms_state": {k: v for k, v in
                          (doc.get("arms_state") or {}).items()
                          if k != "gherkin"}}
    return out


class _LadderRecorder:
    """续新阶梯执行器记录器：替换 `_prepare_full_rebuild` /
    `_prepare_increment_renewal`，记录动作与形参（无 Godot）。"""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import godot_qa_toolkit.mutation.verdict_source as vs

        self.full = 0
        self.inc = 0
        self.inc_kwargs: dict = {}
        rec = self

        def fake_full(root, files_, path, timeout_s):
            rec.full += 1

        def fake_inc(doc_, root, path, changed, timeout_s, **kw):
            rec.inc += 1
            rec.inc_kwargs = dict(kw)

        monkeypatch.setattr(vs, "_prepare_full_rebuild", fake_full)
        monkeypatch.setattr(vs, "_prepare_increment_renewal", fake_inc)

    def run(self, proj: Path, doc: dict,
            files: "list[str]" = ["prod.gd"]) -> None:
        import godot_qa_toolkit.mutation.map_contract as mc
        from godot_qa_toolkit.mutation.verdict_source import (
            _prepare_drift_state,
        )

        changed, drift, _ok = _prepare_drift_state(doc, str(proj), files)
        mc._renewal_ladder(doc, str(proj), str(
            proj / ".qa-cache" / "attribution-map.json"), files, changed,
            drift, timeout_s=60)


def _run_increment_via_ladder(monkeypatch, proj: Path, baseline: dict,
                              files: "list[str]" = ["prod.gd"],
                              fake_gherkin_leg: "bool" = True) -> dict:
    """经续新阶梯驱动增量管线（真实 prepare 入口、GUT 臂与 gherkin 腿
    替换为真实形态假腿，无 Godot），返回落盘产物。"""
    import godot_qa_toolkit.measurement.increment as inc
    import godot_qa_toolkit.measurement.increment_runner as irr
    import godot_qa_toolkit.mutation.map_contract as mc
    from godot_qa_toolkit.mutation.verdict_source import _prepare_drift_state

    # load_baseline 的入口守恒要求 gut_full 臂携带 file 边键（真实产物
    # 形态；test_c3r19 简化工厂缺省）
    baseline["arms"]["gut_full"].setdefault("test_to_files", {})
    map_file = _write_map(proj, baseline)

    def fake_gut_arm(*_a, **_k):
        return 0.0, {}, [], {}

    def fake_gh_leg(*_a, **_k):
        ident = _gh_ident()
        return ({"feature_to_lines": {"demo": {"prod.gd": [7]}},
                 "test_to_lines": {ident: {"prod.gd": [7]}},
                 "pairs": 1}, [])

    monkeypatch.setattr(inc, "_run_increment_arm", fake_gut_arm)
    monkeypatch.setattr(irr, "run_gherkin_increment_leg", fake_gh_leg)
    changed, drift, _ok = _prepare_drift_state(baseline, str(proj), files)
    mc._renewal_ladder(baseline, str(proj), str(map_file), files, changed,
                       drift, timeout_s=60)
    return json.loads(map_file.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# C-2：缺键 × 其它强制因素 → 两臂全量（预言不变，动作修正）
# ---------------------------------------------------------------------------

def test_c2_missing_key_times_calibration_routes_two_arm_full(
        tmp_path, monkeypatch):
    """缺 `feature_sha256` 键 × 周期校准到期 → 两臂全量（85f5924：缺键
    臂级先手，校准被跳过且计数清零 → GUT 校准饿死 X5/X15）。内容回退
    全量经增量管线执行器（face=content），计划两臂均 full。"""
    proj = _make_project(tmp_path)
    doc = _fresh_doc(proj)
    doc.pop("feature_sha256", None)
    doc["increment"] = {"increments_since_full": 5}
    rec = _LadderRecorder(monkeypatch)
    rec.run(proj, doc)
    assert rec.full == 0, rec.__dict__
    assert rec.inc == 1, rec.__dict__
    plan = _plan_of(rec.inc_kwargs)
    assert plan.gut.action == "full" and plan.feature.action == "full", \
        plan
    assert plan.gut.reason == "calibration_due_fallback", plan


def test_c2_missing_key_times_new_prod_file_routes_two_arm_full(
        tmp_path, monkeypatch):
    """缺键 × 新增生产文件 → 两臂全量（85f5924：臂级腿——新文件不进
    GUT 重建面、零测量后假新鲜，X30/X46）。"""
    proj = _make_project(tmp_path)
    doc = _fresh_doc(proj)
    doc.pop("feature_sha256", None)
    (proj / "brand_new.gd").write_text("extends Node\n", encoding="utf-8")
    rec = _LadderRecorder(monkeypatch)
    rec.run(proj, doc)
    assert rec.full == 0, rec.__dict__
    assert rec.inc == 1, rec.__dict__
    plan = _plan_of(rec.inc_kwargs)
    assert plan.gut.action == "full" and plan.feature.action == "full", \
        plan
    assert plan.gut.reason == "new_prod_file_fallback", plan


def test_c2_missing_key_alone_still_arm_level(tmp_path, monkeypatch):
    """单因素取值不变：缺键单独在场 → 只重建 feature 臂（臂级），reason
    沿现值 `gherkin_face_missing_fingerprint_full`。"""
    proj = _make_project(tmp_path)
    doc = _fresh_doc(proj)
    doc.pop("feature_sha256", None)
    rec = _LadderRecorder(monkeypatch)
    rec.run(proj, doc)
    assert rec.inc == 1, rec.__dict__
    assert rec.full == 0, rec.__dict__
    assert _arm_reason(rec.inc_kwargs) == \
        "gherkin_face_missing_fingerprint_full", rec.inc_kwargs


# ---------------------------------------------------------------------------
# C-8：校准到期 × feature 超限 → 两臂全量（校准优先，决策 7/20）
# ---------------------------------------------------------------------------

def test_c8_calibration_beats_feature_overflow(tmp_path, monkeypatch):
    """校准到期 + feature 重跑面超比例上限 → 两臂全量、原因 = 校准
    （85f5924：feature 上限在 `_fallback_reason` 早退链先手返回 →
    臂级、校准被跳过）。"""
    proj = _make_project(tmp_path)
    doc = _fresh_doc(proj)
    doc["increment"] = {"increments_since_full": 5}
    feat = proj / "addons" / "gqt_gherkin" / "features" / "demo.feature"
    feat.write_text(feat.read_text(encoding="utf-8") + "\n# drift\n",
                    encoding="utf-8")
    rec = _LadderRecorder(monkeypatch)
    rec.run(proj, doc)
    assert rec.full == 0, rec.__dict__
    assert rec.inc == 1, rec.__dict__
    plan = _plan_of(rec.inc_kwargs)
    assert plan.gut.action == "full" and plan.feature.action == "full", \
        plan
    assert plan.gut.reason == "calibration_due_fallback", plan


def test_c8_single_feature_overflow_alone_still_arm_level(
        tmp_path, monkeypatch):
    """单因素取值不变：feature 超限单独在场 → 臂级（GUT 臂零进程）。"""
    proj = _make_project(tmp_path)
    doc = _fresh_doc(proj)
    feat = proj / "addons" / "gqt_gherkin" / "features" / "demo.feature"
    feat.write_text(feat.read_text(encoding="utf-8") + "\n# drift\n",
                    encoding="utf-8")
    rec = _LadderRecorder(monkeypatch)
    rec.run(proj, doc)
    assert rec.inc == 1, rec.__dict__
    assert rec.full == 0, rec.__dict__


# ---------------------------------------------------------------------------
# C-3：腿失败 → 9 键 invalid（§2.4 invalid 档逐键定值）
# ---------------------------------------------------------------------------

def test_c3_leg_failure_writes_nine_key_invalid_state():
    """腿失败 → `arms_state.gherkin` 9 键（85f5924：2 键）。"""
    from godot_qa_toolkit.measurement.increment import (
        _build_increment_artifact,
    )

    baseline = {
        "arms": {"gut_full": {}, "gherkin": _gh_arm(["demo"])},
        "arms_state": {"gut_full": {"state": "valid"},
                       "gherkin": {"state": "valid", "pairs": 1}},
        "test_verdicts": {},
        "report_recipe_hash": "h0",
        "recipe_hash_pristine": "p0",
        "recipe_buildable": True,
        "target_files": ["prod.gd"],
    }
    classes = {k: [] for k in ("prod_changed", "prod_new", "prod_removed",
                               "test_changed", "test_new", "test_removed",
                               "feature_changed", "feature_new",
                               "feature_removed", "unknown")}
    artifact = _build_increment_artifact(
        baseline, {}, {"recipe_hash": "h0", "gherkin_face":
                       {"feature_sha256": {"demo": "cur"}}},
        Path("."), classes, [], {"rerun": set(), "dropped": set(),
                                 "gherkin_rerun": ["demo"],
                                 "gherkin_dropped": [], "sources": {}},
        0, 1.0, [], merged_gherkin=None, gh_exec_s=0.0, gh_executions=[],
        merged_verdicts={}, gherkin_arm_invalid_reason="feature arm "
        "rebuild failed: V2 red")
    state = (artifact.get("arms_state") or {}).get("gherkin") or {}
    expected = {
        "state": "invalid",
        "invalid_reason": "feature arm rebuild failed: V2 red",
        "invalid_evidence": None,
        "partial": False,
        "excluded_tests": [],
        "bundles": 0,
        "pairs": 0,
        "probes_fired": 0,
        "vacuous": False,
    }
    assert state == expected, state


# ---------------------------------------------------------------------------
# C-4：腿失败族补 MeasurementError
# ---------------------------------------------------------------------------

def test_c4_measurement_error_in_leg_failure_family(tmp_path, monkeypatch):
    """`MeasurementError`（全量 `run_gherkin_flow` 同族）从腿逸出 → 记
    臂 invalid 具名原因，不向外抛（85f5924：不在族内 → 原样抛出）。"""
    import godot_qa_toolkit.measurement.increment as inc
    import godot_qa_toolkit.measurement.increment_runner as irr
    from godot_qa_toolkit.measurement.backup import MeasurementError

    def red_leg(*_a, **_k):
        raise MeasurementError("measurement exploded mid-leg")

    monkeypatch.setattr(irr, "run_gherkin_increment_leg", red_leg)
    fresh, execs, gh_s, arm_invalid = inc._gherkin_leg_run(
        Path(tmp_path), {"demo"}, {}, {}, False, 60)
    assert fresh is None and execs == [] and gh_s == 0.0
    assert arm_invalid and "MeasurementError" in arm_invalid, arm_invalid


# ---------------------------------------------------------------------------
# C-6/I7：增量管线视图构造先于 os.replace
# ---------------------------------------------------------------------------

def test_c6_view_failure_keeps_old_map_bytes(tmp_path, monkeypatch):
    """增量产物违反 §SPEC-028（dropped 身份残留）→ 视图构造失败发生在
    `os.replace` 之前：具名失败、旧图字节不变（85f5924：先替换后拒绝，
    旧图已被换掉——X2.2）。"""
    import hashlib as _hl

    import godot_qa_toolkit.measurement.increment as inc
    from godot_qa_toolkit.mutation.map_contract import (
        MapContractError, refresh,
    )

    proj = _make_project(tmp_path)
    doc = _fresh_doc(proj)
    ident = _gh_ident()
    doc["arms"]["gut_full"].setdefault("test_to_files", {})
    doc["arms"]["gherkin"] = _gh_arm(["demo"])
    doc["arms_state"]["gherkin"] = {"state": "valid", "pairs": 1}
    doc["test_verdicts"][ident] = {"verdict": "red",
                                   "classification": "new"}
    map_file = _write_map(proj, doc)
    before = _hl.sha256(map_file.read_bytes()).hexdigest()
    feat = proj / "addons" / "gqt_gherkin" / "features" / "demo.feature"
    # 保留第二个盘上 feature（删到最后一个会被 recipe 拒绝——A-21 格）
    (proj / "addons" / "gqt_gherkin" / "features" / "keep.feature") \
        .write_text("Feature: K\n  Scenario: s\n    Then hp is 1\n",
                    encoding="utf-8")
    feat.unlink()
    # gherkin 腿替换为真实形态假腿（无 Godot）；GUT 臂零重跑
    import godot_qa_toolkit.measurement.increment_runner as irr

    monkeypatch.setattr(irr, "run_gherkin_increment_leg",
                        lambda *a, **k: (None, []))
    monkeypatch.setattr(inc, "_run_increment_arm", lambda *a, **k:
                        (0.0, {}, [], {}))
    # 增量侧的 dropped 剔除被禁用 → 产物残留 §SPEC-028 违例（构造失败源）
    monkeypatch.setattr(inc, "_drop_gherkin_dropped", lambda merged, dropped:
                        None)
    with pytest.raises(MapContractError):
        refresh(str(proj), ["prod.gd"], timeout_s=60)
    after = _hl.sha256(map_file.read_bytes()).hexdigest()
    assert after == before, "旧图字节在失败路径上被替换"


# ---------------------------------------------------------------------------
# C-7：臂级全量的校准计数 +1（O-7）
# ---------------------------------------------------------------------------

def test_c7_arm_level_full_advances_calibration_counter():
    """臂级全量 → `increments_since_full` = 基线值 + 1（85f5924：清零 →
    GUT 校准被无限推迟，X5/X15）。"""
    from godot_qa_toolkit.measurement.increment import _increment_ledger

    baseline = {"report_recipe_hash": "h0",
                "increment": {"increments_since_full": 3}}
    ledger = _increment_ledger(
        baseline, {"prod_changed": []}, [], {"dropped": [], "sources": {},
                                             "gherkin_rerun": ["demo"],
                                             "gherkin_dropped": []},
        3, 1.0, 0.5, [], [], "gherkin_rerun_surface_too_large_fallback")
    assert ledger["increments_since_full"] == 4, ledger


# ---------------------------------------------------------------------------
# C-11：腿失败轮台账记计划键
# ---------------------------------------------------------------------------

def test_c11_leg_failure_section_keeps_planned_rerun_keys(
        tmp_path, monkeypatch):
    """腿失败 → `gherkin_renewal_section` 仍返回计划重跑面（台账
    `gherkin_rerun_features` = 计划键；85f5924：失败路径返回空集）。"""
    import godot_qa_toolkit.measurement.increment as inc
    import godot_qa_toolkit.measurement.increment_runner as irr
    from godot_qa_toolkit.gherkin.run import GherkinRunError

    def red_leg(*_a, **_k):
        raise GherkinRunError("gherkin preflight failed: V2 red")

    monkeypatch.setattr(irr, "run_gherkin_increment_leg", red_leg)
    baseline = {"arms": {"gherkin": _gh_arm(["demo"])},
                "arms_state": {"gherkin": {"state": "valid", "pairs": 1}}}
    classes = {k: [] for k in ("prod_changed", "prod_new", "prod_removed",
                               "test_changed", "test_new", "test_removed",
                               "feature_changed", "feature_new",
                               "feature_removed", "unknown")}
    classes["feature_changed"] = ["demo"]
    from godot_qa_toolkit.mutation.map_plan import (
        ArmPlan, PlanInputs, RefreshPlan,
    )

    plan = RefreshPlan(
        gut=ArmPlan("keep"),
        feature=ArmPlan("rerun", rerun=("demo",)),
        inputs=PlanInputs(feature_rerun=("demo",),
                          classes=classes))
    _inv, gherkin_rerun, _dropped, _fresh, _execs, _s, _merged, invalid = \
        inc._gherkin_renewal_section(
            baseline, tmp_path, [], {},
            classes,
            {"rerun": set(), "dropped": set(), "sources": {},
             "feature_rerun": {"demo"}},
            set(), plan, 60, False)
    assert invalid, "腿失败必须返回臂 invalid 原因"
    assert sorted(gherkin_rerun) == ["demo"], gherkin_rerun


# ---------------------------------------------------------------------------
# C-14：不可定位变更 → 台账 reason 具名（summary.reason 的来源）
# ---------------------------------------------------------------------------

def test_c14_non_locatable_change_writes_named_ledger_reason(
        tmp_path, monkeypatch):
    """不可定位变更（A-14）→ 全量产物带 `increment.reason` =
    `increment_not_eligible: …`（85f5924：异常路径走 ensure_map，无台账
    ——map-update 的 summary.reason 缺席）。"""
    import godot_qa_toolkit.measurement.increment as inc
    import godot_qa_toolkit.mutation.map_contract as mc
    import godot_qa_toolkit.mutation.verdict_source as vs

    proj = _make_project(tmp_path)
    doc = _fresh_doc(proj)
    doc["arms"]["gut_full"].setdefault("test_to_files", {})
    (proj / "some.bin").write_bytes(b"\x00\x01")
    map_file = _write_map(proj, doc)

    def fake_run_measurement(root, targets, recipe, **kw):
        artifact = dict(doc)
        artifact["increment"] = {"mode": "pending"}
        Path(kw["attribution_out"]).write_text(
            json.dumps(artifact, ensure_ascii=False), encoding="utf-8")
        return {"ok": True}

    def fake_full_rebuild(*_a, **_k):  # 85f5924 路径（无台账，RED 侧）
        return None

    monkeypatch.setattr(inc, "run_measurement", fake_run_measurement)
    monkeypatch.setattr(vs, "_prepare_full_rebuild", fake_full_rebuild)
    changed, drift, _ok = vs._prepare_drift_state(doc, str(proj),
                                                  ["some.bin"])
    mc._renewal_ladder(doc, str(proj), str(map_file), ["some.bin"], changed,
                       drift, timeout_s=60)
    after = json.loads(map_file.read_text(encoding="utf-8"))
    reason = (after.get("increment") or {}).get("reason")
    assert reason and reason.startswith("increment_not_eligible"), reason


# ---------------------------------------------------------------------------
# C-15/I9：不可继承/无臂基线 × 仅删除 → feature_removed 分类
# ---------------------------------------------------------------------------

def test_c15_deletion_on_armless_baseline_classifies_feature_removed(
        tmp_path):
    """无臂基线（`arms.gherkin` 不出场、有 `feature_sha256`）× 删除
    feature → 分类 `feature_removed`（I9：分类键集 = 臂键 ∪ 指纹键；
    85f5924：臂键为空 → unknown → 判不可定位变更走两臂全量，X53.a）。"""
    from godot_qa_toolkit.measurement.increment import classify_changes

    proj = _make_project(tmp_path)
    doc = _strip_gherkin_arm(_fresh_doc(proj))
    feat = proj / "addons" / "gqt_gherkin" / "features" / "demo.feature"
    feat.unlink()
    classes = classify_changes(
        proj, ["addons/gqt_gherkin/features/demo.feature"], doc)
    assert classes["feature_removed"] == \
        ["addons/gqt_gherkin/features/demo.feature"], classes
    assert classes["unknown"] == [], classes


def test_c15_deletion_on_invalid_baseline_classifies_feature_removed(
        tmp_path):
    """invalid 基线 × 删除 feature → 同上（X53.b）。"""
    from godot_qa_toolkit.measurement.increment import classify_changes

    proj = _make_project(tmp_path)
    doc = _strip_gherkin_arm(_fresh_doc(proj))
    doc["arms_state"]["gherkin"] = {"state": "invalid",
                                    "invalid_reason": "old failure"}
    feat = proj / "addons" / "gqt_gherkin" / "features" / "demo.feature"
    feat.unlink()
    classes = classify_changes(
        proj, ["addons/gqt_gherkin/features/demo.feature"], doc)
    assert classes["feature_removed"] == \
        ["addons/gqt_gherkin/features/demo.feature"], classes
    assert classes["unknown"] == [], classes


# ---------------------------------------------------------------------------
# C-16/I8：臂级全量 = 整臂替换（幽灵键剔除 + 缺键路径补记 dropped）
# ---------------------------------------------------------------------------

def test_c16_arm_level_full_purges_ghost_keys(tmp_path, monkeypatch):
    """臂级全量（缺键路径）→ 产物 feature 键集 = 盘上键集：基线有盘上无
    的幽灵键（行事实 + 判定行）剔除、`gherkin_dropped_features` 补记
    （85f5924：幽灵键残留且 state=valid、dropped=[]，X26）。"""
    proj = _make_project(tmp_path)
    doc = _fresh_doc(proj)
    ident = _gh_ident()
    doc["arms"]["gherkin"] = _gh_arm(["demo", "ghost"])
    doc["arms_state"]["gherkin"] = {"state": "valid", "pairs": 2}
    doc["test_verdicts"][ident] = {"verdict": "red",
                                   "classification": "new"}
    doc.pop("feature_sha256", None)
    artifact = _run_increment_via_ladder(monkeypatch, proj, doc)
    garm = (artifact.get("arms") or {}).get("gherkin") or {}
    assert sorted((garm.get("feature_to_lines") or {})) == ["demo"], garm
    # 盘上键的判定行按腿账重算后保留；幽灵键（无行事实来源）无残留
    gh_rows = [k for k in (artifact.get("test_verdicts") or {})
               if k.startswith("gherkin://")]
    assert all("::feature/ghost::" not in k for k in gh_rows), gh_rows
    assert [k for k in gh_rows if "feature/demo::" in k], gh_rows
    dropped = ((artifact.get("increment") or {})
               .get("gherkin_dropped_features")) or []
    assert dropped == ["ghost"], dropped


# ---------------------------------------------------------------------------
# C-17/X56：无臂基线 × GUT 单侧漂移 → 不凭空造 invalid 臂（钉住）
# ---------------------------------------------------------------------------

def test_c17_armless_baseline_gut_drift_keeps_gherkin_absent(
        tmp_path, monkeypatch):
    """无臂基线 × 纯 GUT 侧漂移 → 产物 `arms.gherkin` 与
    `arms_state.gherkin` 不出场（85f5924 已正确——显式钉住防回归）。"""
    proj = _make_project(tmp_path)
    doc = _strip_gherkin_arm(_fresh_doc(proj))
    (proj / "tests" / "unit" / "test_a.gd").write_text(
        "extends GutTest\n# changed\n", encoding="utf-8")
    artifact = _run_increment_via_ladder(monkeypatch, proj, doc)
    assert "gherkin" not in (artifact.get("arms") or {}), \
        sorted(artifact.get("arms") or {})
    assert "gherkin" not in (artifact.get("arms_state") or {}), \
        sorted(artifact.get("arms_state") or {})


# ---------------------------------------------------------------------------
# A-20/R10：违例形态（invalid 却有边）→ feature 域臂级
# ---------------------------------------------------------------------------

def test_a20_invalid_arm_with_edges_routes_feature_arm_level(
        tmp_path, monkeypatch):
    """手工违例形态（arms_state.gherkin=invalid 且 arms.gherkin 有边，
    §SPEC-015）→ feature 域臂级全量：GUT 臂零进程（85f5924：两臂全量）。"""
    proj = _make_project(tmp_path)
    doc = _fresh_doc(proj)
    doc["arms"]["gherkin"] = _gh_arm(["demo"])
    doc["arms_state"]["gherkin"] = {"state": "invalid",
                                    "invalid_reason": "hand edited"}
    rec = _LadderRecorder(monkeypatch)
    rec.run(proj, doc)
    assert rec.inc == 1, rec.__dict__
    assert rec.full == 0, rec.__dict__
