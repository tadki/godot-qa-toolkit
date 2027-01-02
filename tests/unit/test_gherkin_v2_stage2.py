"""test_gherkin_v2_see1468 中段簇（逐字搬移，SEE-1831②）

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

def test_float_near_non_numeric_cell_yields_nothing() -> None:
    m = mutate_case(_case({"x": "abc"}, {"x": "float_near:0.5"}))
    assert [x for x in m if x.target == "x"] == []

def test_not_contains_flips_to_contains() -> None:
    # F1 裁定（QA 反例：4.6.2 find("")==-1，退化空串算子恒存活）：
    # 语义翻转算子——载荷不变（original==mutated），kind=not_contains_flip
    # 经 _mutated_ir 落 mutated_not_contains 通道，基线绿 ⇒ actual 真不含
    # needle ⇒ 翻转 contains 断言必假 = 确定性 kill（与检查惯用法无关）。
    m = mutate_case(_case({"frag": "deleted"}, {"frag": "not_contains"}))
    assert len(m) == 1
    assert m[0].kind == "not_contains_flip"
    assert m[0].original == m[0].mutated == "deleted"
    assert "flip" in m[0].rationale

def test_mutated_ir_flip_channel_scoped_and_payload_free() -> None:
    """F1 翻转通道：mutated_not_contains 只落指名 case、载荷逐字段不变
    （变语义不变载荷；通道被剥离 = survived 打回，不静默）。"""
    from godot_qa_toolkit.gherkin.mutate_runner import _mutated_ir
    ir = {"ops_version": OPS_VERSION, "feature": "F", "source_path": "s",
          "cases": [
              {"test_name": "test_a_000_00", "values": {"frag": "x"},
               "types": {"frag": "not_contains"}, "steps": [],
               "then_unchanged": []},
              {"test_name": "test_b_000_00", "values": {"frag": "y"},
               "types": {"frag": "not_contains"}, "steps": [],
               "then_unchanged": []},
          ]}
    (mutant,) = [m for m in mutate_ir(ir)
                 if m.case_test_name == "test_a_000_00"]
    out = _mutated_ir(ir, mutant)
    assert out["cases"][0]["mutated_not_contains"] == ["frag"]
    assert "mutated_not_contains" not in out["cases"][1], "只动指名 case"
    assert out["cases"][0]["values"]["frag"] == "x", "翻转不动载荷"

def test_in_set_degenerates_to_collapsed_set() -> None:
    m = mutate_case(_case({"modes": "normal,stun"}, {"modes": "in_set"}))
    assert len(m) == 1
    assert m[0].mutated == "" and m[0].kind == "in_set"

def test_signal_count_pm1() -> None:
    m = {x.mutated for x in mutate_case(
        _case({"n": "2"}, {"n": "signal_count"})) if x.kind == "signal_count"}
    assert m == {"1", "3"}

def test_exempt_case_skips_typed_keeps_unchanged() -> None:
    case = _case({"hp": "10", "left": "7"},
                 {"hp": "int", "left": "numeric"},
                 then_unchanged=["world.tick"], mutation_exempt=True)
    m = mutate_case(case)
    assert [x.kind for x in m] == ["unchanged"], \
        "exempt case: typed 矩阵豁免，unchanged 基线污染探针照跑（exempt≠skip）"

def test_exempt_ir_end_to_end_no_typed_mutants(project: Path,
                                               tmp_path: Path) -> None:
    suite = _compile(project, tmp_path, _exempt_feature())
    mutants = mutate_ir(suite.ir)
    assert [m.kind for m in mutants] == []

def test_generated_suite_awaits_run_step(project: Path, tmp_path: Path) -> None:
    suite = _compile(project, tmp_path)
    body = suite.generated_gd
    assert "await harness.run_step(step, case)" in body, \
        "/2 调用约定：生成测试对 run_step 全量 await（同步 harness 透传）"
    assert "await _run_case(_harness, case)" in body
    assert "await _run_case_by_name(" in body, \
        "GUT 测试方法协程化（GUT 9.x 原生支持 await 测试方法）"

def test_worker_awaits_run_step_with_drive_loop(project: Path,
                                                tmp_path: Path) -> None:
    suite = _compile(project, tmp_path)
    worker = suite.worker_gd
    assert "await harness.run_step(step, case)" in worker
    assert "await _run_case(harness, case, baselines)" in worker
    assert "func _drive() -> void:" in worker, \
        "_init 不可 await：NDJSON 循环迁入 fire-and-forget 协程"
    assert "\n\t_drive()" in worker, \
        "_init 必须真正起驱 _drive 循环（def 在场 ≠ 调用在场）"
    assert "await _run_mutant(harness, req)" in worker

def test_worker_drive_has_first_frame_barrier(project: Path,
                                              tmp_path: Path) -> None:
    """F-D：-s 裸 SceneTree 中 autoload 首帧后才挂载——_drive() 入口必须先
    经首帧屏障（await process_frame）再做 smoke_check，否则依赖 autoload
    的 harness 恒 false → 每 mutant run_error（worker 通道唯一已知时序面）。"""
    suite = _compile(project, tmp_path)
    worker = suite.worker_gd
    drive_head = worker.split("func _drive() -> void:", 1)[1]
    # 屏障必须是 _drive 的首个语句（注释行允许在前）。
    first_stmt = next(
        ln.strip() for ln in drive_head.splitlines()
        if ln.strip() and not ln.strip().startswith("#"))
    assert first_stmt == "await process_frame", \
        f"_drive() 首语句必须是首帧屏障，实际: {first_stmt!r}"

    # §SPEC-035（D1）：mutant 间必须泵帧——同步 harness 链路里 await 全部
    # 透传时 NDJSON 循环永不交还主循环，UI 场景消息跨 mutant 积压 → 消息
    # 队列溢出 → SIGSEGV（KOL vendor_pricing 24 run_errors 实证）。
    assert "await process_frame" in drive_head.split(
        "await _run_mutant(harness, req)", 1)[1], \
        "_drive() 每个 mutant verdict 后必须 await process_frame 泵帧"
    assert "\t\tawait process_frame" in worker, \
        "_run_mutant 每个 case reset 后必须泵帧（同 §SPEC-035 论证）"

def test_old_major_manifest_run_side_rejected(project: Path,
                                              tmp_path: Path) -> None:
    """schema 键集/调用约定变更 = major bump；旧 manifest 在 run 侧
    replay_check 严格相等校验下 run_error（既有 fail-fast 机制承载）。"""
    suite = _compile(project, tmp_path)
    man_path = project / "gherkin/generated" / f"{suite.feature_key}.manifest.json"
    manifest = json.loads(man_path.read_text(encoding="utf-8"))
    manifest["ops_version"] = "see1426-accept/1"
    man_path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(GherkinRunError, match="ops_version"):
        replay_check(project, suite.feature_key)

def test_ops_version_is_major_2() -> None:
    assert OPS_VERSION == "see1468-gherkin/2"

def test_pure_exempt_feature_runs_baseline_not_error(project: Path,
                                                     tmp_path: Path) -> None:
    """纯豁免特性（零 mutants）：不再触发 no-mutants run_error，走
    exempt_verified 基线执行收口。"""
    suite = _compile(project, tmp_path, EXEMPT_FEATURE, name="pure_exempt")
    (test_name,) = _manifest_test_names(project, suite.feature_key)
    _fake_gut(f"* {test_name}\n  [Passed]\n", returncode=0)
    result = run_mutate(project, suite.feature_key)
    assert result["ok"] is True
    assert result["summary"]["mutants"] == 0
    assert result["summary"]["exempt_cases"] == 1
    assert result["summary"]["exempt_results"] == [
        {"test_name": test_name, "scenario": "probe <n>",
         "status": "exempt_verified"}]

def test_exempt_cases_matches_grep_count(project: Path, tmp_path: Path) -> None:
    """V4 机器判据：summary.exempt_cases == 源 .feature 指令行 grep 计数。"""
    suite = _compile(project, tmp_path, MIXED_FEATURE, name="mixed")
    source = Path(suite.ir["source_path"]).read_text(encoding="utf-8")
    grep_count = source.count("# mutation: exempt")
    _fake_gut("* test_everything\n  [Passed]\n", returncode=0)
    result = run_mutate(project, suite.feature_key)
    assert result["summary"]["exempt_cases"] == grep_count == 1

def test_exempt_baseline_green_then_mutant_rounds(project: Path,
                                                  tmp_path: Path) -> None:
    """混合特性：基线轮先行（绿）→ mutant 轮照常；exempt 字段在册。"""
    suite = _compile(project, tmp_path, MIXED_FEATURE, name="mixed")
    names = _manifest_test_names(project, suite.feature_key)
    exempt_name, numeric_name = names[0], names[1]
    # 基线轮与每轮 mutant 全挂 numeric case（kill）——基线轮的输出必须绿
    # 才能进 mutant 轮，所以用可区分的调用序：第一轮绿，后续全挂。
    import godot_qa_toolkit.gherkin.mutate_runner as mr
    calls = {"n": 0}

    def fake_run(*a, **k):
        argv_s = " ".join(str(x) for x in (a[0] if a else []))
        if "validator.gd" in argv_s:
            from tests.unit.gherkin_fixtures import fake_validator_process
            return fake_validator_process()
        class R:
            pass
        calls["n"] += 1
        if calls["n"] == 1:
            R.returncode = 0
            R.stdout = f"* {exempt_name}\n  [Passed]\n* {numeric_name}\n  [Passed]\n"
        else:
            R.returncode = 1
            R.stdout = f"* {exempt_name}\n  [Passed]\n* {numeric_name}\n  [Failed]\n"
        R.stderr = ""
        return R()
    mr.subprocess.run = fake_run
    result = run_mutate(project, suite.feature_key)
    assert result["ok"] is True
    assert calls["n"] >= 2, "基线轮之后仍有 mutant 轮"
    assert result["summary"]["exempt_cases"] == 1
    assert result["summary"]["exempt_results"][0]["status"] == "exempt_verified"
    assert result["summary"]["killed"] >= 1
    # str cell（exempt 场景）零 typed mutants：矩阵只含 numeric ±1×2。
    assert result["summary"]["mutants"] == 2

def test_exempt_baseline_red_fails_fast(project: Path, tmp_path: Path) -> None:
    """未变异基线挂 = 特性先于变异就红：fail-fast 跳过 mutant 轮，
    run_error 计入门禁，ok:false。"""
    suite = _compile(project, tmp_path, MIXED_FEATURE, name="mixed")
    names = _manifest_test_names(project, suite.feature_key)
    import godot_qa_toolkit.gherkin.mutate_runner as mr
    calls = {"n": 0}

    def fake_run(*a, **k):
        argv_s = " ".join(str(x) for x in (a[0] if a else []))
        if "validator.gd" in argv_s:
            from tests.unit.gherkin_fixtures import fake_validator_process
            return fake_validator_process()
        class R:
            pass
        calls["n"] += 1
        R.returncode = 1
        R.stdout = f"* {names[0]}\n  [Failed]\n"
        R.stderr = ""
        return R()
    mr.subprocess.run = fake_run
    result = run_mutate(project, suite.feature_key)
    assert result["ok"] is False
    assert calls["n"] == 1, "基线红后 mutant 轮必须被跳过"
    assert result["summary"]["exempt_baseline_failed"] is True
    assert result["summary"]["exempt_results"][0]["status"].startswith(
        "run_error:")
    assert result["summary"]["killed"] == 0 and result["summary"]["survived"] == 0

def test_exempt_baseline_absent_from_stream_is_run_error(
        project: Path, tmp_path: Path) -> None:
    """基线轮测试流缺失该 case = 执行链可疑 → run_error（不在场不记绿）。"""
    suite = _compile(project, tmp_path, MIXED_FEATURE, name="mixed")
    names = _manifest_test_names(project, suite.feature_key)
    # 基线轮只跑了 numeric case，exempt case 不在流里。
    _fake_gut(f"* {names[1]}\n  [Passed]\n", returncode=0)
    result = run_mutate(project, suite.feature_key)
    assert result["ok"] is False
    assert "absent from executed test stream" in \
        result["summary"]["exempt_results"][0]["status"]

def test_pure_exempt_baseline_red_is_run_error(project: Path,
                                               tmp_path: Path) -> None:
    suite = _compile(project, tmp_path, EXEMPT_FEATURE, name="pure_exempt")
    (test_name,) = _manifest_test_names(project, suite.feature_key)
    _fake_gut(f"* {test_name}\n  [Failed]\n", returncode=1)
    result = run_mutate(project, suite.feature_key)
    assert result["ok"] is False
    assert result["summary"]["run_errors"] >= 1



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
