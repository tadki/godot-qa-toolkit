"""SEE-1769 §SPEC-003 D-003：GUT 官方插件代表文件可解析可测。

- 运行时语法覆盖层（`grammar_override.install`，包 init 幂等挂）：
  `eq_dict_element` 扩为 `(NAME | string | rstring) "=" type_cast`；
- 消毒器按位置判定放宽到全部 Python 关键字（方案 B）；
- risk `sanitized_ir_projection` 收窄为「被改名的函数名或类声明名」；
- 任何入口都装得上；漂移具名失败；上游缓存零污染；顺序无关。
"""

from __future__ import annotations

import json
import multiprocessing
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SRC = REPO / "src"
FIXTURES = REPO / "tests" / "fixtures" / "see1769" / "gut"

POSITIVE_FIXTURES = (
    "error_tracker_sample.gd",
    "gut_bottom_panel_sample.gd",
    "lua_dict_raw_sample.gd",
    "test_see868_sample.gd",
)
NEGATIVE_FIXTURES = (
    "negative_numeric_key.gd",
    "negative_mixed_styles.gd",
    "negative_stringname_key.gd",
)


# ---------------------------------------------------------------- 夹具逐文件

@pytest.mark.parametrize("name", POSITIVE_FIXTURES)
def test_complexity_collects_positive_fixtures(name: str) -> None:
    from godot_qa_toolkit.complexity.collector import collect_file

    funcs, error = collect_file(FIXTURES / name)
    assert error is None, error
    assert funcs, "positive fixture must yield functions"


@pytest.mark.parametrize("name", POSITIVE_FIXTURES)
def test_parity_positive_fixtures_have_no_unmeasured(name: str) -> None:
    from godot_qa_toolkit.complexity.parity import parity_file

    src = (FIXTURES / name).read_text(encoding="utf-8")
    report = parity_file(src, file_label=name)
    assert report["parse"] == "ok", report
    lanes = report["lanes"]
    assert lanes.get("cc_unmeasured", 0) == 0, lanes


@pytest.mark.parametrize("name", POSITIVE_FIXTURES)
def test_arch_finds_no_unparseable_in_positive_fixtures(name: str) -> None:
    from godot_qa_toolkit.arch.gate import run_arch_gate

    doc = run_arch_gate([str(FIXTURES / name)])
    assert doc["summary"]["unparseable"] == 0, doc["summary"]


def test_risk_error_tracker_sample_is_eligible() -> None:
    from godot_qa_toolkit.risk.identity import file_profile

    src = (FIXTURES / "error_tracker_sample.gd").read_text(encoding="utf-8")
    profile = file_profile(src, file_label="error_tracker_sample.gd")
    assert profile["eligible"] is True, profile["gap_lane"]


def test_risk_gut_bottom_panel_sample_is_eligible() -> None:
    """J-003：以收窄后的 sanitized_ir_projection 车道为前提——`var from`
    这类局部变量改名不再使文件不可评分。"""
    from godot_qa_toolkit.risk.identity import file_profile

    src = (FIXTURES / "gut_bottom_panel_sample.gd").read_text(encoding="utf-8")
    profile = file_profile(src, file_label="gut_bottom_panel_sample.gd")
    assert profile["eligible"] is True, profile["gap_lane"]


def test_risk_test_see868_sample_stays_in_lambda_lane() -> None:
    from godot_qa_toolkit.risk.identity import file_profile

    src = (FIXTURES / "test_see868_sample.gd").read_text(encoding="utf-8")
    profile = file_profile(src, file_label="test_see868_sample.gd")
    assert profile["eligible"] is False
    assert profile["gap_lane"] == "lambda_decision_gap", profile["gap_lane"]


@pytest.mark.parametrize("name", NEGATIVE_FIXTURES)
def test_negative_fixtures_still_fail_named(name: str) -> None:
    from godot_qa_toolkit.complexity.collector import collect_file

    funcs, error = collect_file(FIXTURES / name)
    assert funcs == []
    assert error is not None
    assert error.startswith("convert_error:"), error


# ---------------------------------------------------------------- 入口普适性

def _worker_check(project_root: str) -> None:
    """子进程 worker 体：导入消费模块并断言夹具可测（覆盖层已装上）。"""
    from godot_qa_toolkit.complexity.collector import collect_file

    funcs, error = collect_file(Path(FIXTURES) / "error_tracker_sample.gd")
    assert error is None, error
    assert funcs


