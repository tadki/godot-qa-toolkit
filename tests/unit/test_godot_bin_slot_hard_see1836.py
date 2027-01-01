"""SEE-1836 硬化用例：godot_bin 会话槽装载/恢复、入口解析与派生子进程 env 并入。

只走 ``src/`` 公开符号与 ``RunRequest`` 公开接缝注入（纯进程内假 spawn /
假 run_godot / 假 run_coverage，不拉起真实 Godot 进程）；零 ``tests→src``
私有引用、不新增 ``real_godot`` 标记、不登记条数基线（17 条 ≤ 18）。
"""

import os
import shutil
import subprocess
from contextlib import nullcontext
from pathlib import Path

import pytest

from godot_qa_toolkit import cli as cli_mod
from godot_qa_toolkit import projectroot
from godot_qa_toolkit.coverage import runner as cov_runner
from godot_qa_toolkit.gutexec import cold, engine, exec_slot, godot_bin_slot, paths
from godot_qa_toolkit.gutexec import perf as perf_mod
from godot_qa_toolkit.gutexec.types import RunRequest
from godot_qa_toolkit.mutation import merging

ELF_HEAD = b"\x7fELF" + b"\x00" * 12


@pytest.fixture(autouse=True)
def _restore_godot_bin_slot_state():
    prev = godot_bin_slot.get_godot_bin()
    try:
        yield
    finally:
        godot_bin_slot.set_godot_bin(prev)


