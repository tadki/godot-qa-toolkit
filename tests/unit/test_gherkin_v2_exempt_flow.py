"""test_gherkin_v2_see1468 后段簇（逐字搬移，SEE-1831②）

SEE-1468 M0a — accept /2 契约扩展单测（定案 §2 四目标）。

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

def _case(values: dict, types: dict, **kw) -> dict:
    return {"test_name": "test_c_000_00", "values": values, "types": types,
            "steps": [{"keyword": "Then", "text": "t", "line": 1}],
            "then_unchanged": [], **kw}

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

def _stub_preflight(monkeypatch):
    """SEE-1624：worker 通道测试不涉预检——stub 掉 validator 拉起阶段的 validator 拉起（真实 Godot 进程不进单元测试）。"""
    import godot_qa_toolkit.gherkin.addon as _addon
    monkeypatch.setattr(_addon, "run_validator_preflight",
                        lambda root, **k: {"ok": True})
    import godot_qa_toolkit.gherkin.mutate_runner as _mr
    monkeypatch.setattr(_mr, "run_validator_preflight",
                        lambda root, **k: {"ok": True})


def test_worker_pure_exempt_baseline_verified(project: Path, tmp_path: Path,
                                              monkeypatch) -> None:
    _stub_preflight(monkeypatch)
    suite = _compile(project, tmp_path, EXEMPT_FEATURE, name="pure_exempt")
    (test_name,) = _manifest_test_names(project, suite.feature_key)
    _arm_worker_baseline(monkeypatch, {
        "mutant_id": "exempt_baseline", "rc": 0, "executed": 1,
        "failing": [], "ops_version": OPS_VERSION})
    result = run_mutate(project, suite.feature_key, use_worker=True)
    assert result["ok"] is True
    assert result["summary"]["exempt_results"][0]["status"] == "exempt_verified"
    assert result["summary"]["worker"] is True

def test_worker_exempt_baseline_count_mismatch_raises(
        project: Path, tmp_path: Path, monkeypatch) -> None:
    _stub_preflight(monkeypatch)
    """worker 基线 executed 计数 ≠ case 总数 = 执行链失真（哨兵②同构）。"""
    suite = _compile(project, tmp_path, EXEMPT_FEATURE, name="pure_exempt")
    _arm_worker_baseline(monkeypatch, {
        "mutant_id": "exempt_baseline", "rc": 0, "executed": 0,
        "failing": [], "ops_version": OPS_VERSION})
    with pytest.raises(GherkinRunError, match="execution chain untrusted"):
        run_mutate(project, suite.feature_key, use_worker=True)

def test_worker_exempt_baseline_failing_case_recorded(
        project: Path, tmp_path: Path, monkeypatch) -> None:
    _stub_preflight(monkeypatch)
    suite = _compile(project, tmp_path, MIXED_FEATURE, name="mixed")
    names = _manifest_test_names(project, suite.feature_key)
    _arm_worker_baseline(monkeypatch, {
        "mutant_id": "exempt_baseline", "rc": 1, "executed": 2,
        "failing": [names[0]], "ops_version": OPS_VERSION})
    result = run_mutate(project, suite.feature_key, use_worker=True)
    assert result["ok"] is False
    assert result["summary"]["exempt_baseline_failed"] is True
    assert result["summary"]["exempt_results"][0]["status"].startswith(
        "run_error:")

def test_str_numeric_shaped_cell_stays_exempt() -> None:
    """str 豁免不分 cell 形态：数字形 label 不得落入 untyped 数值算子
    （Owner 裁决 3 完整语义——str 恒零变异，与 cell 内容形态无关）。"""
    m = mutate_case(_case({"label": "123"}, {"label": "str"}))
    assert [x for x in m if x.target == "label"] == []

def test_str_cell_value_still_delivered_to_assertion_face(
        project: Path, tmp_path: Path) -> None:
    """str 在场性探针（/2 残差③）：豁免变异 ≠ 豁除断言——str cell 值
    仍在 IR values 断言数据面（check_expectations 输入）上，交付轮照常
    核对；豁免基线轮执行的就是这份 case。"""
    suite = _compile(
        project, tmp_path,
        "Feature: F\n  Scenario Outline: s\n    Then label is <label>\n"
        "    # types: <label>:str\n    Examples:\n      | label |\n"
        "      | King |\n", name="str_face")
    case = suite.ir["cases"][0]
    assert case["values"]["label"] == "King"
    assert case["types"]["label"] == "str"

def test_exempt_cases_dedup_across_outline_rows(project: Path,
                                                tmp_path: Path) -> None:
    """V4 判据语义：exempt_cases 按 scenario 去重——Outline 多行展开不
    放大计数，恒等于源文件指令行 grep 计数。"""
    suite = _compile(project, tmp_path, MULTI_ROW_EXEMPT_FEATURE,
                     name="multi_row")
    names = _manifest_test_names(project, suite.feature_key)
    source = Path(suite.ir["source_path"]).read_text(encoding="utf-8")
    _fake_gut("".join(f"* {n}\n  [Passed]\n" for n in names), returncode=0)
    result = run_mutate(project, suite.feature_key)
    assert result["summary"]["exempt_cases"] == source.count(
        "# mutation: exempt") == 1

@pytest.mark.parametrize("literal", ["True", "FALSE"])
def test_bool_literal_case_insensitive_accepted(literal: str) -> None:
    f = parse("Feature: F\n  Scenario Outline: s\n    Then ok is <ok>\n"
              "    # types: <ok>:bool\n"
              f"    Examples:\n      | ok |\n      | {literal} |\n")
    assert f.scenarios[0].types["ok"] == "bool"

def test_signal_count_negative_cell_rejected() -> None:
    with pytest.raises(GherkinSyntaxError, match="non-negative"):
        parse("Feature: F\n  Scenario Outline: s\n    Then n is <n>\n"
              "    # types: <n>:signal_count\n"
              "    Examples:\n      | n |\n      | -1 |\n")

def test_exempt_baseline_empty_stream_is_run_error(project: Path,
                                                   tmp_path: Path) -> None:
    """基线轮 rc=0 但无测试流 = 执行链不可信（哨兵同构）→ GherkinRunError。"""
    _compile(project, tmp_path, EXEMPT_FEATURE, name="pure_exempt")
    _fake_gut("Godot Engine v4.6.2.stable.official banner only\n",
              returncode=0)
    with pytest.raises(GherkinRunError,
                       match="no test stream in baseline"):
        run_mutate(project, "pure_exempt")

def test_exempt_baseline_launch_failure_raises(project: Path,
                                               tmp_path: Path) -> None:
    """基线轮 Godot 启动失败特征在场且无测试流 → GherkinRunError（不静默
    落入 baseline_failed 契约面）。"""
    _compile(project, tmp_path, EXEMPT_FEATURE, name="pure_exempt")
    _fake_gut("ERROR: Attempt to open script 'res://x.gd' resulted in "
              "error 'File not found'.\n", returncode=1)
    with pytest.raises(GherkinRunError,
                       match="launch failed on baseline"):
        run_mutate(project, "pure_exempt")

def test_worker_exempt_baseline_skips_multi_noise_lines(
        project: Path, tmp_path: Path, monkeypatch) -> None:
    suite = _compile(project, tmp_path, EXEMPT_FEATURE, name="pure_exempt")
    _arm_worker_baseline_io(monkeypatch, _NoisyBaselineWorkerIO({
        "mutant_id": "exempt_baseline", "rc": 0, "executed": 1,
        "failing": [], "ops_version": OPS_VERSION}))
    result = run_mutate(project, suite.feature_key, use_worker=True)
    assert result["ok"] is True
    assert result["summary"]["exempt_results"][0]["status"] == "exempt_verified"

def test_worker_exempt_baseline_ops_version_mismatch_raises(
        project: Path, tmp_path: Path, monkeypatch) -> None:
    """基线 verdict ops_version ≠ 本侧 = 通道失真 → GherkinRunError（与
    mutant 轮同档哨兵）。"""
    suite = _compile(project, tmp_path, EXEMPT_FEATURE, name="pure_exempt")
    _arm_worker_baseline(monkeypatch, {
        "mutant_id": "exempt_baseline", "rc": 0, "executed": 1,
        "failing": [], "ops_version": "see1426-accept/1"})
    with pytest.raises(GherkinRunError, match="ops_version mismatch"):
        run_mutate(project, suite.feature_key, use_worker=True)

def test_worker_exempt_baseline_run_error_raises(
        project: Path, tmp_path: Path, monkeypatch) -> None:
    """基线 verdict 自带 run_error = 执行链失败 → GherkinRunError，不落
    exempt_verified。"""
    suite = _compile(project, tmp_path, EXEMPT_FEATURE, name="pure_exempt")
    _arm_worker_baseline(monkeypatch, {
        "mutant_id": "exempt_baseline", "rc": 1, "executed": 1,
        "failing": [],
        "run_error": "harness unavailable or smoke_check failed",
        "ops_version": OPS_VERSION})
    with pytest.raises(GherkinRunError,
                       match="exempt baseline worker run_error"):
        run_mutate(project, suite.feature_key, use_worker=True)

def test_worker_real_popen_shape_resolves_ir_file_against_root(
        project: Path, tmp_path: Path, monkeypatch) -> None:
    """缺陷 2 回归钉：真 Popen 形态（无 cwd 属性）下，请求行 ir_file 必须
    是 res://<项目根相对> 形态——旧嗅探实现落 Path("/") 把绝对 ir_file
    拼成 res://home/...（worker FileAccess 不可读 → 全量 run_error，
    实机 33 run_errors 形态）。"""
    suite = _compile(project, tmp_path)
    (case_name,) = _manifest_test_names(project, suite.feature_key)
    fake = _RealPopenShapeWorkerIO(case_name)
    import godot_qa_toolkit.gherkin.mutate_runner as mr
    monkeypatch.setattr(mr, "spawn_worker_engine", lambda *a, **k: fake)
    result = run_mutate(project, suite.feature_key, use_worker=True)
    assert result["ok"] is True, "全 kill 判定链不应有 run_error"
    assert result["summary"]["run_errors"] == 0
    assert fake.requests, "worker 必须真实收到请求行"
    root = project.resolve()
    for line in fake.requests:
        ir_file = json.loads(line)["ir_file"]
        assert ir_file.startswith("res://"), \
            f"ir_file 必须走 res:// 形态（项目根锚定）：{ir_file}"
        assert "res://home/" not in ir_file and "res://tmp" not in ir_file, \
            f"res:// 后不得拼绝对路径（旧缺陷形态）：{ir_file}"
        assert (root / ir_file.removeprefix("res://")).resolve().is_relative_to(root), \
            f"res:// 相对形态必须锚定项目根：{ir_file}"

def test_run_failure_reason_carries_fail_test_message(
        project: Path, tmp_path: Path, monkeypatch) -> None:
    """F3'/F3：真机 ANSI 色码形态（含 KOL 本体的 [Failed] 明细行带色码）下
    fail_test 明细接进 reason——解析入口统一剥 ANSI，^ 锚正则不放宽。"""
    suite = _compile(project, tmp_path)
    from godot_qa_toolkit.gherkin import run as run_mod
    (tn,) = _manifest_test_names(project, suite.feature_key)

    def fake_run(*a, **k):
        argv_s = " ".join(str(x) for x in (a[0] if a else []))
        if "validator.gd" in argv_s:
            from tests.unit.gherkin_fixtures import fake_validator_process
            return fake_validator_process()
        class R:
            returncode = 1
            # 真机形态（Revy F3' 实证 repr）：明细行首 \x1b[31m、消息前 \x1b[0m。
            stdout = (f"* {tn}\n\x1b[31m    [Failed]:  \x1b[0m"
                      "expectation check failed: left: expected 8, actual 7\n")
            stderr = ""
        return R()
    monkeypatch.setattr(run_mod.subprocess, "run", fake_run)
    result = run_suite(project, suite.feature_key)
    (f,) = result["failures"]
    assert f["reason"] == ("generated gherkin test failed: expectation "
                           "check failed: left: expected 8, actual 7")
    assert f["detail"] == ("expectation check failed: left: expected 8, "
                           "actual 7")

def test_ansi_strip_dual_form_before_never_after_always() -> None:
    """F3' 双形态钉：剥前 ^ 锚正则恒不命中（提取空/计数 0），剥后完整
    命中——证明修复生效于净化入口而非正则放宽。"""
    from godot_qa_toolkit.gherkin.run import (_count_executed_tests,
                                             _failure_details, _strip_ansi)
    raw = ("\x1b[0m* test_s_000_00\n"
           "\x1b[31m    [Failed]:  \x1b[0mno harness binding for step: x\n")
    assert _failure_details(raw) == {}, "剥前 detail 提取必须为空（反例形态）"
    assert _count_executed_tests(raw) == 0, "剥前计数必须为 0（反例形态）"
    clean = _strip_ansi(raw)
    assert _failure_details(clean) == {
        "test_s_000_00": "no harness binding for step: x"}
    assert _count_executed_tests(clean) == 1
    assert "\x1b" not in clean

def test_mutate_harness_missing_baseline_red_is_run_error(
        project: Path, tmp_path: Path) -> None:
    """F-C 对抗：harness 缺失 → 未变异基线全红 → run_error 合同（killed 0），
    不得落 kill 归因恒满足的 hollow all-killed 形态。"""
    suite = _compile(project, tmp_path)  # fixture 无 addons/gqt_accept 接线
    (tn,) = _manifest_test_names(project, suite.feature_key)
    import godot_qa_toolkit.gherkin.mutate_runner as mr

    def fake_run(*a, **k):
        argv_s = " ".join(str(x) for x in (a[0] if a else []))
        if "validator.gd" in argv_s:
            from tests.unit.gherkin_fixtures import fake_validator_process
            return fake_validator_process()
        class R:
            returncode = 1
            stdout = (f"* {tn}\n  [Failed]: gherkin harness unavailable "
                      "(res://addons/gqt_accept/harness.gd missing)\n")
            stderr = ""
        return R()
    mr.subprocess.run = fake_run
    result = run_mutate(project, suite.feature_key)
    assert result["ok"] is False
    assert result["summary"]["killed"] == 0, "基线红必须压掉全部 kill 判定"
    assert result["summary"]["run_errors"] >= 1, \
        "基线红必须以 run_error 显式失败（逐挂 case 具名）"
    assert result["summary"]["survived"] == 0
    assert all("unmutated baseline round failed" in f["reason"]
               for f in result["failures"])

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


FEATURE = """Feature: F
  Scenario Outline: s
    Then hp is <left>
    # types: <hp>:int, <left>:numeric
    Examples:
      | hp | left |
      | 10 | 7    |
"""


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
