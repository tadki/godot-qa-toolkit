"""SEE-1656 §SPEC-056（QA-R13b HIGH-N1）：GUT 增量腿对照的作用域与证据。

- GUT 对照的候选只取本轮 GUT 重跑面里的 GUT 脚本身份（决策 16：完整
  `res://` 路径）；`gherkin://` 行与其他车道不得进对照、不得被对照结果
  改写——feature 腿的判定行与声明草稿在 GUT 对照之后保持不变。
- 对照判绿必须有执行证据：对照那次确实执行了该脚本（脚本横幅在证据
  集）；零执行的 rc=0 不得判 `suspected_intolerant`——新红保持红、
  分类沿基线（基线绿记 new），台账看得出该次对照没有执行证据。
- 同类点（决策 15）：候选按脚本 basename 对键——`-gselect` 按名会执行
  全部同名物理脚本，basename 并组一次对照的证据合法覆盖同组身份
  （机器证据见同 basename 用例）。
夹具形态（L-AU 如实声明）：身份形态与真实产物同构——GUT 身份 = 完整
`res://` 路径、feature 身份 = `gherkin://feature/<key>::<test>`；但
测试体内的 `gh_ident` / `merged` / `baseline` / `comparison` 是**手写
同构字典**，不是真实产物派生（决策 19 的强制面以「身份取自真实产物」
为准，本文件的直调单测用同构字典驱动内部函数）。
"""


from __future__ import annotations


from pathlib import Path


# ═══════════ 候选作用域：gherkin 行不进 GUT 对照 ═══════════

def test_spec056_gherkin_rows_not_compared_as_gut_scripts(tmp_path,
                                                          monkeypatch):
    """feature 臂 valid 的复现链（决策 19 夹具）：feature 腿判红留下
    `gherkin://` 新红行 + GUT 腿有自己的新红脚本 → 候选只含 GUT 脚本，
    gherkin 键（feature 键名）不送 `-gselect`、gherkin 行不被改写。"""
    import godot_qa_toolkit.measurement.increment as inc
    import godot_qa_toolkit.measurement.increment_runner as irr

    gh_ident = "gherkin://feature/demo::t1"
    gut_ident = "res://tests/unit/test_prod.gd::test_value"
    merged = {
        gh_ident: {"verdict": "red", "classification": "new",
                   "script": "gherkin://feature/demo"},
        gut_ident: {"verdict": "red", "classification": "new",
                    "script": "res://tests/unit/test_prod.gd"},
    }
    baseline = {"test_verdicts": {
        gh_ident: {"verdict": "green"},
        gut_ident: {"verdict": "green"},
    }}
    rerun = {"test_prod.gd"}
    compared: list[list[str]] = []

    def _fake_cmp(root, gut_dirs, names, timeout_s):
        compared.append(list(names))
        return {n: {"rc": 0, "failing": [], "executed": [], "error": None}
                for n in names}

    monkeypatch.setattr(irr, "run_uninstrumented_gut_scripts", _fake_cmp)
    inc._gut_leg_uninstrumented(tmp_path, {"gut_face": {"dirs": []}},
                                merged, baseline, rerun, 30)
    assert compared == [["test_prod.gd"]], compared
    assert "demo" not in compared[0], compared
    # gherkin 行保持 feature 腿的判定（classification=new），未被改写
    assert merged[gh_ident]["classification"] == "new", merged[gh_ident]


def test_spec056_gherkin_key_colliding_rerun_name_not_candidate(
        tmp_path, monkeypatch):
    """候选资格 `res://` 滤在前（变异硬化 round2）：feature 键与重跑面
    basename 同名（feature 键 = `test_x.gd`）时，gherkin 红行的 script
    basename 命中重跑面也不得进对照候选——没有真 GUT 新红 → 零对照
    进程（`run_uninstrumented_gut_scripts` 零调用）。"""
    import godot_qa_toolkit.measurement.increment as inc
    import godot_qa_toolkit.measurement.increment_runner as irr

    gh_ident = "gherkin://feature/test_x.gd::t1"
    merged = {gh_ident: {"verdict": "red", "classification": "new",
                         "script": "gherkin://feature/test_x.gd"}}
    baseline = {"test_verdicts": {gh_ident: {"verdict": "green"}}}
    compared: list[list[str]] = []

    def _fake_cmp(root, gut_dirs, names, timeout_s):
        compared.append(list(names))
        return {n: {"rc": 0, "failing": [], "executed": [], "error": None}
                for n in names}

    monkeypatch.setattr(irr, "run_uninstrumented_gut_scripts", _fake_cmp)
    out = inc._gut_leg_uninstrumented(
        tmp_path, {"gut_face": {"dirs": []}}, merged, baseline,
        {"test_x.gd"}, 30)
    assert compared == [], \
        f"feature 键撞重跑面名也不得产生对照进程: {compared}"
    assert merged[gh_ident]["classification"] == "new", merged[gh_ident]
    assert out == ({}, []), out


