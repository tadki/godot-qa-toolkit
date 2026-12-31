"""test_final_review_r25 中段簇（逐字搬移，SEE-1831②）

SEE-1562 R25 — §SPEC-070 Final Review 阻断修复。

FR-1 备份/恢复信任边界（私有备份根 + ownership/mode + root 限定 +
symlink 拒绝 + 原子恢复）；FR-2 shadow 不与 base 共享可写 inode；
FR-3 root 外目标转 MeasurementError；FR-4 块压缩近似显式披露；
FR-5 全部 LOW（union:null 重复身份、arm_failures 死代码、diagnose
ok/--godot-bin、sink_path、str 行号契约、docs 旧阈值）。
"""


from __future__ import annotations

from tests.unit.final_review_fixtures import (  # noqa: F401 — SEE-1831② 拆分共享夹具
    _bad_interpreter_godot,
    _compile_demo_suite,
    _mutation_target,
    _pseudo_elf,
    _readonly_dangling_base,
    _recipe,
    _shadow_leak_count,
    _spawn_clean_env,
    _spawn_cli_mismatch,
    project,
)
import io
import json
import os
import subprocess as sp
import sys
import tempfile
from contextlib import redirect_stdout
from pathlib import Path

import pytest

from godot_qa_toolkit.measurement.shadowio import (
    _prepare_shadow,
)
from godot_qa_toolkit.measurement.backup import (
    MeasurementError,
    _backup_base,
    _recover_stale_backups,
    _rel_within_root,
)
from godot_qa_toolkit.measurement.crapbuild import (
    _load_baseline_report,
)
from godot_qa_toolkit.measurement.orchestrator import (
    run_measurement,
)

from godot_qa_toolkit.measurement.recipe import build_recipe

from godot_qa_toolkit.cli import build_parser

from tests.support.canonical_report import FakeGodot

def _recipe(project: Path) -> dict:
    recipe, error = build_recipe(project)
    assert error is None
    return recipe
def _shadow_leak_count() -> int:
    import glob as _g
    return len(_g.glob(str(Path(tempfile.gettempdir()) / "gqt-shadow-*")))
def _readonly_dangling_base(project, tmp_path) -> Path:
    """构造只读目录（0555）内含悬空链接的 base；返回只读目录路径。
    非 root 环境专用（root 无法构造写位缺失）。"""
    ro = project / "readonly-outer"
    ro.mkdir()
    (ro / "dangling.gd").symlink_to(tmp_path / "nonexistent.gd")
    os.chmod(ro, 0o555)
    return ro
def _spawn_cli_mismatch(tool: str, godot_bin_env: str, project: Path,
                        tmp_path: Path, monkeypatch):
    """§SPEC-076 四形态真实 CLI 反例驱动：spawn cwd = tmp_path（CLI cwd，
    放置诱饵 wrapper/伪二进制），project root（= 子进程 cwd）不含任何
    godot——校验与拉起条件一致后两形态均须 tool JSON ok=false。"""
    import io
    from contextlib import redirect_stdout

    from godot_qa_toolkit.cli import build_parser

    monkeypatch.chdir(tmp_path)
    recipe_path = tmp_path / "recipe.json"
    recipe_path.write_text(json.dumps(_recipe(project)), encoding="utf-8")
    tail = ["measure", "run", str(project / "src_game"),
            "--project-root", str(project),
            "--recipe", str(recipe_path), "--out", str(tmp_path / "out.json")]
    if tool == "measure.diagnose":
        tail = ["measure", "diagnose", str(project / "src_game"),
                "--project-root", str(project),
                "--recipe", str(recipe_path), "--features", "demo",
                "--out", str(tmp_path / "diag.json")]
    args = build_parser().parse_args(tail)
    old_bin = os.environ.get("GQT_GODOT_BIN")
    old_path = os.environ.get("PATH")
    os.environ["GQT_GODOT_BIN"] = godot_bin_env
    os.environ["PATH"] = "/usr/bin:/bin"
    orig = sp.run
    sp.run = FakeGodot(project)
    try:
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = args.func(args)
    finally:
        sp.run = orig
        if old_bin is None:
            os.environ.pop("GQT_GODOT_BIN", None)
        else:
            os.environ["GQT_GODOT_BIN"] = old_bin
        if old_path is None:
            os.environ.pop("PATH", None)
        else:
            os.environ["PATH"] = old_path
    assert code == 1
    payload = json.loads(buf.getvalue())
    assert payload["tool"] == tool and payload["ok"] is False
    assert payload["summary"]["error"]
    return payload