def test_entry_universality_subprocess_cli(tmp_path: Path) -> None:
    """CLI 子进程（单正例文件）：stdout 恰一个 JSON、`unparseable == 0`。"""
    env = dict(os.environ)
    env["PYTHONPATH"] = str(SRC)
    env["GQT_AUTO_IMPORT"] = "0"
    proc = subprocess.run(
        [sys.executable, "-m", "godot_qa_toolkit.cli", "measure",
         "complexity", str(FIXTURES / "error_tracker_sample.gd")],
        capture_output=True, text=True, env=env, cwd=str(REPO), timeout=180)
    assert proc.returncode == 0, (proc.returncode, proc.stdout, proc.stderr)
    assert "Traceback" not in proc.stderr
    doc = json.loads(proc.stdout)
    assert doc["tool"] == "measure.complexity"
    assert doc["summary"]["unparseable"] == 0, doc["summary"]


def test_entry_universality_library_direct(tmp_path: Path) -> None:
    """库直调（不经 cli.main）：`python -c` 顶层先触发包 init 再消费。"""
    snippet = (
        "import sys\n"
        f"sys.path.insert(0, {str(SRC)!r})\n"
        "from pathlib import Path\n"
        "from godot_qa_toolkit.complexity.collector import collect_file\n"
        f"funcs, error = collect_file(Path({str(FIXTURES / 'error_tracker_sample.gd')!r}))\n"
        "assert error is None, error\n"
        "assert funcs\n"
        "print('LIB-OK')\n"
    )
    proc = subprocess.run([sys.executable, "-c", snippet],
                          capture_output=True, text=True, timeout=120)
    assert proc.returncode == 0, (proc.returncode, proc.stdout, proc.stderr)
    assert "LIB-OK" in proc.stdout


@pytest.mark.parametrize("spawn_method", ["fork", "spawn"])
def test_entry_universality_worker_processes(spawn_method: str) -> None:
    """fork 继承 wrap；spawn 重新执行包 init——两条 worker 通道都装上。"""
    ctx = multiprocessing.get_context(spawn_method)
    queue = ctx.Queue()
    proc = ctx.Process(target=_worker_check, args=(str(REPO),))
    proc.start()
    proc.join(timeout=120)
    assert proc.exitcode == 0, f"{spawn_method} worker exit={proc.exitcode}"
    queue.close()


def test_parser_rebuilt_and_order_independent() -> None:
    """顺序无关（同进程）：先用上游语法解析得失败 → 导入消费模块（wrap
    删除已实体化字段重建）→ 再解析得 ok，且解析器对象不是同一个。"""
    snippet = (
        "import sys\n"
        f"sys.path.insert(0, {str(SRC)!r})\n"
        "import importlib\n"
        "from pathlib import Path\n"
        "gpm = importlib.import_module('gdtoolkit.parser.parser')\n"
        "singleton = gpm.parser\n"
        "_ = singleton._parser  # 实体化上游语法解析器\n"
        "stock = singleton._parser\n"
        "src = Path(r'%s').read_text(encoding='utf-8')\n"
        "try:\n"
        "    singleton.parse(src)\n"
        "    raise AssertionError('stock grammar unexpectedly accepted')\n"
        "except Exception:\n"
        "    pass\n"
        "import godot_qa_toolkit.complexity.collector as cc  # 触发包 init\n"
        "from godot_qa_toolkit.complexity.collector import collect_file\n"
        "funcs, error = collect_file(Path(r'%s'))\n"
        "assert error is None, error\n"
        "assert funcs\n"
        "assert singleton._parser is not stock, 'parser must be rebuilt'\n"
        "print('ORDER-OK')\n"
    ) % (str(FIXTURES / "error_tracker_sample.gd"),
         str(FIXTURES / "error_tracker_sample.gd"))
    proc = subprocess.run([sys.executable, "-c", snippet],
                          capture_output=True, text=True, timeout=180)
    assert proc.returncode == 0, (proc.returncode, proc.stdout, proc.stderr)
    assert "ORDER-OK" in proc.stdout


# ---------------------------------------------------------------- 漂移与污染

def test_drift_library_direct_raises_named(monkeypatch) -> None:
    import godot_qa_toolkit.grammar_override as compat
    from godot_qa_toolkit.complexity.collector import collect_file

    monkeypatch.setattr(compat, "ANCHOR_RULE", "no such anchor ===")
    # 批内同进程可能已实体化真语法解析器——先删半补丁窗口字段再解析。
    compat.reset_materialized_parsers()
    try:
        with pytest.raises(compat.GrammarDriftError, match="grammar drift"):
            collect_file(FIXTURES / "error_tracker_sample.gd")
    finally:
        compat.reset_materialized_parsers()


