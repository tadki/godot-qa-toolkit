"""SEE-1426 P2b — gherkin compile/run 单测（§SPEC-1426-06/07/08/09）。

golden-file（IR/生成产物快照）、三件哈希绑定重放校验（手改 generated/IR →
run_error）、归因 manifest 中文场景名、冒烟自检连接（harness smoke_check
失败 → run_error 判据面）、unchanged 槽进 IR。godot 真实 headless 执行
由 QA 实机复验（§SPEC-1426-10），本套件 mock 子进程。
"""


from __future__ import annotations

import json  # gazelle:include_dep //:cli_subproc_py_info
from pathlib import Path

import pytest

from godot_qa_toolkit.gherkin import OPS_VERSION
from godot_qa_toolkit.gherkin.compile import compile_feature
from godot_qa_toolkit.gherkin.run import GherkinRunError, replay_check, run_suite


def _schema_ensure(project: Path) -> None:
    """SEE-1624：compile 前置 schema 握手 + run/mutate 预检 validator——
    夹具补最小合法 schema.json 与可通过 V 检查的 validator.gd stub。"""
    from tests.unit.gherkin_fixtures import VALID_SCHEMA, VALIDATOR_OK_GD
    import json as _json
    s = project / "addons" / "gqt_gherkin" / "schema.json"
    if not s.is_file():
        s.parent.mkdir(parents=True, exist_ok=True)
        s.write_text(_json.dumps(VALID_SCHEMA), encoding="utf-8")
    v = project / "addons" / "gqt_gherkin" / "validator.gd"
    if not v.is_file():
        v.write_text(VALIDATOR_OK_GD, encoding="utf-8")




FEATURE = """Feature: 生命值扣减
  Scenario Outline: 受到 <dmg> 点伤害
    Given hero hp is <hp>
    When hero takes <dmg> damage
    Then hero hp is <left>

    # types: <hp>:int, <dmg>:int, <left>:numeric
    Examples:
      | hp | dmg | left |
      | 10 | 3   | 7    |
      | 20 | 20  | 0    |
"""

PLAIN_FEATURE = """Feature: 纯场景
  Scenario: 简单通过
    Given world exists
"""