def test_spec056_candidate_limited_to_rerun_face(tmp_path, monkeypatch):
    """候选只取本轮 GUT 重跑面（变异硬化 round2）：重跑面之外的新红
    脚本不进对照（旧行为会把面外脚本也拉一次不插桩 GUT）。"""
    import godot_qa_toolkit.measurement.increment as inc
    import godot_qa_toolkit.measurement.increment_runner as irr

    a_ident = "res://tests/unit/test_prod.gd::test_value"
    b_ident = "res://tests/unit/test_other.gd::test_other_red"
    merged = {
        a_ident: {"verdict": "red", "classification": "new",
                  "script": "res://tests/unit/test_prod.gd"},
        b_ident: {"verdict": "red", "classification": "new",
                  "script": "res://tests/unit/test_other.gd"},
    }
    baseline = {"test_verdicts": {a_ident: {"verdict": "green"},
                                  b_ident: {"verdict": "green"}}}
    compared: list[list[str]] = []

    def _fake_cmp(root, gut_dirs, names, timeout_s):
        compared.append(list(names))
        return {n: {"rc": 0, "failing": [], "executed": [], "error": None}
                for n in names}

    monkeypatch.setattr(irr, "run_uninstrumented_gut_scripts", _fake_cmp)
    inc._gut_leg_uninstrumented(tmp_path, {"gut_face": {"dirs": []}},
                                merged, baseline, {"test_prod.gd"}, 30)
    assert compared == [["test_prod.gd"]], \
        f"重跑面之外的脚本不得进对照: {compared}"
    assert merged[b_ident]["classification"] == "new", merged[b_ident]


def test_spec056_comparison_rc0_with_failing_name_keeps_red():
    """矛盾面（变异硬化 round2）：对照 rc=0 但解析失败名含该测试 →
    对照实际红，保持原分类（不得判 `suspected_intolerant`、不得出草稿）
    ——删掉「对照红保持原分类」守卫本测即红。"""
    from godot_qa_toolkit.measurement.increment_runner import \
        _apply_gut_uninstrumented

    ident = "res://tests/unit/test_x.gd::test_new_red"
    merged = {ident: {"verdict": "red", "classification": "new",
                      "script": "res://tests/unit/test_x.gd"}}
    baseline = {"test_verdicts": {ident: {"verdict": "green"}}}
    comparison = {"test_x.gd": {"rc": 0, "failing": ["test_new_red"],
                                "executed": ["res://tests/unit/test_x.gd"],
                                "error": None}}
    out = _apply_gut_uninstrumented(merged, baseline, comparison)
    assert merged[ident]["classification"] == "new", merged[ident]
    assert out["draft"] == [], out


def test_spec056_gherkin_rows_survive_apply_with_colliding_basename():
    """对照结果回写也不改写其他车道：GUT 脚本 `res://tests/e2e/demo.gd`
    的 stem `demo`（basename 是 `demo.gd`）与 feature 键 `demo` 同名——
    构造对照键 `demo` 命中该同名形态时，gherkin 行仍不得被改写成
    `suspected_intolerant`（对照回写只路由 `res://` 车道）。"""
    from godot_qa_toolkit.measurement.increment_runner import \
        _apply_gut_uninstrumented

    gh_ident = "gherkin://feature/demo::t1"
    gut_ident = "res://tests/e2e/demo.gd::test_value"
    merged = {
        gh_ident: {"verdict": "red", "classification": "new",
                   "script": "gherkin://feature/demo"},
        gut_ident: {"verdict": "red", "classification": "new",
                    "script": "res://tests/e2e/demo.gd"},
    }
    baseline = {"test_verdicts": {gh_ident: {"verdict": "green"}}}
    comparison = {"demo": {"rc": 0, "failing": [],
                           "executed": ["res://tests/e2e/demo.gd"],
                           "error": None}}
    out = _apply_gut_uninstrumented(merged, baseline, comparison)
    # §SPEC-056 本体：gherkin 行不被对照结果改写（旧代码按 Path().name
    # 撞上对照键 → 误判 suspected_intolerant）
    assert merged[gh_ident]["classification"] == "new", merged[gh_ident]
    assert all(d.get("script") != "gherkin://feature/demo"
               for d in out["draft"]), out
    # GUT 行无自己的对照键（其 basename="demo.gd" ≠ "demo"）→ 同样不改写
    assert merged[gut_ident]["classification"] == "new", merged[gut_ident]


