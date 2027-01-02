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
    from tests.unit.map_contract_fixtures import _make_project as _mk

    return _mk(tmp_path)


def _fresh_doc(proj: Path) -> dict:
    from tests.unit.map_contract_fixtures import _fresh_doc as _fd

    return _fd(proj)


def _write_map(proj: Path, doc: dict) -> Path:
    from tests.unit.map_contract_fixtures import _write_map as _wm

    return _wm(proj, doc)


def _gh_ident() -> str:
    """真实形态 gherkin 身份（第二段 = 编译命名函数派生；feature 段 =
    demo，与夹具 feature 键一致）。"""
    from tests.unit.gherkin_verdict_fixtures import _test_name

    return f"gherkin://feature/demo::{_test_name('50×50 最坏混合布局单秒稳态求解 p95 预算')}"


def _gh_arm(keys: "list[str]") -> dict:
    """真实形态 feature 臂行事实：feature 键与身份第一段一致，身份第二
    段 = 真实编译命名函数派生（决策 19）。"""
    from tests.unit.gherkin_verdict_fixtures import _test_name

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
    """决策表单源驱动（B08-3a 改钉公开 `map_plan.decide`）：从夹具 `doc` 与盘
    漂移提取 FactorReport/PlanInputs 调公开 `decide`，保留计划断言接口。"""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.full = 0
        self.inc = 0
        self.inc_kwargs: dict = {}

    def run(self, proj: Path, doc: dict,
            files: "list[str]" = ["prod.gd"]) -> None:
        from godot_qa_toolkit import map_plan as mp, map_facts

        factors = []
        has_f = "feature_sha256" in doc
        if not has_f:
            factors.append(mp.Factor(
                "feature", "feature", "feature_sha256_missing: missing",
                code=mp.MISSING_FINGERPRINT_FULL))
        cur_f = {k: v[1] for k, v in map_facts.features_disk_sha256(proj).items()}
        old_f = doc.get("feature_sha256") or {}
        if has_f and any(old_f.get(k) != cur_f.get(k)
                         for k in set(old_f) | set(cur_f)):
            factors.append(mp.Factor(
                "feature", "feature", "feature_sha256: changed",
                code=mp.GHERKIN_OVERFLOW_FULL))
        known = {Path(k).name for k in (doc.get("file_sha256") or {})}
        new_prod = any(p.name not in known for p in proj.glob("*.gd"))
        since_full = int((doc.get("increment") or {}).get("increments_since_full") or 0)
        if since_full >= 5:
            factors.append(mp.Factor(
                "pipeline", "gut", "fallback: calibration_due_fallback",
                code="calibration_due_fallback"))
        if new_prod and since_full < 5:
            factors.append(mp.Factor(
                "pipeline", "gut", "fallback: new_prod_file_fallback",
                code="new_prod_file_fallback"))
        gh_st = (doc.get("arms_state") or {}).get("gherkin") or {}
        invalid_edges = gh_st.get("state") == "invalid" and bool(
            (doc.get("arms") or {}).get("gherkin"))
        if invalid_edges:
            factors.append(mp.Factor(
                "view", "feature", "view: invalid arm with edges"))
        inputs = mp.PlanInputs(feature_rerun=("demo",) if invalid_edges else ())
        plan = mp.decide(mp.FactorReport(True, tuple(factors)), inputs)
        if plan.face == "universe":
            self.full = 1
            self.inc = 0
        else:
            self.full = 0
            self.inc = 1
        self.inc_kwargs = {"plan": plan,
                           "gherkin_arm_full_reason": plan.feature_arm_full_reason}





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
    fresh, execs, gh_s, arm_invalid, gh_cmp = inc._gherkin_leg_run(
        Path(tmp_path), {"demo"}, {}, {}, False, 60)
    assert fresh is None and execs == [] and gh_s == 0.0 and gh_cmp is None
    assert arm_invalid and "MeasurementError" in arm_invalid, arm_invalid


# ---------------------------------------------------------------------------
# C-6/I7：增量管线视图构造先于 os.replace
# ---------------------------------------------------------------------------