def _mk_elf(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(ELF_HEAD)
    path.chmod(0o755)
    return path


class _NullGate:
    def __init__(self, *args, **kwargs):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


# ─────────────────────── 会话槽原语（godot_bin_slot 公开面） ───────────────────────


def test_slot_set_get_reset_exact_none_semantics():
    godot_bin_slot.reset_godot_bin()
    assert godot_bin_slot.get_godot_bin() is None
    godot_bin_slot.set_godot_bin("/slot/a/godot")
    assert godot_bin_slot.get_godot_bin() == "/slot/a/godot"
    godot_bin_slot.set_godot_bin("")
    assert godot_bin_slot.get_godot_bin() == ""
    godot_bin_slot.reset_godot_bin()
    # reset 必须严格复位为 None（杀 reset 写成 '' 变异）
    assert godot_bin_slot.get_godot_bin() is None


def test_slot_session_godot_bin_priority_and_fallback():
    godot_bin_slot.reset_godot_bin()
    assert godot_bin_slot.session_godot_bin("/env/bin") == "/env/bin"
    assert godot_bin_slot.session_godot_bin(None) is None
    assert godot_bin_slot.session_godot_bin("") == ""

    godot_bin_slot.set_godot_bin("/slot/bin")
    assert godot_bin_slot.session_godot_bin("/env/bin") == "/slot/bin"
    assert godot_bin_slot.session_godot_bin(None) == "/slot/bin"

    # 槽非 None 的 "" 也优先于 env_override（杀 is not None -> 真值变异 GB-03）
    godot_bin_slot.set_godot_bin("")
    assert godot_bin_slot.session_godot_bin("/env/bin") == ""


def test_slot_merge_into_env_values_and_return():
    d = {"KEEP": "1", "GQT_GODOT_BIN": "/stale/bin"}
    godot_bin_slot.set_godot_bin("/slot/godot")
    out = godot_bin_slot.merge_into_env(d)
    assert out is d
    assert out["GQT_GODOT_BIN"] == "/slot/godot" and out["KEEP"] == "1"

    # 槽为 None 时零动作：不写入 None 值键、原字典原样返回（杀 GB-04/05/06）
    godot_bin_slot.reset_godot_bin()
    d2 = {"KEEP": "2"}
    out2 = godot_bin_slot.merge_into_env(d2)
    assert out2 is d2 and d2 == {"KEEP": "2"}
    assert "GQT_GODOT_BIN" not in d2


def test_slot_use_godot_bin_nested_and_exception_restore():
    godot_bin_slot.set_godot_bin("/outer/bin")
    with godot_bin_slot.use_godot_bin("/inner/bin") as got:
        assert got == "/inner/bin"
        assert godot_bin_slot.get_godot_bin() == "/inner/bin"
        with godot_bin_slot.use_godot_bin(None):
            assert godot_bin_slot.get_godot_bin() is None
        # 内层退出恢复外层值，而不是 None（杀恢复恒 None 变异 GB-07）
        assert godot_bin_slot.get_godot_bin() == "/inner/bin"
    assert godot_bin_slot.get_godot_bin() == "/outer/bin"

    with pytest.raises(ValueError, match="boom-in-slot"):
        with godot_bin_slot.use_godot_bin("/err/bin"):
            assert godot_bin_slot.get_godot_bin() == "/err/bin"
            raise ValueError("boom-in-slot")
    assert godot_bin_slot.get_godot_bin() == "/outer/bin"


# ─────────────────────── 入口解析（paths.py 公开面） ───────────────────────


def test_resolve_env_relative_path_stripped_and_base_dir(tmp_path, monkeypatch):
    base = tmp_path / "proj_root"
    elf = _mk_elf(base / "relbin" / "godot")
    monkeypatch.setenv("GQT_GODOT_BIN", "  relbin/godot  ")
    before_env = dict(os.environ)
    ret = paths.resolve_env_godot_bin_relative(str(base))
    expected_abs = os.path.abspath(os.path.join(str(base), "relbin/godot"))
    assert ret == "relbin/godot"
    assert godot_bin_slot.get_godot_bin() == expected_abs == str(elf)
    # 进程环境变量整体不被改写（全字典快照前后逐字节相等）
    assert dict(os.environ) == before_env


def test_resolve_env_absolute_bare_and_empty_clear_semantics(tmp_path, monkeypatch):
    base = tmp_path / "proj"
    base.mkdir()
    abs_bin = _mk_elf(base / "abs_godot")

    monkeypatch.setenv("GQT_GODOT_BIN", str(abs_bin))
    assert paths.resolve_env_godot_bin_relative(str(base)) == str(abs_bin)
    assert godot_bin_slot.get_godot_bin() == str(abs_bin)

    # 裸名（无路径分隔符）原样入槽，不拼 base_dir、不查文件存在性
    monkeypatch.setenv("GQT_GODOT_BIN", "godot")
    assert paths.resolve_env_godot_bin_relative(str(base)) == "godot"
    assert godot_bin_slot.get_godot_bin() == "godot"

    # 未设置与空白 env 清空既有槽并返回 None（杀 P-03 不清槽、P-04 返回 ''）
    godot_bin_slot.set_godot_bin("/pre/existing")
    monkeypatch.delenv("GQT_GODOT_BIN", raising=False)
    assert paths.resolve_env_godot_bin_relative(str(base)) is None
    assert godot_bin_slot.get_godot_bin() is None

    godot_bin_slot.set_godot_bin("/pre/existing2")
    monkeypatch.setenv("GQT_GODOT_BIN", "   ")
    assert paths.resolve_env_godot_bin_relative(str(base)) is None
    assert godot_bin_slot.get_godot_bin() is None


def test_apply_override_none_keeps_slot_and_strips_flag(tmp_path):
    base = tmp_path / "proj"
    rel_elf = _mk_elf(base / "rel" / "godot")

    godot_bin_slot.set_godot_bin("/keep/existing")
    paths.apply_godot_bin_override(None, base_dir=str(base))
    assert godot_bin_slot.get_godot_bin() == "/keep/existing"

    # 带首尾空白的相对 flag 路径先 strip 再按 base_dir 解析入槽
    paths.apply_godot_bin_override("  rel/godot  ", base_dir=str(base))
    assert godot_bin_slot.get_godot_bin() == os.path.abspath(
        os.path.join(str(base), "rel/godot")) == str(rel_elf)


def test_apply_and_env_error_labels_and_blank_flag(tmp_path, monkeypatch):
    for blank in ("", "   "):
        with pytest.raises(paths.BinaryConfigError) as ei:
            paths.apply_godot_bin_override(blank, base_dir=str(tmp_path))
        assert "non-empty" in str(ei.value)

    with pytest.raises(paths.BinaryConfigError) as ei_flag:
        paths.apply_godot_bin_override("missing/nope", base_dir=str(tmp_path))
    assert "--godot-bin" in str(ei_flag.value)

    monkeypatch.setenv("GQT_GODOT_BIN", "missing/env_nope")
    with pytest.raises(paths.BinaryConfigError) as ei_env:
        paths.resolve_env_godot_bin_relative(str(tmp_path))
    assert "GQT_GODOT_BIN" in str(ei_env.value)


# ─────────────────────── 解析链与 cli.main 会话槽装载恢复 ───────────────────────


def test_resolved_godot_path_slot_env_path_priority(tmp_path, monkeypatch):
    slot_bin = _mk_elf(tmp_path / "slot_godot")
    env_bin = _mk_elf(tmp_path / "env_godot")
    monkeypatch.setenv("GQT_GODOT_BIN", str(env_bin))

    godot_bin_slot.set_godot_bin(str(slot_bin))
    assert engine.resolved_godot_path() == str(slot_bin)
    assert engine.godot_command() == str(slot_bin)

    # 槽清空后回退 env（env 首尾空白剥离）
    godot_bin_slot.reset_godot_bin()
    monkeypatch.setenv("GQT_GODOT_BIN", f"  {env_bin}  ")
    assert engine.resolved_godot_path() == str(env_bin)

    # 槽与 env 均空 → PATH 首个可执行 godot；PATH 空 → None / 'godot'
    monkeypatch.delenv("GQT_GODOT_BIN", raising=False)
    pdir = tmp_path / "path_bin"
    pgodot = _mk_elf(pdir / "godot")
    monkeypatch.setenv("PATH", str(pdir))
    assert engine.resolved_godot_path() == str(pgodot)

    monkeypatch.setenv("PATH", str(tmp_path / "empty_path_dir"))
    assert engine.resolved_godot_path() is None
    assert engine.godot_command() == "godot"


def test_cli_main_restores_preset_slot_and_none_after_run(tmp_path, capsys,
                                                         monkeypatch):
    target = tmp_path / "f.gd"
    target.write_text("func a():\n\tpass\n", encoding="utf-8")
    flag_bin = _mk_elf(tmp_path / "flag_godot")
    pre_bin = _mk_elf(tmp_path / "pre_godot")
    monkeypatch.delenv("GQT_GODOT_BIN", raising=False)
    seen_inside: list = []

    def fake_run_coverage(**kwargs):
        seen_inside.append(godot_bin_slot.get_godot_bin())
        return {"tool": "measure.coverage", "ok": True, "summary": {},
                "failures": []}

    monkeypatch.setattr(cov_runner, "run_coverage", fake_run_coverage)
    argv = ["measure", "coverage", str(target), "--project-root",
            str(tmp_path), "--godot-bin", str(flag_bin)]

    # 情形 1：调用前槽为 None → 命令内槽为 flag 路径，退出后复位 None 且不写 env
    godot_bin_slot.reset_godot_bin()
    before_env = dict(os.environ)
    assert cli_mod.main(argv) == 0
    capsys.readouterr()
    assert seen_inside[-1] == str(flag_bin)
    assert godot_bin_slot.get_godot_bin() is None
    assert dict(os.environ) == before_env
    assert "GQT_GODOT_BIN" not in os.environ

    # 情形 2：调用前预置非 None 槽 → 命令内用 flag，退出后恢复原预置值（目标 L-10）
    godot_bin_slot.set_godot_bin(str(pre_bin))
    before_env2 = dict(os.environ)
    assert cli_mod.main(argv) == 0
    capsys.readouterr()
    assert seen_inside[-1] == str(flag_bin)
    assert godot_bin_slot.get_godot_bin() == str(pre_bin)
    assert dict(os.environ) == before_env2


def test_cli_main_restores_slot_on_handler_exception(tmp_path, capsys,
                                                     monkeypatch):
    target = tmp_path / "f.gd"
    target.write_text("func a():\n\tpass\n", encoding="utf-8")
    flag_bin = _mk_elf(tmp_path / "flag_godot")
    pre_bin = _mk_elf(tmp_path / "pre_godot")
    monkeypatch.delenv("GQT_GODOT_BIN", raising=False)

    def boom_run_coverage(**kwargs):
        raise RuntimeError("coverage-handler-boom")

    monkeypatch.setattr(cov_runner, "run_coverage", boom_run_coverage)
    argv = ["measure", "coverage", str(target), "--project-root",
            str(tmp_path), "--godot-bin", str(flag_bin)]

    godot_bin_slot.set_godot_bin(str(pre_bin))
    with pytest.raises(RuntimeError, match="coverage-handler-boom"):
        cli_mod.main(argv)
    capsys.readouterr()
    assert godot_bin_slot.get_godot_bin() == str(pre_bin)

    godot_bin_slot.reset_godot_bin()
    with pytest.raises(RuntimeError, match="coverage-handler-boom"):
        cli_mod.main(argv)
    capsys.readouterr()
    assert godot_bin_slot.get_godot_bin() is None


def test_cli_main_env_relative_channel_resolves_against_project_root(
        tmp_path, capsys, monkeypatch):
    root = tmp_path / "proj"
    rel_elf = _mk_elf(root / "sent" / "godot")
    (root / "f.gd").write_text("func a():\n\tpass\n", encoding="utf-8")
    elsewhere = tmp_path / "cli_cwd_elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    monkeypatch.setenv("GQT_GODOT_BIN", "sent/godot")
    godot_bin_slot.reset_godot_bin()
    seen: list = []

    def fake_run_coverage(**kwargs):
        seen.append(godot_bin_slot.get_godot_bin())
        return {"tool": "measure.coverage", "ok": True, "summary": {},
                "failures": []}

    monkeypatch.setattr(cov_runner, "run_coverage", fake_run_coverage)
    before_env = dict(os.environ)
    rc = cli_mod.main(["measure", "coverage", str(root / "f.gd"),
                       "--project-root", str(root)])
    capsys.readouterr()
    assert rc == 0
    assert seen == [str(rel_elf)]
    assert dict(os.environ) == before_env


# ─────────────────────── 子进程环境并入与 payload 盖章 ───────────────────────


def test_isolated_godot_env_merges_slot_and_restores_cleanly(monkeypatch):
    monkeypatch.delenv("GQT_GODOT_BIN", raising=False)
    monkeypatch.setenv(engine.IR_OVERRIDE_ENV, "should-be-stripped")
    godot_bin_slot.set_godot_bin("/slot/isolated_godot")

    with engine.isolated_godot_env() as env:
        assert env.get("GQT_GODOT_BIN") == "/slot/isolated_godot"
        assert engine.IR_OVERRIDE_ENV not in env
        assert env["HOME"] != os.environ["HOME"]
        root_dir = Path(env["TMPDIR"]).parent
        assert root_dir.is_dir()
    assert not root_dir.exists()
    assert os.environ.get(engine.IR_OVERRIDE_ENV) == "should-be-stripped"

    # 槽空时保留外部环境变量回退
    godot_bin_slot.reset_godot_bin()
    monkeypatch.setenv("GQT_GODOT_BIN", "/env/fallback_godot")
    with engine.isolated_godot_env() as env2:
        assert env2.get("GQT_GODOT_BIN") == "/env/fallback_godot"


def test_cold_run_once_env_merge_and_raw_passthrough(tmp_path, monkeypatch):
    (tmp_path / "addons" / "gut").mkdir(parents=True)
    (tmp_path / "addons" / "gut" / "gut_cmdln.gd").write_text(
        "extends SceneTree\n", encoding="utf-8")
    monkeypatch.setattr(cold, "require_import_cache", lambda root: None)
    monkeypatch.delenv("GQT_GODOT_BIN", raising=False)
    godot_bin_slot.set_godot_bin("/slot/cold_godot")
    captured: list = []

    def fake_spawn(argv, **kwargs):
        captured.append(kwargs.get("env"))
        return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

    def _run(raw_args, isolation, env_extra):
        captured.clear()
        req = RunRequest(
            project_root=str(tmp_path), raw_gut_args=raw_args,
            isolation=isolation, env_extra=env_extra,
            spawn=fake_spawn, command=lambda: "/slot/cold_godot",
            project_path=lambda root: str(root), gate=_NullGate, timeout_s=30)
        res = cold.run_once(req)
        assert res.rc == 0
        assert len(captured) == 1
        return captured[0]

    # 1) 标准非 raw 非隔离：会话槽并入子进程 env（杀 CD-01）
    env_a = _run(None, None, {"EXTRA_K": "v1"})
    assert env_a.get("GQT_GODOT_BIN") == "/slot/cold_godot"
    assert env_a.get("EXTRA_K") == "v1"

    # 2) raw 原样通道 + 无隔离：env_extra 原样透传（对象与键集完全一致）
    raw_extra = {"RAW_ONLY": "1"}
    env_b = _run(("-gdir=res://tests",), None, raw_extra)
    assert env_b is raw_extra and env_b == {"RAW_ONLY": "1"}

    # 3) raw + fresh 隔离：走基底 env 并并入会话槽，env_extra 后合并可覆盖
    env_c = _run(("-gdir=res://tests",), "fresh", {"EXTRA_K": "v3"})
    assert env_c.get("GQT_GODOT_BIN") == "/slot/cold_godot"
    assert env_c.get("EXTRA_K") == "v3"
    env_d = _run(("-gdir=res://tests",), "fresh",
                 {"GQT_GODOT_BIN": "/explicit/override"})
    assert env_d.get("GQT_GODOT_BIN") == "/explicit/override"


def test_exec_slot_rep_env_for_non_slot_merges_session_bin(tmp_path, monkeypatch):
    run_root = tmp_path / "plain_run_root"
    run_root.mkdir()
    assert not (run_root / exec_slot.SLOT_MARK).exists()
    monkeypatch.delenv("GQT_GODOT_BIN", raising=False)
    godot_bin_slot.set_godot_bin("/slot/rep_godot")

    env, xdg = exec_slot.rep_env_for(str(run_root), "uuidabcd1234", 0, 0)
    try:
        assert env.get("GQT_GODOT_BIN") == "/slot/rep_godot"
        assert env.get("XDG_DATA_HOME") == xdg and Path(xdg).is_dir()
    finally:
        shutil.rmtree(xdg, ignore_errors=True)


def test_projectroot_ensure_import_cache_passes_slot_env(tmp_path, monkeypatch):
    import godot_qa_toolkit.gutexec as gutexec_pkg
    root = tmp_path / "proj"
    root.mkdir()
    (root / "project.godot").write_text("config_version=5\n", encoding="utf-8")
    slot_bin = _mk_elf(tmp_path / "slot_import_godot")
    monkeypatch.delenv("GQT_AUTO_IMPORT", raising=False)
    monkeypatch.delenv("GQT_GODOT_BIN", raising=False)
    godot_bin_slot.set_godot_bin(str(slot_bin))

    req_calls: list = []

    def fake_require_import_cache(r):
        req_calls.append(r)
        if len(req_calls) == 1:
            raise RuntimeError("import cache incomplete")
        return None

    monkeypatch.setattr(gutexec_pkg, "require_import_cache", fake_require_import_cache)
    monkeypatch.setattr(perf_mod, "import_engine_slot",
                        lambda: nullcontext(None))
    seen: list = []

    def fake_run_godot(argv, **kwargs):
        seen.append((list(argv), kwargs.get("env")))
        return subprocess.CompletedProcess(argv, 0, stdout="ok", stderr="")

    monkeypatch.setattr(engine, "run_godot", fake_run_godot)
    projectroot.ensure_import_cache(str(root))
    assert len(req_calls) == 2 and len(seen) == 1
    argv, env = seen[0]
    assert "--import" in argv and argv[0] == str(slot_bin)
    assert env is not None and env.get("GQT_GODOT_BIN") == str(slot_bin)


def test_stamp_godot_bin_overwrites_stale_key_and_none(tmp_path):
    payloads = [{"godot_bin": "/stale/one", "x": 1}, {"x": 2}]
    godot_bin_slot.set_godot_bin("/bin/stamped")
    out = merging.stamp_godot_bin(payloads)
    assert out is payloads
    assert [p["godot_bin"] for p in out] == ["/bin/stamped", "/bin/stamped"]

    # 槽为 None 时也显式覆盖 payload 残留旧值（杀 setdefault 变异 MG-02）
    godot_bin_slot.reset_godot_bin()
    stale = [{"godot_bin": "/stale/leftover"}]
    out2 = merging.stamp_godot_bin(stale)
    assert "godot_bin" in out2[0] and out2[0]["godot_bin"] is None
