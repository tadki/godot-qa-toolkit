"""SEE-1665 §SPEC-005：`gherkin mutate` 被外部终止不留变异态
（A-BUG-08 修复）。

契约：
- batch 通道**零磁盘 IR 改写**：每轮变异 IR 写 `<root>/.qa-cache/` 下的
  pid 标记临时副本，经 IR 覆盖环境变量（GQT_GHERKIN_IR_OVERRIDE）投喂
  生成的 GUT 进程——任意时刻（含 SIGTERM/SIGKILL 中途）磁盘 IR 与
  manifest `ir_hash` 逐字节一致（A-104 的 IR hash mismatch 安全门因此
  不再被触发，但门本身语义不变）；
- 临时副本用后即删；pid 标记 + 启动清扫：pid 已死的陈旧 scratch 在下次
  mutate 启动时回收（并发进程互不误删）；
- `gqt-godot-iso-*` 一次性隔离根带 pid 标记，下次启动时回收 pid 已死的
  根（存活进程的根不动；旧命名格式不动）。

测试自包含：临时目录 + fake GUT，零 Godot。
"""


from __future__ import annotations

import contextlib
import json
import os
import tempfile
from pathlib import Path

import pytest

from godot_qa_toolkit.gherkin import mutate_runner
from godot_qa_toolkit.gutexec.engine import isolated_godot_env
from godot_qa_toolkit.gherkin.mutate import Mutant

IR_ORIGINAL = {
    "ops_version": "gherkin-ir/4",
    "feature": "F",
    "source_path": "/x/f.feature",
    "cases": [{
        "scenario": "S", "scenario_line": 2, "example_row_line": 6,
        "values": {"left": "7"},
        "steps": [{"keyword": "Then", "text": "hp is 7", "line": 5}],
        "types": {"left": "numeric"},
        "then_unchanged": [], "mutation_exempt": False,
        "test_name": "test_s_000_00",
    }],
}

GUT_OK_OUTPUT = "* test_s_000_00\n-is scenario\n"


def _make_mutant() -> Mutant:
    return Mutant(mutant_id="m1", case_test_name="test_s_000_00",
                  target="left", kind="numeric", original="7", mutated="8",
                  rationale="+1")


def _setup_project(tmp_path: Path) -> tuple[Path, Path]:
    root = tmp_path / "proj"
    ir_dir = root / "gherkin" / "ir"
    ir_dir.mkdir(parents=True)
    ir_path = ir_dir / "demo.json"
    original_json = json.dumps(IR_ORIGINAL, ensure_ascii=False,
                               indent=2, sort_keys=True)
    ir_path.write_text(original_json, encoding="utf-8")
    return root, ir_path


def test_batch_channel_never_rewrites_disk_ir(tmp_path, monkeypatch):
    """batch 通道逐轮运行期间与结束后，磁盘 IR 逐字节保持原样；变异 IR
    只存在于 .qa-cache 临时副本，经 IR 覆盖环境变量投喂。"""
    root, ir_path = _setup_project(tmp_path)
    original_bytes = ir_path.read_bytes()
    observed: list[dict] = []

    def fake_run_gut(r, timeout_s, feature_key, env_extra=None):
        observed.append({
            "ir_on_disk_unchanged": ir_path.read_bytes() == original_bytes,
            "env_extra": dict(env_extra or {}),
        })
        qa_cache = r / ".qa-cache"
        overrides = list(qa_cache.glob("gqt-gherkin-mutate-*/mutant_*.json"))
        observed[-1]["override_file"] = (
            overrides[0].read_text(encoding="utf-8") if overrides else None)
        return 0, GUT_OK_OUTPUT

    monkeypatch.setattr(mutate_runner, "_run_gut", fake_run_gut)
    verdicts = mutate_runner._run_batch_channel(root, IR_ORIGINAL,
                                                [_make_mutant()], 120,
                                                "demo")
    assert all(v["ir_on_disk_unchanged"] for v in observed)
    assert len(observed) == 1
    env_extra = observed[0]["env_extra"]
    assert "GQT_GHERKIN_IR_OVERRIDE" in env_extra
    override_res = env_extra["GQT_GHERKIN_IR_OVERRIDE"]
    assert override_res.startswith("res://")
    # 覆盖文件内容 = 变异 IR（mutated 值 8），与磁盘 IR（原值 7）不同
    assert observed[0]["override_file"] is not None
    override_ir = json.loads(observed[0]["override_file"])
    disk_ir = json.loads(ir_path.read_text(encoding="utf-8"))
    assert override_ir["cases"][0]["values"]["left"] == "8"
    assert disk_ir["cases"][0]["values"]["left"] == "7"
    assert ir_path.read_bytes() == original_bytes
    assert verdicts[0][1] == "survived"