def _spawn_clean_env(tool_args, project, tmp_path, extra_env=None):
    """纯净环境（PATH 无 godot、无 GQT_GODOT_BIN，可经 extra_env 覆写）
    真实 CLI 子进程驱动：断言 exit 1 + 领域 JSON ok=false + stderr 零
    traceback（具体错误消息断言由调用方追加）。§SPEC-079 B 后启动失败
    由真实拉起点 spawn_godot 收口，入口不再静态拦截。"""
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path / "home"),
           "TMPDIR": str(tmp_path / "tmp"), "LANG": "C.UTF-8",
           "PYTHONPATH": os.environ.get("PYTHONPATH") or str(REPO / "src"), "GQT_PERF_BUDGET_DIR": os.environ.get("GQT_PERF_BUDGET_DIR") or str(tmp_path / "perf")}
    if extra_env:
        env.update(extra_env)
    # C3-R16：同测试可能多次调用 helper（每次都重设干净 env）——幂等。
    (tmp_path / "home").mkdir(exist_ok=True)
    (tmp_path / "tmp").mkdir(exist_ok=True)
    proc = sp.run(
        [sys.executable, "-m", "godot_qa_toolkit.cli", *tool_args,
         "--project-root", str(project)],
        capture_output=True, text=True, timeout=120, env=env,
        cwd=str(REPO))
    assert proc.returncode == 1, proc.stderr[-800:]
    payload = json.loads(proc.stdout)
    assert payload["ok"] is False
    assert "Traceback" not in proc.stderr, proc.stderr[-800:]
    assert proc.stdout.strip(), "stdout 非空"
    return payload
def _mutation_target(project):
    return str(project / "src_game" / "cell.gd")
def _compile_demo_suite(project, tmp_path):
    """编译 fixture 的 demo 特性到标准 gherkin/ir（mutate 前置——
    replay_check 需要已编译 IR；compile 不拉 Godot）。"""
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path / "home"),
           "TMPDIR": str(tmp_path / "tmp"), "LANG": "C.UTF-8",
           "PYTHONPATH": os.environ.get("PYTHONPATH") or str(REPO / "src"), "GQT_PERF_BUDGET_DIR": os.environ.get("GQT_PERF_BUDGET_DIR") or str(tmp_path / "perf")}
    proc = sp.run(
        [sys.executable, "-m", "godot_qa_toolkit.cli","gherkin", "compile",
         str(project / "addons" / "gqt_gherkin" / "features" / "demo.feature"),
         "--project-root", str(project), "--write"],
        capture_output=True, text=True, timeout=60, env=env,
        cwd=str(REPO))
    assert proc.returncode == 0, proc.stderr[-800:]
def _pseudo_elf(tmp_path):
    """R34-M1 形态 1：仅 4 字节魔数 + 垃圾（截断/损坏下载常见形态）。"""
    f = tmp_path / "pseudo-elf-godot"
    f.write_bytes(b"\x7fELFgarbage-not-a-real-executable")
    f.chmod(0o755)
    return f
def _bad_interpreter_godot(tmp_path):
    """R34-M1 形态 2：外层 #! 的解释器带执行位但自身非可执行格式。"""
    interp = tmp_path / "interpreter-not-format"
    interp.write_text("I only have the executable bit\n")
    interp.chmod(0o755)
    outer = tmp_path / "outer-bad-interpreter"
    outer.write_text(f"#!{interp}\nexit 0\n")
    outer.chmod(0o755)
    return outer

