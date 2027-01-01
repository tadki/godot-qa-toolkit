"""SEE-1769 §SPEC-013：等价账本 schema 不合法时，dry-run 与非 dry-run
两径都产出具名失败信封，不再因 `_core_setup` 返回形状错误抛解包异常。

判据（J-022）：
- 替身让 `equivalent.query_file` 抛 `EquivalenceLedgerError`；
- dry-run 与非 dry-run 两条路径都得到 exit 1、stdout 恰一个 JSON、
  `ok == false`、`failures[0].reason` 含具名原因，stderr 无 traceback；
- 修前红：基点上同一测试以解包错误（ValueError: not enough values）
  失败，不是信封——实跑确认，不留静态推断。
"""


from __future__ import annotations

from godot_qa_toolkit.mutation import runner_batch  # noqa: E402,F401 — SEE-1831② 补丁宿主随定义模块（E4a 可见）

import os
import subprocess
import sys
from pathlib import Path
import godot_qa_toolkit.gutexec.cold as _gqt_cold
from tests.support.gut_leg_fake import wrap_gut_fake as _wrap_gut_fake

REPO = Path(__file__).parents[2]
SRC = REPO / "src"

TARGET_SRC = (
    "extends RefCounted\n"
    "\n"
    "\n"
    "func work(n: int) -> int:\n"
    "\tvar acc = 0\n"
    "\tfor i in range(n):\n"
    "\t\tacc += i\n"
    "\treturn acc\n"
)


def _project(tmp_path: Path) -> Path:
    proj = tmp_path / "proj"
    (proj / "addons" / "gut").mkdir(parents=True)
    (proj / "addons" / "gut" / "gut_cmdln.gd").write_text("# gut\n",
                                                          encoding="utf-8")
    proj.mkdir(exist_ok=True)
    target = proj / "calc.gd"
    target.write_text(TARGET_SRC, encoding="utf-8")
    (proj / "tests").mkdir(exist_ok=True)
    (proj / "tests" / "test_ok.gd").write_text("extends GutTest\n",
                                               encoding="utf-8")
    return proj


def _ledger_boom(monkeypatch) -> None:
    """替身：账本装载抛 schema 不合法的具名错误（`_core_setup` 的
    `query_file` 询问点）。"""
    from godot_qa_toolkit.mutation import equivalent

    def boom(*args, **kwargs):
        raise equivalent.EquivalenceLedgerError(
            ".gqt-equivalents.json schema mismatch: expected object with "
            "schema='gqt-equivalents/1' and an 'entries' list")

    monkeypatch.setattr(equivalent, "query_file", boom)


def _run_core(tmp_path: Path, *, dry_run: bool, monkeypatch):
    from godot_qa_toolkit.mutation import runner as mrunner

    proj = _project(tmp_path)
    _ledger_boom(monkeypatch)
    # 干掉 GUT 路径：两径都必须在引擎拉起前具名失败。
    monkeypatch.setattr(_gqt_cold, "run_once",
                        _wrap_gut_fake(lambda *a, **k: (_ for _ in ()).throw(
                            AssertionError("engine must not be launched"))))
    return runner_batch.run_mutation(
        str(proj / "calc.gd"), str(proj), budget=5, timeout_s=60,
        dry_run=dry_run)


def test_dry_run_returns_named_setup_error(tmp_path, monkeypatch) -> None:
    result = _run_core(tmp_path, dry_run=True, monkeypatch=monkeypatch)
    assert result["tool"] == "mutation"
    assert result["ok"] is False
    assert result["summary"]["run_error"] is True, result["summary"]
    assert "equivalence ledger" in result["summary"]["error"], result
    assert result["failures"][0]["reason"].startswith("equivalence ledger "
                                                      "schema error:"), \
        result["failures"]


def test_real_run_returns_named_setup_error(tmp_path, monkeypatch) -> None:
    result = _run_core(tmp_path, dry_run=False, monkeypatch=monkeypatch)
    assert result["tool"] == "mutation"
    assert result["ok"] is False
    assert result["summary"]["run_error"] is True, result["summary"]
    assert "equivalence ledger" in result["summary"]["error"], result
    assert result["failures"][0]["reason"].startswith("equivalence ledger "
                                                      "schema error:"), \
        result["failures"]


def test_cli_real_run_named_envelope_no_traceback(tmp_path: Path) -> None:
    proj = _project(tmp_path)
    (proj / ".gqt-equivalents.json").write_text(
        '{"schema": "gqt-equivalents/9", "entries": []}',
        encoding="utf-8")
    env = dict(os.environ)
    env["PYTHONPATH"] = str(SRC)
    env["GQT_AUTO_IMPORT"] = "0"
    env["GQT_ATTRIBUTION_MAP_MODE"] = "off"
    env["GQT_GODOT_BIN"] = "/bin/false"
    proc = subprocess.run(
        [sys.executable, "-m", "godot_qa_toolkit.cli", "mutation",
         str(proj / "calc.gd"), "--project-root", str(proj),
         "--tests", "res://tests/", "--budget", "1"],
        capture_output=True, text=True, env=env, cwd=str(REPO), timeout=120)
    assert proc.returncode == 1, (proc.returncode, proc.stdout, proc.stderr)
    assert "Traceback" not in proc.stderr
    assert "not enough values to unpack" not in (proc.stdout + proc.stderr), \
        (proc.stdout, proc.stderr)
    # 具名原因随路径带前缀（_core_setup 直出 = "equivalence ledger schema
    # error:"；并行规划侧 _settled_error = "mutation setup failed: <原
    # 因>"）——两者都点名 schema mismatch，均为具名信封。
    assert ".gqt-equivalents.json schema mismatch" in proc.stdout, proc.stdout
    assert proc.stdout.lstrip().startswith("{"), proc.stdout
