"""SEE-1825 D-014 前置补充 §SPEC-048：账本建账/续新拉起的 Godot 探针环境隔离判别。

裸启动内存探针（`renew_runtime.measure_child_peak_rss_mib` 与
`measure_machine_snapshot`）拉起的子进程，其真实看到的 `HOME`、`XDG_DATA_HOME`、
`TMPDIR` 必须是一次性隔离目录、绝不继承真实用户目录，且在探针结束后清理。
测试直接让子进程把自身 `os.environ` 的三项值写到指定输出文件再读回核验
（行为断言，不靠 spy 自证）；去掉隔离或改用继承环境时必红。零 Godot 依赖，
用 `sys.executable` 或临时 shell 脚本充当子进程 argv。
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys

from godot_qa_toolkit.measurement import ledger_gut_leg as lgl
from godot_qa_toolkit.measurement import renew_runtime as rr

_REAL_HOME = "/real/user/home"


def _plant_real_env(monkeypatch, tmp_path) -> dict:
    real = tmp_path / "real_user"
    for sub in ("home", "xdg", "tmp"):
        (real / sub).mkdir(parents=True)
    monkeypatch.setenv("HOME", str(real / "home"))
    monkeypatch.setenv("XDG_DATA_HOME", str(real / "xdg"))
    monkeypatch.setenv("TMPDIR", str(real / "tmp"))
    return {"HOME": str(real / "home"),
            "XDG_DATA_HOME": str(real / "xdg"),
            "TMPDIR": str(real / "tmp")}


def _assert_isolated(vals: dict, real_env: dict) -> None:
    for key in ("HOME", "XDG_DATA_HOME", "TMPDIR"):
        p = vals.get(key)
        assert p, f"子进程缺 {key}（未隔离）"
        assert p != real_env[key] and p != _REAL_HOME, f"{key} 继承了真实目录: {p}"
        assert not str(p).startswith(str(Path(real_env[key]).parent)), f"{key} 落在真实用户根下: {p}"
        assert Path(p).is_absolute()


def test_bare_boot_probe_child_sees_isolated_home_xdg_tmp_and_cleans_up(monkeypatch, tmp_path):
    real_env = _plant_real_env(monkeypatch, tmp_path)
    out_file = tmp_path / "child_seen.json"
    code = (
        "import json, os, sys\n"
        "json.dump({k: os.environ.get(k) for k in ('HOME','XDG_DATA_HOME','TMPDIR')},"
        " open(sys.argv[1], 'w'))\n")
    m = rr.measure_child_peak_rss_mib(
        [sys.executable, "-c", code, str(out_file)], timeout_s=15)
    assert m["rc"] == 0 and m["rss_mib"] > 0, m
    seen = json.loads(out_file.read_text(encoding="utf-8"))
    _assert_isolated(seen, real_env)
    assert not Path(seen["TMPDIR"]).exists(), "探针一次性临时目录用完后应清理"


def test_measured_machine_snapshot_probe_env_isolated_end_to_end(monkeypatch, tmp_path):
    real_env = _plant_real_env(monkeypatch, tmp_path)
    out_file = tmp_path / "snap_seen.json"
    script = tmp_path / "fake-godot.sh"
    script.write_text(
        "#!/bin/sh\nprintf '{\"HOME\":\"%s\",\"XDG_DATA_HOME\":\"%s\",\"TMPDIR\":\"%s\"}' "
        "\"$HOME\" \"$XDG_DATA_HOME\" \"$TMPDIR\" > \"" + str(out_file) + "\"\nexit 0\n",
        encoding="utf-8")
    script.chmod(0o755)
    snap = rr.measure_machine_snapshot(godot_bin=str(script),
                                       project_root=str(tmp_path))
    assert snap["engine_rss_mib"] > 0, snap
    seen = json.loads(out_file.read_text(encoding="utf-8"))
    _assert_isolated(seen, real_env)
    assert not Path(seen["TMPDIR"]).exists()


def test_probe_env_helper_public_pure_contract(tmp_path):
    env, cleanup_root = rr.isolated_probe_env()
    try:
        assert set(("HOME", "XDG_DATA_HOME", "TMPDIR")) <= set(env)
        for k in ("HOME", "XDG_DATA_HOME", "TMPDIR"):
            assert Path(env[k]).is_dir()
            assert str(Path(env[k]).resolve()).startswith(str(Path(cleanup_root).resolve()))
    finally:
        rr.remove_isolated_probe_env(cleanup_root)
    assert not Path(cleanup_root).exists()


def test_caller_env_extra_does_not_leak_real_home_or_xdg(monkeypatch, tmp_path):
    real_env = _plant_real_env(monkeypatch, tmp_path)
    out_file = tmp_path / "extra_seen.json"
    code = (
        "import json, os, sys\n"
        "json.dump({k: os.environ.get(k) for k in ('HOME','XDG_DATA_HOME','TMPDIR')},"
        " open(sys.argv[1], 'w'))\n")
    m = rr.measure_child_peak_rss_mib(
        [sys.executable, "-c", code, str(out_file)], timeout_s=15,
        env={"HOME": real_env["HOME"], "XDG_DATA_HOME": real_env["XDG_DATA_HOME"],
             "TMPDIR": real_env["TMPDIR"], "EXTRA_FLAG": "keep"})
    assert m["rc"] == 0
    seen = json.loads(out_file.read_text(encoding="utf-8"))
    _assert_isolated(seen, real_env)


def test_ledger_batch_env_isolation_single_source_consistent(tmp_path):
    env = lgl.batch_env({}, {}, str(tmp_path / "x"), str(tmp_path / "h"), str(tmp_path / "t"))
    assert env["XDG_DATA_HOME"] == str(tmp_path / "x")
    assert env["HOME"] == str(tmp_path / "h")
    assert env["TMPDIR"] == str(tmp_path / "t")