@pytest.fixture()
def project(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    (root / "addons" / "gut").mkdir(parents=True)
    (root / "addons" / "gut" / "gut_cmdln.gd").write_text("# gut stub\n")
    from tests.unit.gherkin_fixtures import ensure_addon_metadata
    ensure_addon_metadata(root)
    return root


def _compile(project: Path, tmp_path: Path, feature: str = FEATURE,
             write: bool = True):
    f = (project / "addons" / "gqt_gherkin" / "features" /
         "demo.feature")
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
    return compile_feature(f, project, write=write)


# ---------- compile ----------

def test_compile_ir_shape_and_version(project: Path, tmp_path: Path) -> None:
    suite, error = _compile(project, tmp_path, write=False)
    assert error is None
    ir = suite.ir
    assert ir["ops_version"] == OPS_VERSION
    assert ir["feature"] == "生命值扣减"
    assert len(ir["cases"]) == 2
    c0 = ir["cases"][0]
    assert c0["values"] == {"hp": "10", "dmg": "3", "left": "7"}
    assert c0["types"] == {"hp": "int", "dmg": "int", "left": "numeric"}
    assert c0["steps"][1]["text"] == "hero takes 3 damage"


def test_compile_generated_reads_ir_not_baked(project: Path, tmp_path: Path) -> None:
    suite, _ = _compile(project, tmp_path, write=False)
    # 数据驱动纪律：数字只出现在 IR JSON 字面量（cases_json）里，生成脚本
    # 断言逻辑不烤任何业务期望值。
    body = suite.generated_gd
    assert "IR_PATH" in body and "ops_version" in body
    assert "10" not in body.split("var cases")[0].split("const IR_PATH")[1]


def test_compile_generated_success_path_has_positive_assertion(
        project: Path, tmp_path: Path) -> None:
    # hollow-green 防线：成功路径零断言会被 GUT 判 [Risky] did not assert，
    # run 的 ok:true 失去行为证据面——每 case 必须在 fail_test 循环之后
    # 携带 errs 空正断言（顺序不可倒置：先逐条上报、再断言空集）。
    suite, _ = _compile(project, tmp_path, write=False)
    body = suite.generated_gd
    assert "assert_true(errs.is_empty()" in body, \
        "success path must carry a positive assertion (anti-Risky)"
    assert body.index("for e in errs:") < body.index("assert_true(errs.is_empty()"), \
        "error propagation must precede the positive assertion"


def test_compile_manifest_hash_binding(project: Path, tmp_path: Path) -> None:
    import hashlib
    suite, _ = _compile(project, tmp_path, write=False)
    m = suite.manifest
    assert m["ir_hash"] == hashlib.sha256(suite.ir_json.encode()).hexdigest()
    assert m["generated_hash"] == hashlib.sha256(
        suite.generated_gd.encode()).hexdigest()
    assert m["bindings"]["ir"] == m["ir_hash"]


def test_compile_attribution_chinese_names(project: Path, tmp_path: Path) -> None:
    suite, _ = _compile(project, tmp_path, write=False)
    names = [a["test_name"] for a in suite.manifest["attribution"]]
    assert len(set(names)) == len(names), "test names must be unique (归因不串)"
    assert all(n.startswith("test_") for n in names)
    assert suite.manifest["attribution"][0]["scenario"] == "受到 <dmg> 点伤害"


def test_write_layout_and_clean_then_generate(project: Path, tmp_path: Path) -> None:
    suite, error = _compile(project, tmp_path, write=True)
    assert error is None
    ir_file = project / "gherkin/ir" / f"{suite.feature_key}.json"
    gd_file = project / "gherkin/generated" / f"test_{suite.feature_key}.gd"
    man_file = project / "gherkin/generated" / f"{suite.feature_key}.manifest.json"
    assert ir_file.is_file() and gd_file.is_file() and man_file.is_file()
    # SEE-1665 §SPEC-001：默认 clean 只删能确认归属的本工具产物——调用方
    # 未知文件（无生成头/无 manifest 绑定）重编译后原样保留。
    stale = project / "gherkin/generated/stale.gd"
    stale.write_text("# stale\n")
    _compile(project, tmp_path, write=True)
    assert stale.exists()
    assert stale.read_text(encoding="utf-8") == "# stale\n"


def test_write_requires_gut(project: Path, tmp_path: Path) -> None:
    (project / "addons" / "gut" / "gut_cmdln.gd").unlink()
    _, error = _compile(project, tmp_path, write=True)
    assert error is not None and "GUT runner not found" in error["reason"]


def test_unchanged_slot_flows_into_ir(project: Path, tmp_path: Path) -> None:
    feature = FEATURE.replace(
        "    # types:", "    # unchanged: world.tick, player.gold\n    # types:")
    suite, error = _compile(project, tmp_path, feature, write=False)
    assert error is None
    assert suite.ir["cases"][0]["then_unchanged"] == ["world.tick", "player.gold"]


# ---------- replay 校验（tamper 必 run_error） ----------

def test_replay_tampered_ir_rejected(project: Path, tmp_path: Path) -> None:
    suite, _ = _compile(project, tmp_path, write=True)
    ir_file = project / "gherkin/ir" / f"{suite.feature_key}.json"
    ir = json.loads(ir_file.read_text(encoding="utf-8"))
    ir["cases"][0]["values"]["left"] = "999"
    ir_file.write_text(json.dumps(ir, ensure_ascii=False))
    with pytest.raises(GherkinRunError, match="IR hash mismatch"):
        replay_check(project, suite.feature_key)


def test_replay_tampered_generated_rejected(project: Path, tmp_path: Path) -> None:
    suite, _ = _compile(project, tmp_path, write=True)
    gd = project / "gherkin/generated" / f"test_{suite.feature_key}.gd"
    gd.write_text(gd.read_text(encoding="utf-8") + "\n# tampered\n")
    with pytest.raises(GherkinRunError, match="generated test hash mismatch"):
        replay_check(project, suite.feature_key)


def test_replay_missing_manifest_rejected(project: Path) -> None:
    with pytest.raises(GherkinRunError, match="manifest missing"):
        replay_check(project, "nope")


def test_run_gut_missing_is_run_error(project: Path, tmp_path: Path) -> None:
    suite, _ = _compile(project, tmp_path, write=True)
    (project / "addons/gut/gut_cmdln.gd").unlink()
    with pytest.raises(GherkinRunError, match="GUT runner not found"):
        run_suite(project, suite.feature_key)


def test_run_launch_failure_is_run_error(project: Path, tmp_path: Path,
                                         monkeypatch) -> None:
    suite, _ = _compile(project, tmp_path, write=True)
    from godot_qa_toolkit.gherkin import run as run_mod

    def fake_run(*a, **k):
        argv_s = " ".join(str(x) for x in (a[0] if a else []))
        if "validator.gd" in argv_s:
            from tests.unit.gherkin_fixtures import fake_validator_process
            return fake_validator_process()
        class R:
            returncode = 1
            stdout = "Godot Engine v4.6\nAttempt to open script file not found"
            stderr = ""
        return R()
    monkeypatch.setattr(run_mod.subprocess, "run", fake_run)
    with pytest.raises(GherkinRunError, match="launch failed|GUT"):
        run_suite(project, suite.feature_key)


def test_run_attributed_failures_contract(project: Path, tmp_path: Path,
                                          monkeypatch) -> None:
    suite, _ = _compile(project, tmp_path, write=True)
    from godot_qa_toolkit.gherkin import run as run_mod

    def fake_run(*a, **k):
        argv_s = " ".join(str(x) for x in (a[0] if a else []))
        if "validator.gd" in argv_s:
            from tests.unit.gherkin_fixtures import fake_validator_process
            return fake_validator_process()
        class R:
            returncode = 1
            tn = suite.manifest["attribution"][0]["test_name"]
            stdout = (f"* {tn}\n  [Failed]\n"
                      "* test_unattributable\n  [Failed]\n")
            stderr = ""
        return R()
    monkeypatch.setattr(run_mod.subprocess, "run", fake_run)
    result = run_suite(project, suite.feature_key)
    assert result["tool"] == "gherkin" and result["ok"] is False
    assert result["summary"]["replay_checked"] is True
    scenarios = {f["scenario"] for f in result["failures"]}
    assert "受到 <dmg> 点伤害" in scenarios, "归因必须对回中文场景名"
    assert any(f["scenario"] is None and "not attributable" in f["reason"]
               for f in result["failures"]), "无归因失败必须显式披露"


def test_run_ok_contract(project: Path, tmp_path: Path, monkeypatch) -> None:
    suite, _ = _compile(project, tmp_path, write=True)
    from godot_qa_toolkit.gherkin import run as run_mod

    def fake_run(*a, **k):
        argv_s = " ".join(str(x) for x in (a[0] if a else []))
        if "validator.gd" in argv_s:
            from tests.unit.gherkin_fixtures import fake_validator_process
            return fake_validator_process()
        class R:
            returncode = 0
            stdout = "* test_x [passed]\n"
            stderr = ""
        return R()
    monkeypatch.setattr(run_mod.subprocess, "run", fake_run)
    result = run_suite(project, suite.feature_key)
    assert result["ok"] is True and result["failures"] == []


# ---------- CLI 判据形态 ----------

def test_cli_accept_compile_contract(project: Path, tmp_path: Path) -> None:
    import subprocess, sys, os
    repo = Path(__file__).parents[2]
    f = ((project / "addons" / "gqt_gherkin" / "features") /
         "demo.feature")
    _schema_ensure(project)
    f.write_text(FEATURE, encoding="utf-8")
    env = dict(os.environ, PYTHONPATH=str(repo / "src"))
    # dry compile（无 --write）：只出 summary。
    r = subprocess.run(
        [sys.executable, "-m", "godot_qa_toolkit.cli","gherkin", "compile",
         str(f), "--project-root", str(project)],
        capture_output=True, text=True, env=env)
    out = json.loads(r.stdout)
    assert out["ok"] is True and out["summary"]["cases"] == 2
    assert out["summary"]["wrote"] == []
    # opt-in 写入：wrote 逐文件披露。
    r = subprocess.run(
        [sys.executable, "-m", "godot_qa_toolkit.cli","gherkin", "compile",
         str(f), "--project-root", str(project), "--write"],
        capture_output=True, text=True, env=env)
    out = json.loads(r.stdout)
    assert len(out["summary"]["wrote"]) == 4  # ir/generated/worker/manifest
    assert all(w.startswith("gherkin/") for w in out["summary"]["wrote"])