# ═══════════ 执行证据：零执行 rc=0 不得判绿 ═══════════

def test_spec056_zero_execution_rc0_not_suspected():
    """对照零执行（rc=0、无脚本横幅）→ 新红保持红、分类沿基线
    （基线绿记 new），无声明草稿（L-AA）。`8806283` 上被改写，本测红。"""
    from godot_qa_toolkit.measurement.increment_runner import \
        _apply_gut_uninstrumented

    ident = "res://tests/unit/test_x.gd::test_new_red"
    merged = {ident: {"verdict": "red", "classification": "new",
                      "script": "res://tests/unit/test_x.gd"}}
    baseline = {"test_verdicts": {ident: {"verdict": "green"}}}
    comparison = {"test_x.gd": {"rc": 0, "failing": [], "executed": [],
                                "error": None}}
    out = _apply_gut_uninstrumented(merged, baseline, comparison)
    assert merged[ident]["classification"] == "new", merged[ident]
    assert out["draft"] == [], out
    assert out["no_execution_evidence"] == ["test_x.gd"], out


def test_spec056_executed_evidence_rc0_marks_suspected():
    """守卫：对照确实执行了该脚本且 rc=0 通过 → `suspected_intolerant`
    + 声明草稿（既有语义不回退）。"""
    from godot_qa_toolkit.measurement.increment_runner import \
        _apply_gut_uninstrumented

    ident = "res://tests/unit/test_x.gd::test_new_red"
    merged = {ident: {"verdict": "red", "classification": "new",
                      "script": "res://tests/unit/test_x.gd"}}
    baseline = {"test_verdicts": {ident: {"verdict": "green"}}}
    comparison = {"test_x.gd": {"rc": 0, "failing": [],
                                "executed": ["res://tests/unit/test_x.gd"],
                                "error": None}}
    out = _apply_gut_uninstrumented(merged, baseline, comparison)
    assert merged[ident]["classification"] == "suspected_intolerant", \
        merged[ident]
    assert any(d.get("name") == "test_new_red" for d in out["draft"]), out


# ═══════════ 同类点：basename 并组的证据覆盖（机器证据） ═══════════

def test_spec056_same_basename_comparison_covers_both_identities():
    """同类点（决策 15）：两个 `res://` 脚本同 basename、各自都有新红
    身份 → basename 并组一次对照，证据（执行横幅同 basename）合法覆盖
    两个身份——两个都判 `suspected_intolerant`。"""
    from godot_qa_toolkit.measurement.increment_runner import \
        _apply_gut_uninstrumented

    a = "res://tests/a/test_x.gd::test_new_red_a"
    b = "res://tests/b/test_x.gd::test_new_red_b"
    merged = {a: {"verdict": "red", "classification": "new",
                  "script": "res://tests/a/test_x.gd"},
              b: {"verdict": "red", "classification": "new",
                  "script": "res://tests/b/test_x.gd"}}
    baseline = {"test_verdicts": {a: {"verdict": "green"},
                                  b: {"verdict": "green"}}}
    comparison = {"test_x.gd": {"rc": 0, "failing": [],
                                "executed": ["res://tests/a/test_x.gd"],
                                "error": None}}
    out = _apply_gut_uninstrumented(merged, baseline, comparison)
    assert merged[a]["classification"] == "suspected_intolerant", merged[a]
    assert merged[b]["classification"] == "suspected_intolerant", merged[b]
    assert len(out["draft"]) == 2, out
    # L-BD 评估结论（保留决策 15 的 basename 并组覆盖，不收窄到完整
    # 路径——收窄等于要求每身份各跑一次对照，与决策 15 相抵）：补强
    # 证据来源钉——executed 记录的是真实完整 `res://` 路径横幅（非
    # basename 拼造），草稿行 script 段也是各身份自己的完整路径。
    assert comparison["test_x.gd"]["executed"] == \
        ["res://tests/a/test_x.gd"], comparison
    assert {row["script"] for row in out["draft"]} == \
        {"res://tests/a/test_x.gd", "res://tests/b/test_x.gd"}, out