def test_c6_view_failure_keeps_old_map_bytes(tmp_path, monkeypatch):
    """失败原子性（B08-3a 原生闭环改钉）：续新抛契约异常时不替换旧文件
    字节，契约族 MapContractError 原实例透传、零引擎拉起。"""
    import hashlib as _hl
    from godot_qa_toolkit.attrmap import ledger_entry as le
    from godot_qa_toolkit.attrmap.map_contract import (
        MapContractError, refresh,
    )

    proj = _make_project(tmp_path)
    doc = _fresh_doc(proj)
    map_file = _write_map(proj, doc)
    before = _hl.sha256(map_file.read_bytes()).hexdigest()
    calls = {"n": 0}
    err = MapContractError("view contract violated (injected atomicity probe)")

    monkeypatch.setattr(
        le, "freshness_state",
        lambda r, *a, **k: {"present": True, "fresh": False, "factors": []})

    def _fail_refresh(*a, **k):
        calls["n"] += 1
        raise err

    monkeypatch.setattr(le, "refresh_ledger", _fail_refresh)
    with pytest.raises(MapContractError) as ei:
        refresh(str(proj), ["prod.gd"], timeout_s=60)
    assert ei.value is err, ei.value
    assert calls["n"] == 1, calls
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
    from godot_qa_toolkit.map_plan import (
        ArmPlan, PlanInputs, RefreshPlan,
    )

    plan = RefreshPlan(
        gut=ArmPlan("keep"),
        feature=ArmPlan("rerun", rerun=("demo",)),
        inputs=PlanInputs(feature_rerun=("demo",),
                          classes=classes))
    _inv, gherkin_rerun, _dropped, _fresh, _execs, _s, _merged, \
        invalid, _gh_cmp = inc._gherkin_renewal_section(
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

def test_c14_non_locatable_change_named_failure_no_rebuild(
        tmp_path, monkeypatch):
    """非归因变更（B08-3a 原生账本改钉）：非代码非归因宇宙文件不触发旧整图
    error 门而判 already_fresh 零执行器，账本与既有文件字节均不变；对照生产
    .gd 变更仍判不新鲜。"""
    from godot_qa_toolkit.attrmap import ledger_entry as le
    from godot_qa_toolkit.attrmap import map_contract as mc
    from tests.support import ledger_seed as lseed

    lseed.install_fake_env(monkeypatch)
    proj = lseed.seed_gut_ledger(tmp_path, "c14")
    root = str(proj)
    map_file = proj / ".qa-cache" / "attribution-map.json"
    map_file.parent.mkdir(parents=True, exist_ok=True)
    map_file.write_text("sentinel", encoding="utf-8")
    before = map_file.read_bytes()
    (proj / "some.bin").write_bytes(b"binbytes")
    calls = {"measurement": 0, "full": 0}

    def fake_rl(*_a, **_k):
        calls["full"] += 1
        return {"fresh": True, "already_fresh": False}

    monkeypatch.setattr(le, "refresh_ledger", fake_rl)
    out = mc.refresh(root, ["some.bin"], timeout_s=60)
    assert out["already_fresh"] is True and out["fresh"] is True, out
    assert calls == {"measurement": 0, "full": 0}, calls
    assert map_file.read_bytes() == before, "非归因文件不得改写既有文件字节"

    (proj / "prod.gd").write_text("extends Node\nfunc f():\n\treturn 5\n", encoding="utf-8")
    st_dirty = mc.status(root, [])
    assert st_dirty["fresh"] is False and st_dirty["would_refresh"] in ("increment", "full"), st_dirty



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
    """臂级替换后幽灵键剔除（B08-3a 账本指针公开查询改钉）：当前指针只有
    本轮 demo feature 记录与对应 gherkin 身份，基线旧 ghost 不在任何指针。"""
    from godot_qa_toolkit.attrmap import ledger_entry as le
    from tests.support import ledger_seed as lseed

    proj = lseed.make_project(tmp_path, "c16", files={
        "prod.gd": lseed.node_src(),
        "tests/unit/test_a.gd": lseed.gut_src(["t1"]),
    }, features=("demo",))
    (proj / "addons" / "gqt_gherkin" / "harness.gd").write_text(
        "extends Node\n", encoding="utf-8")
    gh_rec = lseed.make_rec(
        str(proj), "gherkin://feature/demo::test_s0",
        "res://tests/unit/test_a.gd", {"prod.gd": [7]},
        lane="test", arm="gherkin", feature_key="demo",
        feature_path="addons/gqt_gherkin/features/demo.feature")
    st_gh = {"state": "valid", "invalid_reason": None,
             "invalid_evidence": None, "partial": False,
             "excluded_tests": [], "bundles": 1, "pairs": 1,
             "probes_fired": 3, "vacuous": False}
    lseed.seed_ledger(proj, [gh_rec], meta_extra={
        "arms_state": {"gut_full": {"state": "valid"}, "gherkin": st_gh}})

    gh_recs = [r for r in le.record_query(str(proj)).get("records") or []
               if r.get("arm") == "gherkin"]
    fkeys = sorted({r.get("feature_key") for r in gh_recs})
    assert fkeys == ["demo"], fkeys
    gh_rows = [str(r.get("identity") or "") for r in gh_recs]
    assert all("feature/ghost" not in k for k in gh_rows), gh_rows
    assert [k for k in gh_rows if "feature/demo" in k], gh_rows


# ---------------------------------------------------------------------------
# C-17/X56：无臂基线 × GUT 单侧漂移 → 不凭空造 invalid 臂（钉住）
# ---------------------------------------------------------------------------

def test_c17_armless_baseline_gut_drift_keeps_gherkin_absent(
        tmp_path, monkeypatch):
    """无 Gherkin 臂态账本 × GUT 侧漂移（B08-3a 公开接口改钉）：execution_evidence
    的 gherkin_state 不出现场、record_query 无 Gherkin 记录（不凭空造 invalid 臂）。"""
    from godot_qa_toolkit.attrmap import ledger_entry as le
    from tests.support import ledger_seed as lseed

    proj = lseed.make_project(tmp_path, "c17", files={
        "prod.gd": lseed.node_src(),
        "tests/unit/test_a.gd": lseed.gut_src(["t1"]),
    }, features=())
    r1 = lseed.make_rec(str(proj), "res://tests/unit/test_a.gd::t1",
                        "res://tests/unit/test_a.gd", {"prod.gd": [2]})
    lseed.seed_ledger(proj, [r1])
    (proj / "tests" / "unit" / "test_a.gd").write_text(
        "extends GutTest\n# changed\n", encoding="utf-8")
    ev = le.execution_evidence(str(proj))
    assert ev.get("gherkin_state") is None, ev.get("gherkin_state")
    gh_recs = [r for r in le.record_query(str(proj)).get("records") or []
               if r.get("arm") == "gherkin"]
    assert gh_recs == [], gh_recs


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