def test_drift_cli_emits_single_json_envelope(tmp_path: Path) -> None:
    """CLI 子进程：漂移 → exit 1、stdout 恰一个 JSON、
    `summary.error == failures[0].reason`、stderr 无 traceback。"""
    snippet = (
        "import sys\n"
        f"sys.path.insert(0, {str(SRC)!r})\n"
        "import godot_qa_toolkit.grammar_override as compat\n"
        "compat.ANCHOR_RULE = 'no such anchor ==='\n"
        "compat.reset_materialized_parsers()\n"
        "from godot_qa_toolkit.cli import main\n"
        f"sys.exit(main(['measure', 'complexity', {str(FIXTURES / 'error_tracker_sample.gd')!r}]))\n"
    )
    env = dict(os.environ)
    env["GQT_AUTO_IMPORT"] = "0"
    proc = subprocess.run([sys.executable, "-c", snippet],
                          capture_output=True, text=True, env=env, timeout=180)
    assert proc.returncode == 1, (proc.returncode, proc.stdout, proc.stderr)
    assert "Traceback" not in proc.stderr
    assert "grammar drift" in proc.stdout, proc.stdout
    doc = json.loads(proc.stdout)
    assert doc["ok"] is False
    assert doc["summary"]["error"] == doc["failures"][0]["reason"]


def test_upstream_grammar_cache_zero_pollution() -> None:
    """跑完夹具解析后，上游 gdtoolkit 缓存目录零新增（cache=False）。"""
    import importlib

    from godot_qa_toolkit.complexity.collector import collect_file

    parser_module = importlib.import_module("gdtoolkit.parser.parser")
    cache_dir = Path(parser_module.parser._cache_dirpath)
    before = sorted((p.name, p.stat().st_mtime_ns, p.stat().st_size)
                    for p in cache_dir.rglob("*") if p.is_file()) \
        if cache_dir.is_dir() else []
    for name in POSITIVE_FIXTURES:
        funcs, error = collect_file(FIXTURES / name)
        assert error is None, error
    after = sorted((p.name, p.stat().st_mtime_ns, p.stat().st_size)
                   for p in cache_dir.rglob("*") if p.is_file()) \
        if cache_dir.is_dir() else []
    assert before == after, "upstream grammar cache must not be touched"


def test_concurrent_first_build_all_succeed(tmp_path: Path) -> None:
    """临时缓存根下 8 个子进程首次解析全部 rc=0（并发首建）。"""
    snippet = (
        "import sys\n"
        f"sys.path.insert(0, {str(SRC)!r})\n"
        "from pathlib import Path\n"
        "from godot_qa_toolkit.complexity.collector import collect_file\n"
        f"funcs, error = collect_file(Path({str(FIXTURES / 'error_tracker_sample.gd')!r}))\n"
        "assert error is None, error\n"
        "print('OK')\n"
    )
    env = dict(os.environ)
    env["HOME"] = str(tmp_path)
    env["XDG_CACHE_HOME"] = str(tmp_path / "cache")
    procs = [subprocess.Popen([sys.executable, "-c", snippet],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              text=True, env=env, cwd=str(REPO))
             for _ in range(8)]
    for proc in procs:
        out, err = proc.communicate(timeout=180)
        assert proc.returncode == 0, (proc.returncode, out, err)


def test_minimal_ci_without_gdtoolkit(tmp_path: Path) -> None:
    """屏蔽 gdtoolkit 导入后 `--help` / `measure complexity --help` /
    `doctor` 零 traceback（最小 CI 契约不变）。doctor 的安装一致性自检
    在非 canonical 检出上可返回 exit 2 `mismatch`（JSON 落 stderr、无
    traceback）——本探针目标是 gdtoolkit 缺席时入口不崩。"""
    blocker = (
        "import sys\n"
        "class _Block:\n"
        "    def find_spec(self, name, path=None, target=None):\n"
        "        if name == 'gdtoolkit' or name.startswith('gdtoolkit.'):\n"
        "            raise ImportError('gdtoolkit blocked for minimal-CI probe')\n"
        "        return None\n"
        "sys.meta_path.insert(0, _Block())\n"
        f"sys.path.insert(0, {str(SRC)!r})\n"
        "from godot_qa_toolkit.cli import main\n"
        "code = main(sys.argv[1:])\n"
        "print('RC', code)\n"
        "sys.exit(code)\n"
    )
    env = dict(os.environ)
    env["GQT_TOOLKIT_ROOT"] = str(REPO)
    for argv in (["--help"], ["measure", "complexity", "--help"],
                 ["doctor"]):
        proc = subprocess.run([sys.executable, "-c", blocker, *argv],
                              capture_output=True, text=True, env=env,
                              timeout=180)
        combined = proc.stdout + proc.stderr
        assert "Traceback" not in combined, (argv, combined[-800:])
        assert proc.returncode == 0 or (
            argv == ["doctor"] and proc.returncode == 2
            and "mismatch" in combined), (argv, proc.returncode,
                                          combined[-800:])
