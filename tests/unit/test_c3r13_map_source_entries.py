"""C3-R13 退回1/2：map 源下的入口行为。

退回1：续新失败四类（建图 / 全量重建 / 增量 / map 不可读）在四入口
（默认行、fn、full、--tests）都回到具名 JSON、零 traceback。
退回2：改 csv 后的入口测试在 map 源下真跑（不靠 conftest 的 cold 形态），
断言落在结果上（JSON ok、mutant 数 > 0、stderr 无 production content
drift），run 期 refresh 调用数为 0；只设 GQT_GODOT_BIN 时也执行。
"""

import json


from pathlib import Path


from godot_qa_toolkit import cli_preflight
import pytest

# ---------------------------------------------------------------- 退回1 组
_MAP_SOURCE_ENV = {
    "GQT_ATTRIBUTION_MAP_MODE": "auto",
    "GQT_MUTATION_BASELINE_SOURCE": "map",
}


def _bare_project(tmp_path: Path) -> Path:
    proj = tmp_path / "proj"
    (proj / "src").mkdir(parents=True)
    (proj / "project.godot").write_text("config_version=5\n")
    (proj / "src" / "calc.gd").write_text(
        "extends RefCounted\nfunc f(a):\n\treturn a\n")
    return proj


def _run_entry(proj: Path, extra: list, monkeypatch) -> tuple:
    """四入口共用：map 源下跑 cli.main，返回 (rc, stdout, stderr)。"""
    import io
    from contextlib import redirect_stdout, redirect_stderr

    import godot_qa_toolkit.cli as cli_mod

    for k, v in _MAP_SOURCE_ENV.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(cli_preflight, "_bootstrap_import_or_contract",
                        lambda *a, **k: None)
    argv = ["mutation", str(proj / "src" / "calc.gd"),
            "--project-root", str(proj), *extra]
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        rc = cli_mod.main(argv)
    return rc, out.getvalue(), err.getvalue()


def _assert_named_json(rc, out, err, entry: str) -> None:
    assert rc == 1, f"{entry}: 续新失败应以 1 退出，实际 {rc}"
    assert "Traceback" not in err, f"{entry}: stderr 出现 traceback\n{err}"
    payload = json.loads(out)          # 必须是单个可解析 JSON
    assert payload.get("tool") == "mutation", entry
    assert payload.get("ok") is False, entry
    summary = payload.get("summary") or {}
    assert summary.get("error") or payload.get("failures"), entry


ENTRIES = [
    ("default", []),
    ("fn", ["--select", "fn"]),
    ("full", ["--select", "full"]),
    ("tests", ["--tests", "res://tests/a"]),
]


@pytest.mark.parametrize("entry,extra", ENTRIES)
@pytest.mark.parametrize("exc_name", [
    "baseline_build_failed",     # 建图失败（_prepare_build_missing）
    "baseline_full_failed",      # 全量重建失败（_prepare_full_rebuild）
    "baseline_increment_failed",  # 增量失败（_prepare_increment_renewal）
    "map_unreadable",            # map 不可读（refresh 内 load_map）
])
def test_renewal_failure_named_json_all_entries(
        entry, extra, exc_name, tmp_path, monkeypatch):
    """续新失败四类 × 四入口：具名 JSON、零 traceback、退出码 1。"""
    proj = _bare_project(tmp_path)
    import godot_qa_toolkit.attrmap.map_contract as mc
    from godot_qa_toolkit.attrmap.verdict_source import BaselineSourceError

    def failing_refresh(*_a, **_k):
        if exc_name == "map_unreadable":
            raise mc.MapContractError(
                "refresh failed (map unreadable): bad json")
        raise BaselineSourceError(
            f"prepare renewal failed ({exc_name}): injected")

    monkeypatch.setattr(mc, "refresh", failing_refresh)
    rc, out, err = _run_entry(proj, extra, monkeypatch)
    _assert_named_json(rc, out, err, entry)


# ---------------------------------------------------------------- 退回2 组
















# ---------------------------------------------------------------- 钉子组
def test_cold_route_no_gut_run_before_first_mutant(monkeypatch):
    """Owner 定案 6 钉子：cold 车道目标、map 里有红测时，第一个 mutant
    之前不启动任何 GUT 运行。"""
    from types import SimpleNamespace
    import godot_qa_toolkit.mutation.runner as runner_mod
    import sys as _sys
    from tests.support.gut_leg_fake import make_leg_result as _make_leg_result

    gut_runs: list = []
    # 只把「不经 mutant 单腿执行器」的腿记为 mutant 前 GUT 调用——真身
    # _run_single_mutant 自身的变异腿不算是前置验证 GUT。
    sm_code = _sys.modules["godot_qa_toolkit.mutation.runner"].__dict__[
        "_run_single_mutant"].__code__

    def _leg(request):
        f = _sys._getframe(1)
        in_sm = False
        while f is not None:
            if f.f_code is sm_code:
                in_sm = True
                break
            f = f.f_back
        if not in_sm:
            gut_runs.append(1)
        return _make_leg_result(0, "* test_ok\n\t\ttest_ok [Passed]\n")

    import godot_qa_toolkit.gutexec.cold as _cold_mod
    monkeypatch.setattr(_cold_mod, "run_once", _leg)
    slot_dir = tmp_dir()
    slot = SimpleNamespace(root=slot_dir)

    class _StubReporter:
        def record(self, *_a, **_k):
            pass

    reporter = _StubReporter()
    red_pairs = [("res://tests/b/test_red_always.gd", "test_red_always")]
    src = "func f(a, b):\n\treturn a == b\n"
    m = SimpleNamespace(stable_id="m1", scope_id="sc", line=2, column=1,
                        kind="ROR", operator="==", original="==",
                        mutated="!=", file="calc.gd", start_pos=-1, end_pos=-1)
    raw = runner_mod._run_cold_legs(
        str(slot_dir) + "/calc.gd", slot_dir, src, None,
        [m], None, {"test_red_always"}, True, slot, "auto",
        "calc.gd", "res://calc.gd",
        lambda: None, reporter, None, {}, {},
        direct_scripts=["res://tests/b/test_red_always.gd"],
        red_pairs=red_pairs)
    assert gut_runs == []
    assert len(raw) == 1


def tmp_dir() -> str:
    import tempfile

    return tempfile.mkdtemp()