def _recipe(project: Path) -> dict:
    recipe, error = build_recipe(project)
    assert error is None
    return recipe
def _shadow_leak_count() -> int:
    import glob as _g
    return len(_g.glob(str(Path(tempfile.gettempdir()) / "gqt-shadow-*")))
def _readonly_dangling_base(project, tmp_path) -> Path:
    """构造只读目录（0555）内含悬空链接的 base；返回只读目录路径。
    非 root 环境专用（root 无法构造写位缺失）。"""
    ro = project / "readonly-outer"
    ro.mkdir()
    (ro / "dangling.gd").symlink_to(tmp_path / "nonexistent.gd")
    os.chmod(ro, 0o555)
    return ro
def _spawn_cli_mismatch(tool: str, godot_bin_env: str, project: Path,
                        tmp_path: Path, monkeypatch):
    """§SPEC-076 四形态真实 CLI 反例驱动：spawn cwd = tmp_path（CLI cwd，
    放置诱饵 wrapper/伪二进制），project root（= 子进程 cwd）不含任何
    godot——校验与拉起条件一致后两形态均须 tool JSON ok=false。"""
    import io
    from contextlib import redirect_stdout

    from godot_qa_toolkit.cli import build_parser

    monkeypatch.chdir(tmp_path)
    recipe_path = tmp_path / "recipe.json"
    recipe_path.write_text(json.dumps(_recipe(project)), encoding="utf-8")
    tail = ["measure", "run", str(project / "src_game"),
            "--project-root", str(project),
            "--recipe", str(recipe_path), "--out", str(tmp_path / "out.json")]
    if tool == "measure.diagnose":
        tail = ["measure", "diagnose", str(project / "src_game"),
                "--project-root", str(project),
                "--recipe", str(recipe_path), "--features", "demo",
                "--out", str(tmp_path / "diag.json")]
    args = build_parser().parse_args(tail)
    old_bin = os.environ.get("GQT_GODOT_BIN")
    old_path = os.environ.get("PATH")
    os.environ["GQT_GODOT_BIN"] = godot_bin_env
    os.environ["PATH"] = "/usr/bin:/bin"
    orig = sp.run
    sp.run = FakeGodot(project)
    try:
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = args.func(args)
    finally:
        sp.run = orig
        if old_bin is None:
            os.environ.pop("GQT_GODOT_BIN", None)
        else:
            os.environ["GQT_GODOT_BIN"] = old_bin
        if old_path is None:
            os.environ.pop("PATH", None)
        else:
            os.environ["PATH"] = old_path
    assert code == 1
    payload = json.loads(buf.getvalue())
    assert payload["tool"] == tool and payload["ok"] is False
    assert payload["summary"]["error"]
    return payload

REPO = Path(__file__).parents[2]

TARGET_SRC = """extends RefCounted


func work(n: int) -> int:
\tvar acc = 0
\tfor i in range(n):
\t\tacc += i
\treturn acc
"""

@pytest.fixture()





def test_recovery_parent_symlink_swap_outside_zero_change(
        project, tmp_path):
    """§SPEC-071 H2（Revy R26-H2 注入形态，确定性）：恢复时刻 src_game
    已被换为指向 root 外目录的 symlink——预过滤 resolve 即越界，记录整体
    跳过，root 外文件零改动。"""
    import shutil as _sh
    outside = tmp_path / "outside"
    outside.mkdir()
    outside_cell = outside / "cell.gd"
    outside_cell.write_text("OUTSIDE-ORIGINAL")

    base = _backup_base(project)
    d = base / "r27-race-outside"
    d.mkdir(mode=0o700)
    (d / "started.json").write_text(json.dumps({
        "run_uuid": "r27-race-outside",
        "project_root": str(project),
        "files": {str(project / "src_game" / "cell.gd"): "REWRITTEN"},
    }), encoding="utf-8")

    real_dir = project / "src_game_real"
    _sh.move(str(project / "src_game"), str(real_dir))
    (project / "src_game").symlink_to(outside)
    try:
        restored = _recover_stale_backups(project)
        assert restored == 0
        assert outside_cell.read_text() == "OUTSIDE-ORIGINAL"
    finally:
        (project / "src_game").unlink()
        _sh.move(str(real_dir), str(project / "src_game"))
        _sh.rmtree(d, ignore_errors=True)

