"""SEE-1468 M0a — accept /2 契约扩展单测（定案 §2 四目标）。

- IR /2 新 cell 类型族（str/bool/float_near/not_contains/in_set/signal_count）
  的 parse 校验、变异算子与确定性 kill 语义；
- `# mutation: exempt` 场景指令（重复 = parse error；V4 grep 计数判据）；
- ops_version major bump 纪律（旧 manifest run 侧 run_error）；
- run_step 全量 await 化（生成测试与 worker 生成物源码锚定）；
- 豁免基线轮（exempt ≠ skip）：exempt_verified / run_error 逐 case 记账、
  纯豁免特性收口、基线红 fail-fast。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from godot_qa_toolkit.gherkin import OPS_VERSION
from godot_qa_toolkit.gherkin.compile import compile_feature
from godot_qa_toolkit.gherkin.mutate import mutate_case, mutate_ir
from godot_qa_toolkit.gherkin.mutate_runner import run_mutate
from godot_qa_toolkit.gherkin.run import GherkinRunError, replay_check, run_suite
from godot_qa_toolkit.gherkin.parser import GherkinSyntaxError, parse

FEATURE = """Feature: F
  Scenario Outline: s
    Then hp is <left>
    # types: <hp>:int, <left>:numeric
    Examples:
      | hp | left |
      | 10 | 7    |