def test_batch_channel_scratch_removed_after_run(tmp_path, monkeypatch):
    root, ir_path = _setup_project(tmp_path)
    monkeypatch.setattr(mutate_runner, "_run_gut",
                        lambda r, t, feature_key, env_extra=None: (0, GUT_OK_OUTPUT))
    mutate_runner._run_batch_channel(root, IR_ORIGINAL,
                                     [_make_mutant()], 120, "demo")
    leftovers = list((root / ".qa-cache").glob("gqt-gherkin-mutate-*"))
    assert leftovers == []


def test_mutate_startup_sweeps_dead_pid_scratch(tmp_path, monkeypatch):
    """上次被杀进程留下的 scratch（pid 已死）在本进程 mutate 启动清扫中
    被回收；存活进程（本 pid）的 scratch 不动。"""
    root, _ = _setup_project(tmp_path)
    cache = root / ".qa-cache"
    cache.mkdir(parents=True)
    dead = subprocess_run_true_pid()
    stale = cache / f"gqt-gherkin-mutate-{dead}-deadbeef"
    stale.mkdir()
    (stale / "mutant_0000.json").write_text("{}", encoding="utf-8")
    live = cache / f"gqt-gherkin-mutate-{os.getpid()}-cafebabe"
    live.mkdir()
    mutate_runner._sweep_stale_mutate_scratch(root)
    assert not stale.exists()
    assert live.is_dir()


def test_isolated_env_sweeps_dead_pid_iso_roots(tmp_path, monkeypatch):
    """`gqt-godot-iso-*` 带 pid 标记；进入隔离环境时回收 pid 已死的根，
    存活进程的根与本进程新根不受影响；旧命名格式不识别、不动。"""
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    dead = subprocess_run_true_pid()
    stale = tmp_path / f"gqt-godot-iso-{dead}-abcd1234"
    stale.mkdir()
    (stale / "home").mkdir()
    live = tmp_path / f"gqt-godot-iso-{os.getpid()}-beefcafe"
    live.mkdir()
    legacy = tmp_path / "gqt-godot-iso-legacy01"
    legacy.mkdir()
    cm = isolated_godot_env()
    env = cm.__enter__()
    try:
        assert not stale.exists()
        assert live.is_dir()
        assert legacy.is_dir()
        new_root = Path(env["HOME"]).parent
        assert new_root.name.startswith(
            f"gqt-godot-iso-{os.getpid()}-")
    finally:
        cm.__exit__(None, None, None)
    # 本进程的根只归本进程生命周期管理——退出只销毁本调用新建的根
    assert live.is_dir()


def subprocess_run_true_pid() -> int:
    """拿到一个确定已死的 pid（子进程退出并 wait 后其 pid 即非存活）。"""
    import subprocess as _sp

    proc = _sp.Popen(["true"])
    pid = proc.pid
    proc.wait()
    return pid


def test_isolated_env_strips_inherited_ir_override(tmp_path, monkeypatch):
    """§SPEC-014①：`GQT_GHERKIN_IR_OVERRIDE` 是 mutate batch 通道的专用
    投喂变量——`isolated_godot_env()` 默认剥离父环境继承来的该变量，普通
    `gherkin run` / 私有套件 / validator / measure gherkin 臂的 Godot 子
    进程环境里没有它（三件哈希绑定不可被环境变量绕过）；mutate batch 经
    `env_extra` 在剥离后的隔离环境上显式加回，仍能到达 Godot 子进程。"""
    override = "GQT_GHERKIN_IR_OVERRIDE"
    monkeypatch.setenv(override, "/evil/override.json")
    with isolated_godot_env() as env:
        assert override not in env  # 普通启动：父环境值被剥离

    # mutate batch：env_extra 在剥离后的隔离环境上显式加回 → 子进程可见
    root, _ir_path = _setup_project(tmp_path)
    captured: "list[dict]" = []

    def fake_spawn(argv, capture_output=True, text=True, timeout=None,
                   cwd=None, env=None):
        captured.append({"argv": list(argv), "env": dict(env or {})})

        class R:
            returncode = 0
            stdout = GUT_OK_OUTPUT
            stderr = ""

        return R()

    monkeypatch.setattr(mutate_runner, "spawn_godot", fake_spawn)
    monkeypatch.setattr(mutate_runner, "godot_command",
                        lambda: "/fake/godot")
    monkeypatch.setattr(mutate_runner, "GlobalGodotGate",
                        lambda root, **kwargs: contextlib.nullcontext())
    rc, _out = mutate_runner._run_gut(
        root, 60, "demo", env_extra={override: "res://x.json"})
    assert rc == 0
    assert override in captured[0]["env"]
    assert captured[0]["env"]["HOME"] != os.environ.get("HOME")