def test_recovery_in_root_symlink_component_resolves_in_root(
        project, tmp_path):
    """§SPEC-071 H2：组件 symlink 解析后在 root 内——resolve 规范化把
    恢复落点映射到 root 内 resolved 位置（写入落点在 root 内，root 外
    零改动）；resolve 之后沿 resolved 路线插入的 symlink 会被 dirfd
    逐组件 O_NOFOLLOW 走廊 ELOOP 拒绝（无 pathname 重解析窗口）。"""
    import shutil as _sh
    internal = project / "internal"
    internal.mkdir()
    internal_cell = internal / "cell.gd"
    internal_cell.write_text("INTERNAL-ORIGINAL")

    base = _backup_base(project)
    d = base / "r27-race-inside"
    d.mkdir(mode=0o700)
    (d / "started.json").write_text(json.dumps({
        "run_uuid": "r27-race-inside",
        "project_root": str(project),
        "files": {str(project / "src_game" / "cell.gd"): "REWRITTEN"},
    }), encoding="utf-8")

    real_dir = project / "src_game_real"
    _sh.move(str(project / "src_game"), str(real_dir))
    (project / "src_game").symlink_to(internal)
    try:
        restored = _recover_stale_backups(project)
        # 恢复经 resolved 路线落在 root 内位置；root 外零改动
        assert restored == 1
        assert internal_cell.read_text() == "REWRITTEN"
        outside_probe = tmp_path / "outside-probe.txt"
        assert not outside_probe.exists()
    finally:
        (project / "src_game").unlink()
        _sh.move(str(real_dir), str(project / "src_game"))
        _sh.rmtree(d, ignore_errors=True)

def test_recovery_skips_malformed_markers_and_does_not_block(
        project, tmp_path):
    """§SPEC-071 L1：marker 根非 object / created 非 list / project_godot
    非 str 等非法形态 → 不可信记录跳过（不写不删、无裸异常），且不阻塞
    后续合法恢复。"""
    base = _backup_base(project)
    cell = project / "src_game" / "cell.gd"
    cell.write_text("CURRENT")

    d_bad_list = base / "r27-l1-list"
    d_bad_list.mkdir(mode=0o700)
    (d_bad_list / "started.json").write_text('["not", "a", "dict"]',
                                             encoding="utf-8")
    d_bad_created = base / "r27-l1-created"
    d_bad_created.mkdir(mode=0o700)
    (d_bad_created / "started.json").write_text(json.dumps({
        "run_uuid": "r27-l1-created", "project_root": str(project),
        "files": {str(cell): "REWRITTEN"}, "created": 7,
    }), encoding="utf-8")
    d_bad_pg = base / "r27-l1-pg"
    d_bad_pg.mkdir(mode=0o700)
    (d_bad_pg / "started.json").write_text(json.dumps({
        "run_uuid": "r27-l1-pg", "project_root": str(project),
        "files": {str(cell): "REWRITTEN"}, "project_godot": 7,
    }), encoding="utf-8")
    d_good = base / "r27-l1-good"
    d_good.mkdir(mode=0o700)
    (d_good / "started.json").write_text(json.dumps({
        "run_uuid": "r27-l1-good", "project_root": str(project),
        "files": {str(cell): "ORIGINAL"},
        "created": [str(project / "addons" / "gqt_cov_flusher.gd")],
    }), encoding="utf-8")

    restored = _recover_stale_backups(project)
    assert restored == 1  # 仅合法记录恢复，坏 marker 不阻塞
    assert cell.read_text() == "ORIGINAL"
    assert not (project / "addons" / "gqt_cov_flusher.gd").exists()
    for d in (d_bad_list, d_bad_created, d_bad_pg):
        assert d.exists()  # 不可信记录保留痕迹
        import shutil as _sh
        _sh.rmtree(d, ignore_errors=True)