"""


def _exempt_feature() -> str:
    """FEATURE 场景头插入一行 `# mutation: exempt` 指令。"""
    return FEATURE.replace(
        "  Scenario Outline: s",
        "  Scenario Outline: s\n    # mutation: exempt", 1)


@pytest.fixture(autouse=True)
def _restore_subprocess():
    """fake 直接换全局 subprocess 模块属性——autouse 兜底还原防泄漏
    （test_accept_mutate_see1426 同款纪律；缺它则污染后续 CLI 测试）。"""
    import subprocess as sp
    import godot_qa_toolkit.gherkin.mutate_runner as mr
    orig_run, orig_popen = sp.run, sp.Popen
    yield
    sp.run, sp.Popen = orig_run, orig_popen
    mr.subprocess.run, mr.subprocess.Popen = orig_run, orig_popen


@pytest.fixture(autouse=True)
def _stub_preflight(monkeypatch):
    """SEE-1624：worker 通道测试不涉预检——stub 掉 validator 拉起阶段
    的 validator 拉起（真实 Godot 进程不进单元测试）。"""
    import godot_qa_toolkit.gherkin.addon as _addon
    monkeypatch.setattr(_addon, "run_validator_preflight",
                        lambda root, **k: {"ok": True})
    import godot_qa_toolkit.gherkin.mutate_runner as _mr
    monkeypatch.setattr(_mr, "run_validator_preflight",
                        lambda root, **k: {"ok": True})
    yield


@pytest.fixture()
def project(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    (root / "addons" / "gut").mkdir(parents=True)
    (root / "addons" / "gut" / "gut_cmdln.gd").write_text("# gut\n")
    from tests.unit.gherkin_fixtures import ensure_addon_metadata
    ensure_addon_metadata(root)
    return root


def _compile(project: Path, tmp_path: Path, feature: str = FEATURE,
             name: str = "demo"):
    f = (project / "addons" / "gqt_gherkin" / "features" /
         f"{name}.feature")
    f.parent.mkdir(parents=True, exist_ok=True)
    from tests.unit.gherkin_fixtures import VALID_SCHEMA, VALIDATOR_OK_GD
    import json as _json
    _schema = project / "addons" / "gqt_gherkin" / "schema.json"
    if not _schema.is_file():
        _schema.parent.mkdir(parents=True, exist_ok=True)
        _schema.write_text(_json.dumps(VALID_SCHEMA), encoding="utf-8")
    _validator = project / "addons" / "gqt_gherkin" / "validator.gd"
    if not _validator.is_file():
        _validator.write_text(VALIDATOR_OK_GD, encoding="utf-8")
    f.write_text(feature, encoding="utf-8")
    suite, error = compile_feature(f, project, write=True)
    assert error is None
    return suite


def _fake_gut(output: str, returncode: int = 0) -> None:
    import godot_qa_toolkit.gherkin.mutate_runner as mr

    def fake_run(*a, **k):
        argv_s = " ".join(str(x) for x in (a[0] if a else []))
        if "validator.gd" in argv_s:
            from tests.unit.gherkin_fixtures import fake_validator_process
            return fake_validator_process()
        class R:
            def __init__(self):
                self.returncode = returncode
                self.stdout = output
                self.stderr = ""
        return R()
    mr.subprocess.run = fake_run


# ---------- parser：# mutation: exempt ----------

def test_exempt_directive_flows_into_ir(project: Path, tmp_path: Path) -> None:
    suite = _compile(project, tmp_path, _exempt_feature())
    assert suite.ir["cases"][0]["mutation_exempt"] is True


def test_exempt_absent_by_default(project: Path, tmp_path: Path) -> None:
    suite = _compile(project, tmp_path)
    assert suite.ir["cases"][0]["mutation_exempt"] is False


def test_exempt_outside_scenario_is_parse_error() -> None:
    with pytest.raises(GherkinSyntaxError, match="outside a Scenario"):
        parse("Feature: F\n  # mutation: exempt\n  Scenario: s\n    Given a\n")


def test_exempt_unknown_body_is_parse_error() -> None:
    with pytest.raises(GherkinSyntaxError, match="unknown # mutation:"):
        parse("Feature: F\n  Scenario: s\n    # mutation: exempted\n"
              "    Given a\n")


def test_exempt_duplicate_is_parse_error() -> None:
    with pytest.raises(GherkinSyntaxError, match="duplicate # mutation: exempt"):
        parse("Feature: F\n  Scenario: s\n    # mutation: exempt\n"
              "    # mutation: exempt\n    Given a\n")


# ---------- parser：/2 类型语法与 cell 形态校验 ----------

def test_float_near_type_parses() -> None:
    f = parse("Feature: F\n  Scenario Outline: s\n    Then x is <x>\n"
              "    # types: <x>:float_near:0.5\n"
              "    Examples:\n      | x |\n      | 7.0 |\n")
    assert f.scenarios[0].types["x"] == "float_near:0.5"


def test_float_near_bad_tolerance_is_parse_error() -> None:
    for bad in ("float_near:0", "float_near:-1", "float_near:abc"):
        with pytest.raises(GherkinSyntaxError):
            parse("Feature: F\n  Scenario Outline: s\n    Then x is <x>\n"
                  f"    # types: <x>:{bad}\n"
                  "    Examples:\n      | x |\n      | 7.0 |\n")


def test_bool_cell_must_be_literal() -> None:
    with pytest.raises(GherkinSyntaxError, match="true/false literal"):
        parse("Feature: F\n  Scenario Outline: s\n    Then ok is <ok>\n"
              "    # types: <ok>:bool\n"
              "    Examples:\n      | ok |\n      | yes |\n")


def test_signal_count_cell_must_be_integer() -> None:
    with pytest.raises(GherkinSyntaxError, match="non-negative"):
        parse("Feature: F\n  Scenario Outline: s\n    Then n is <n>\n"
              "    # types: <n>:signal_count\n"
              "    Examples:\n      | n |\n      | 1.5 |\n")


def test_in_set_cell_must_be_comma_members() -> None:
    # 成员分隔用逗号（`|` 是表格 cell 分隔符，管道形态不可表达）。
    with pytest.raises(GherkinSyntaxError, match="comma-separated"):
        parse("Feature: F\n  Scenario Outline: s\n    Then m is <m>\n"
              "    # types: <m>:in_set\n"
              "    Examples:\n      | m |\n      | a,,b |\n")


def test_in_set_members_may_contain_spaces_around_comma() -> None:
    f = parse("Feature: F\n  Scenario Outline: s\n    Then m is <m>\n"
              "    # types: <m>:in_set\n"
              "    Examples:\n      | m |\n      | normal, stun |\n")
    assert f.scenarios[0].types["m"] == "in_set"


def test_in_set_members_normalized_into_ir(project: Path,
                                           tmp_path: Path) -> None:
    """F2：parse 期逐成员 strip，IR 存归一化 cell——与模板参考实现的
    naive split 同源，带空格成员表不再依赖 harness 自行 strip。"""
    suite = _compile(project, tmp_path,
                     "Feature: F\n  Scenario Outline: s\n    Then m is <m>\n"
                     "    # types: <m>:in_set\n"
                     "    Examples:\n      | m |\n      | normal, stun |\n",
                     name="ins")
    assert suite.ir["cases"][0]["values"]["m"] == "normal,stun"


def test_in_set_blank_after_strip_member_rejected() -> None:
    # F2：strip 后空成员 = parse error（" ,b" 形态在归一化点拒绝）。
    with pytest.raises(GherkinSyntaxError, match="comma-separated"):
        parse("Feature: F\n  Scenario Outline: s\n    Then m is <m>\n"
              "    # types: <m>:in_set\n"
              "    Examples:\n      | m |\n      |  ,b |\n")


def test_not_contains_cell_must_be_non_empty() -> None:
    with pytest.raises(GherkinSyntaxError, match="non-empty needle"):
        parse("Feature: F\n  Scenario Outline: s\n    Then l is <l>\n"
              "    # types: <l>:not_contains\n"
              "    Examples:\n      | l |\n      |   |\n")


def test_unchanged_multisegment_dot_path_accepted() -> None:
    f = parse("Feature: F\n  Scenario: s\n"
              "    # unchanged: world.ui.heart_count, a.b.c.d\n"
              "    Given a\n")
    assert f.scenarios[0].unchanged == ["world.ui.heart_count", "a.b.c.d"]


def test_unchanged_single_segment_still_rejected() -> None:
    with pytest.raises(GherkinSyntaxError, match="malformed # unchanged:"):
        parse("Feature: F\n  Scenario: s\n    # unchanged: onlyroot\n"
              "    Given a\n")


# ---------- mutator：/2 算子族 ----------

def _case(values: dict, types: dict, **kw) -> dict:
    return {"test_name": "test_c_000_00", "values": values, "types": types,
            "steps": [{"keyword": "Then", "text": "t", "line": 1}],
            "then_unchanged": [], **kw}


def test_str_cells_default_exempt_from_mutation() -> None:
    # Owner 裁决 3：str 默认豁免——本 PR 不启用 str 变异（零 mutants）。
    m = mutate_case(_case({"label": "King"}, {"label": "str"}))
    assert m == []


def test_bool_declared_flips() -> None:
    m = [x for x in mutate_case(_case({"ok": "true"}, {"ok": "bool"}))
         if x.target == "ok"]
    assert len(m) == 1 and m[0].mutated == "false" and m[0].kind == "boolean"


def test_float_near_step_is_max_one_two_tol() -> None:
    # tol=0.25 → 步长 max(1, 0.5)=1；tol=1.5 → 步长 max(1, 3)=3。
    m = {x.mutated for x in mutate_case(
        _case({"x": "7"}, {"x": "float_near:0.25"})) if x.kind == "float_near"}
    assert m == {"8", "6"}
    m2 = {x.mutated for x in mutate_case(
        _case({"x": "7.0"}, {"x": "float_near:1.5"})) if x.kind == "float_near"}
    assert m2 == {"10.0", "4.0"}
















# ---------- compile：await 化生成物源码锚定 ----------







# ---------- run：ops_version major bump 纪律 ----------





# ---------- mutate_runner：豁免基线轮（exempt ≠ skip） ----------

EXEMPT_FEATURE = """Feature: pure structure face
  Scenario Outline: probe <n>
    Given a node <n>
    Then the node exists <n>

    # mutation: exempt
    # types: <n>:str
    Examples:
      | n |
      | 1 |