def test_ghost_replay_semantics_reconciled_with_current_form():
    """§SPEC-071 L2：ghost 回放 record/crap_line 的 coverage_semantics 与
    本轮该文件实测形态对账；rel 不在本轮测量面时保留 baseline 原值并
    显式标注 carried。"""
    from godot_qa_toolkit.measurement.crapbuild import (
    _crap_replay_vanished_baseline,
    _SEM_BLOCK,
    _SEM_STATEMENT,
)
    prepared = {
        "src_game/blocky.gd": {"block_map": {0: [1, 2]}},
        "src_game/plain.gd": {"block_map": {}},
    }
    baseline_records = {
        "src_game/blocky.gd::f": {
            "function_id": "src_game/blocky.gd::f",
            "score_status": "scored",
            "coverage_semantics": _SEM_STATEMENT,
            "crap_line": {"score": 1.0,
                          "coverage_semantics": _SEM_STATEMENT},
        },
        "src_game/gone.gd::g": {
            "function_id": "src_game/gone.gd::g",
            "score_status": "scored",
            "coverage_semantics": _SEM_STATEMENT,
            "crap_line": {"score": 2.0,
                          "coverage_semantics": _SEM_STATEMENT},
        },
    }
    records: list = []
    lanes: dict = {}
    _crap_replay_vanished_baseline(records, lanes, baseline_records,
                                   emitted_fids=set(), prepared=prepared)
    by_fid = {r["function_id"]: r for r in records}
    blocky = by_fid["src_game/blocky.gd::f"]
    assert blocky["coverage_semantics"] == _SEM_BLOCK
    assert blocky["crap_line"]["coverage_semantics"] == _SEM_BLOCK
    gone = by_fid["src_game/gone.gd::g"]
    assert gone.get("coverage_semantics_carried_from_baseline") is True
    assert gone["coverage_semantics"] == _SEM_STATEMENT
    assert gone["crap_line"]["coverage_semantics"] == _SEM_STATEMENT
    assert lanes["unstable"] == 2

def test_docs_and_negative_line_ids_aligned():
    """§SPEC-071 L3：docs 与 orchestrator docstring 均为 per-uid 私有
    备份根；负整数/负整值浮点行号一律 False（与 docstring 对齐）。"""
    from godot_qa_toolkit.measurement.crapbuild import _is_baseline_line_id
    assert _is_baseline_line_id(-1) is False
    assert _is_baseline_line_id(-2.0) is False
    assert _is_baseline_line_id(0) is True
    assert _is_baseline_line_id(3) is True
    assert _is_baseline_line_id("12") is True
    assert _is_baseline_line_id("abc") is False
    repo = Path(__file__).parents[2]
    contract = (repo / "docs" / "contracts" / "measure-run.md").read_text(encoding="utf-8")
    assert "gqt-canonical-backups-<uid>" in contract
    assert "/tmp/gqt-canonical-backups/" not in contract
    mod_src = (repo / "src" / "godot_qa_toolkit" / "measurement"
               / "orchestrator.py").read_text(encoding="utf-8")
    assert "gqt-canonical-backups-<uid>" in mod_src
    assert "/tmp/gqt-canonical-backups/" not in mod_src








def test_readonly_dir_dangling_top_level_is_domain_error(
        project, tmp_path):
    """§SPEC-074 R29-M1 顶层路径：0555 只读目录内悬空链接（find 顶层
    命中）的 unlink 被拒 → MeasurementError（非裸 PermissionError），
    shadow 目录零泄漏。"""
    import shutil as _sh
    if hasattr(os, "getuid") and os.getuid() == 0:
        return  # root 环境无法构造写位缺失
    ro = _readonly_dangling_base(project, tmp_path)
    before = _shadow_leak_count()
    try:
        with pytest.raises(MeasurementError):
            _prepare_shadow(project, "r30ro-top", 0)
        assert _shadow_leak_count() == before, (
            "失败路径不得泄漏已 mkdtemp 的 shadow 目录")
    finally:
        os.chmod(ro, 0o755)
        _sh.rmtree(project, ignore_errors=True)

def test_readonly_dir_dangling_recursive_is_domain_error(
        project, tmp_path):
    """§SPEC-074 R29-M1 递归路径：dirlink → 只读目录（内含悬空链接）——
    copytree 后内层解引用的 unlink 在只读副本内被拒 → MeasurementError，
    shadow 目录零泄漏。"""
    import shutil as _sh
    if hasattr(os, "getuid") and os.getuid() == 0:
        return  # root 环境无法构造写位缺失
    ro = _readonly_dangling_base(project, tmp_path)
    (project / "src_game" / "dirlink").symlink_to(ro)
    before = _shadow_leak_count()
    try:
        with pytest.raises(MeasurementError):
            _prepare_shadow(project, "r30ro-inner", 0)
        assert _shadow_leak_count() == before, (
            "失败路径不得泄漏已 mkdtemp 的 shadow 目录")
    finally:
        os.chmod(ro, 0o755)
        _sh.rmtree(project, ignore_errors=True)

def test_cli_readonly_dangling_emits_tool_json_no_traceback(
        project, tmp_path, monkeypatch):
    """§SPEC-074：真实 CLI 代码路径恒输出可解析 tool JSON ok=false
    （measurement_error:true），无裸 traceback。§SPEC-075：CI 纯净环境
    需 GQT_GODOT_BIN 通过 CLI 前置校验。"""
    import io
    from contextlib import redirect_stdout

    from godot_qa_toolkit.cli import build_parser

    monkeypatch.setenv("GQT_GODOT_BIN", sys.executable)
    ro = _readonly_dangling_base(project, tmp_path)
    (project / "src_game" / "dirlink").symlink_to(ro)
    recipe_path = tmp_path / "recipe.json"
    recipe_path.write_text(json.dumps(_recipe(project)), encoding="utf-8")
    args = build_parser().parse_args(["measure", "run", str(project / "src_game"),
        "--project-root", str(project),
        "--recipe", str(recipe_path), "--out", str(tmp_path / "out.json")])
    orig = sp.run
    sp.run = FakeGodot(project)
    try:
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = args.func(args)
    finally:
        sp.run = orig
        os.chmod(ro, 0o755)
    assert code == 1
    payload = json.loads(buf.getvalue())
    assert payload["tool"] == "measure.run" and payload["ok"] is False
    assert payload["summary"]["measurement_error"] is True
    # 消息锚点为 shadow 内实际失败路径（悬空链接无 base 出处可引用，
    # 目录链接解引用副本的确定性失败位置即诊断信息）
    assert "dangling symlink cannot be removed" in payload["summary"]["error"]
    assert "dangling.gd" in payload["summary"]["error"]

def test_cli_missing_godot_env_unset_emits_tool_json(
        project, tmp_path, monkeypatch):
    """§SPEC-075：GQT_GODOT_BIN 未设且 PATH 无 godot → CLI 前置校验以
    tool JSON ok=false fail-loud（不进入任何 Godot 子进程拉起）。"""
    import io
    from contextlib import redirect_stdout

    from godot_qa_toolkit.cli import build_parser

    monkeypatch.delenv("GQT_GODOT_BIN", raising=False)
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    recipe_path = tmp_path / "recipe.json"
    recipe_path.write_text(json.dumps(_recipe(project)), encoding="utf-8")
    args = build_parser().parse_args(["measure", "run", str(project / "src_game"),
        "--project-root", str(project),
        "--recipe", str(recipe_path), "--out", str(tmp_path / "out.json")])
    buf = io.StringIO()
    with redirect_stdout(buf):
        code = args.func(args)
    assert code == 1
    payload = json.loads(buf.getvalue())
    assert payload["tool"] == "measure.run" and payload["ok"] is False
    assert "godot binary not found or not executable" \
        in payload["summary"]["error"]