"""

MIXED_FEATURE = """Feature: mixed face
  Scenario Outline: exempt probe
    Given a node
    Then the label is <label>

    # mutation: exempt
    # types: <label>:str
    Examples:
      | label |
      | King  |

  Scenario Outline: numeric probe
    Given a counter
    Then the count is <n>

    # types: <n>:int
    Examples:
      | n |
      | 7 |
"""


def _manifest_test_names(project: Path, key: str) -> list[str]:
    man = json.loads((project / "gherkin/generated"
                      / f"{key}.manifest.json").read_text(encoding="utf-8"))
    return [a["test_name"] for a in man["attribution"]]
















# ---------- mutate_runner：worker 通道豁免基线 ----------

class _FakeBaselineWorkerIO:
    """豁免基线 worker 假进程：读请求行，回指定 verdict。"""

    def __init__(self, verdict: dict):
        self.verdict = verdict
        self.stdin = self
        self.stdout = self

    def write(self, line: str) -> None:
        self._last = line

    def flush(self) -> None:
        pass

    def readline(self) -> str:
        return json.dumps(self.verdict) + "\n"

    def close(self) -> None:
        pass


def _arm_worker_baseline(monkeypatch, verdict: dict) -> None:
    import godot_qa_toolkit.gherkin.mutate_runner as mr
    monkeypatch.setattr(
        mr, "spawn_worker_engine",
        lambda *a, **k: _FakeBaselineWorkerIO(verdict))








# ---------- hardener 加固（SEE-1468 硬化面：注入变异实测后的补钉） ----------

MULTI_ROW_EXEMPT_FEATURE = """Feature: multi row exempt
  Scenario Outline: probe <n>
    Given a node <n>
    Then the node exists <n>

    # mutation: exempt
    # types: <n>:str
    Examples:
      | n |
      | 1 |
      | 2 |
      | 3 |
"""
















class _NoisyBaselineWorkerIO(_FakeBaselineWorkerIO):
    """verdict 前回多行 Godot 启动横幅噪声（实机形态：横幅与 verdict 同走
    stdout）——读侧必须循环跳过至 "{" 行，单次跳过不足。"""

    def __init__(self, verdict: dict):
        super().__init__(verdict)
        self._noise_left = 2

    def readline(self) -> str:
        if self._noise_left > 0:
            self._noise_left -= 1
            return f"Godot Engine banner line {self._noise_left}\n"
        return super().readline()


def _arm_worker_baseline_io(monkeypatch, fake) -> None:
    import godot_qa_toolkit.gherkin.mutate_runner as mr
    monkeypatch.setattr(mr, "spawn_worker_engine", lambda *a, **k: fake)








# ---------- 缺陷 2 钉住：真 Popen 形态（无 cwd 属性）+ 请求行 ir_file 形态 ----------

class _RealPopenShapeWorkerIO:
    """真 `subprocess.Popen` 形态 fake：**无 cwd / _cwd 属性**（真进程不
    记录工作目录——SEE-1468 M0a 缺陷 2 根因），逐请求回 kill verdict，
    并记录全部请求行供 ir_file 形态断言。"""

    def __init__(self, case_name: str):
        self.case_name = case_name
        self.requests: list[str] = []
        self.stdin = self
        self.stdout = self
        # 故意不设 cwd/_cwd：与真实 subprocess.Popen 对象同形
        assert not hasattr(self, "cwd") and not hasattr(self, "_cwd")

    def write(self, line: str) -> None:
        self.requests.append(line)

    def flush(self) -> None:
        pass

    def readline(self) -> str:
        req = json.loads(self.requests[-1])
        if req["mutant_id"] == "exempt_baseline":
            # F-C 基线请求：绿 verdict（单 case fixture，executed=1 守卫）
            return json.dumps({
                "mutant_id": req["mutant_id"], "rc": 0, "executed": 1,
                "failing": [], "ops_version": OPS_VERSION}) + "\n"
        return json.dumps({
            "mutant_id": req["mutant_id"], "rc": 1,
            "executed": 1, "failing": [self.case_name],
            "ops_version": OPS_VERSION}) + "\n"

    def close(self) -> None:
        pass








# ---------- F-C：mutate 基线绿哨兵（harness 缺失形态） ----------





# ---------- F-E：types↔Examples 列对齐 parse 门 ----------





def _tmp_feature(text: str, project):
    from tests.unit.gherkin_fixtures import write_feature
    import uuid
    stem = f"ghost_{uuid.uuid4().hex[:6]}"
    return write_feature(project, stem, text)


def _tmp_project():
    from tests.unit.gherkin_fixtures import make_addon_project
    from pathlib import Path
    import tempfile
    return make_addon_project(Path(tempfile.mkdtemp()) / "proj",
                              features={})


def test_mutate_baseline_green_runs_mutant_rounds_once(
        project: Path, tmp_path: Path) -> None:
    """F-C 性能形态：基线轮每 key 恰一次（非每 mutant 一次）——GUT 调用数
    = 1 基线 + mutants 轮数。"""
    suite = _compile(project, tmp_path)
    import godot_qa_toolkit.gherkin.mutate_runner as mr
    calls = {"n": 0}

    def fake_run(*a, **k):
        argv_s = " ".join(str(x) for x in (a[0] if a else []))
        if "validator.gd" in argv_s:
            from tests.unit.gherkin_fixtures import fake_validator_process
            return fake_validator_process()
        calls["n"] += 1

        class R:
            pass
        R.returncode = 1 if calls["n"] > 1 else 0  # 基线绿，mutant 全挂
        R.stdout = ("* test_s_000_00\n  [Passed]\n" if calls["n"] == 1
                    else "* test_s_000_00\n  [Failed]\n")
        R.stderr = ""
        return R()
    mr.subprocess.run = fake_run
    result = run_mutate(project, suite.feature_key)
    assert result["ok"] is True and result["summary"]["killed"] >= 1
    assert calls["n"] == 1 + result["summary"]["mutants"]


def test_ghost_types_declaration_is_parse_error() -> None:
    """F-E 对抗：`# types:` 声明了 Examples 没有的列 = parse error（编译
    面收口 run 静默绿的 fail-open 形态）。"""
    with pytest.raises(GherkinSyntaxError,
                       match="no matching Examples column"):
        parse("Feature: F\n  Scenario Outline: s\n    Then hp is <hp>\n"
              "    # types: <hp>:int, <ghost>:float_near:0.0001\n"
              "    Examples:\n      | hp |\n      | 7 |\n")


def test_ghost_types_declaration_compile_contract() -> None:
    """F-E 端到端：ghost 声明经 CLI compile → ok:false（JSON 契约面）。"""
    project = _tmp_project()
    suite, error = compile_feature(
        _tmp_feature("Feature: F\n  Scenario Outline: s\n    Then hp is <hp>\n"
                     "    # types: <hp>:int, <ghost>:int\n"
                     "    Examples:\n      | hp |\n      | 7 |\n",
                     project),
        project, write=False)
    assert suite is None and error is not None
    assert "no matching Examples column" in error["reason"]


def test_non_exempt_no_mutants_still_run_error(project: Path,
                                               tmp_path: Path) -> None:
    """无豁免、零绑定面：no mutants run_error 语义不变。"""
    _compile(project, tmp_path,
             "Feature: E\n  Scenario: s\n    Given a\n", name="empty")
    with pytest.raises(GherkinRunError, match="no mutants generated"):
        run_mutate(project, "empty")