def test_cli_diagnose_missing_godot_env_unset_emits_tool_json(
        project, tmp_path, monkeypatch):
    """§SPEC-075：canonical-diagnose 同前置校验。"""
    import io
    from contextlib import redirect_stdout

    from godot_qa_toolkit.cli import build_parser

    monkeypatch.delenv("GQT_GODOT_BIN", raising=False)
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    recipe_path = tmp_path / "recipe.json"
    recipe_path.write_text(json.dumps(_recipe(project)), encoding="utf-8")
    args = build_parser().parse_args(["measure", "diagnose", str(project / "src_game"),
        "--project-root", str(project),
        "--recipe", str(recipe_path), "--features", "demo",
        "--out", str(tmp_path / "diag.json")])
    buf = io.StringIO()
    with redirect_stdout(buf):
        code = args.func(args)
    assert code == 1
    payload = json.loads(buf.getvalue())
    assert payload["tool"] == "measure.diagnose"
    assert payload["ok"] is False
    assert "godot binary not found or not executable" \
        in payload["summary"]["error"]

def test_real_cli_missing_godot_clean_env_emits_tool_json(
        project, tmp_path, monkeypatch):
    """§SPEC-075 真实 CLI 反例（Atlas 复现序列）：env -i 级纯净环境
    （PATH 无 godot、无 GQT_GODOT_BIN）→ exit 1、stdout 可解析 tool
    JSON ok=false、stderr 零 traceback。"""
    import shutil as _sh
    monkeypatch.delenv("GQT_GODOT_BIN", raising=False)
    clean_env = {
        "PATH": "/usr/bin:/bin",
        "HOME": str(tmp_path / "home"),
        "TMPDIR": str(tmp_path / "tmp"),
        "LANG": "C.UTF-8",
    }
    # C3-R16：同测试可能多次调用 helper（每次都重设干净 env）——幂等。
    (tmp_path / "home").mkdir(exist_ok=True)
    (tmp_path / "tmp").mkdir(exist_ok=True)
    recipe, err = build_recipe(project)
    assert err is None
    recipe_path = tmp_path / "recipe.json"
    recipe_path.write_text(json.dumps(recipe), encoding="utf-8")
    env = {k: v for k, v in os.environ.items()
           if k in ("PYTHONPATH", "PYTHONUSERBASE")}
    env.update(clean_env)
    env.update(PYTHONPATH=os.environ.get("PYTHONPATH") or str(REPO / "src"), GQT_PERF_BUDGET_DIR=os.environ.get("GQT_PERF_BUDGET_DIR") or str(tmp_path / "perf"))
    proc = sp.run(
        [sys.executable, "-m", "godot_qa_toolkit.cli","measure", "run",
         str(project / "src_game"), "--project-root", str(project),
         "--recipe", str(recipe_path), "--out", str(tmp_path / "out.json")],
        capture_output=True, text=True, timeout=60, env=env)
    assert proc.returncode == 1
    payload = json.loads(proc.stdout)
    assert payload["tool"] == "measure.run" and payload["ok"] is False
    assert "godot binary not found or not executable" \
        in payload["summary"]["error"]
    assert "Traceback" not in proc.stderr

def test_cli_relative_cwd_drift_canonical(project, tmp_path, monkeypatch):
    """§SPEC-076 形态 1 × §SPEC-078 M2（canonical × cwd 漂移）：CLI cwd
    放可执行 wrapper、子进程 cwd（project root）不放——入口层即按子
    进程 cwd 解析校验并拒绝（相对配置解析后的绝对路径出现在错误里），
    不再裸 FileNotFoundError。"""
    wrap = tmp_path / "godot"
    wrap.write_text("#!/bin/sh\nexit 0\n")
    wrap.chmod(0o755)
    payload = _spawn_cli_mismatch("measure.run", "./godot", project,
                                  tmp_path, monkeypatch)
    assert "path does not exist" in payload["summary"]["error"]
    assert str(project / "godot") in payload["summary"]["error"]
