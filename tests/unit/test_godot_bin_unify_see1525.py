"""SEE-1525 §SPEC-001/002/006：Godot 二进制定位单一解析源 + per-component
--godot-bin 覆盖 + 未设变量行为冻结（opt-in 红线）。

- §SPEC-001：coverage 启动点（coverage/runner.py 旧 :494 硬编码 "godot"）
  接入 godot_command() 同源解析——env 设定时不被 PATH 首匹配劫持。
- §SPEC-002：--godot-bin > GQT_GODOT_BIN > PATH 三级优先，mutation /
  coverage / gherkin run|mutate 同语义；--path 形态随 detect_binary_kind()
  同源（win64 /mnt/→wslpath 转换保留，linux 原样不转换）；executor 预热
  同源。
- §SPEC-006 冻结红线：未设 env 且未传 flag 时，解析结果与 af728f5 同款
  （PATH 首匹配 / 字面量 "godot" 兜底），coverage 子进程不新增注入键。
"""


from __future__ import annotations

from godot_qa_toolkit.gutexec import godot_bin_slot  # noqa: F401 — SEE-1831② 补丁目标随迁（E4a 可见）
from godot_qa_toolkit.gutexec import paths  # noqa: F401 — SEE-1831② 补丁目标随迁（E4a 可见）
from godot_qa_toolkit.measurement import arms_exec  # noqa: F401 — SEE-1831② 补丁目标随迁（E4a 可见）
from godot_qa_toolkit.measurement import arms_gate  # noqa: F401 — SEE-1831② 补丁目标随迁（E4a 可见）
from godot_qa_toolkit.mutation import runner_plan  # noqa: F401 — SEE-1831② 补丁目标随迁（E4a 可见）
from godot_qa_toolkit.mutation import runner_batch  # noqa: F401 — SEE-1831② 补丁目标随迁（E4a 可见）


import json
import os
import subprocess as stdlib_subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from godot_qa_toolkit.coverage import runner as cov_runner
from godot_qa_toolkit.mutation import executor as mexec
from godot_qa_toolkit.gutexec import engine as inject
from godot_qa_toolkit.mutation import runner as mrunner

ELF_MAGIC = b"\x7fELF" + b"\x00" * 8


def _mk_binary(tmp_path: Path, name: str, content: bytes = ELF_MAGIC) -> Path:
    p = tmp_path / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(content)
    p.chmod(0o755)
    return p


@pytest.fixture(autouse=True)
def _fresh_kind_cache():
    inject.reset_binary_kind_cache()
    yield
    inject.reset_binary_kind_cache()


@pytest.fixture(autouse=True)
def _env_guard(monkeypatch):
    # apply_godot_bin_override 直接写 os.environ——经 monkeypatch 登记恢复
    # 点，防真实全局 GQT_GODOT_BIN（~/.bashrc 导出）跨用例泄漏。
    monkeypatch.setenv("GQT_GODOT_BIN", os.getenv("GQT_GODOT_BIN", ""))
    yield


def _mk_gut_project(tmp_path: Path) -> tuple[Path, Path]:
    (tmp_path / "addons" / "gut").mkdir(parents=True)
    (tmp_path / "addons" / "gut" / "gut_cmdln.gd").write_text("# gut\n")
    target = tmp_path / "calc.gd"
    target.write_text("func add(a, b):\n\treturn a + b\n", encoding="utf-8")
    return tmp_path, target


def _fake_gut_run(seen: dict):
    def fake_run(argv, **kwargs):
        seen["argv"] = list(argv)
        seen["kwargs"] = kwargs
        return SimpleNamespace(returncode=0, stdout="* test_ok", stderr="")
    return fake_run


class TestApplyGodotBinOverride:
    def test_flag_overrides_env(self, tmp_path, monkeypatch):
        elf_a = _mk_binary(tmp_path, "godot_a")
        elf_b = _mk_binary(tmp_path, "godot_b")
        monkeypatch.setenv("GQT_GODOT_BIN", str(elf_a))
        inject.apply_godot_bin_override(str(elf_b))
        assert inject.godot_command() == str(elf_b)
        assert inject.detect_binary_kind() == "linux"

    def test_env_used_when_flag_absent(self, tmp_path, monkeypatch):
        elf_a = _mk_binary(tmp_path, "godot_a")
        monkeypatch.setenv("GQT_GODOT_BIN", str(elf_a))
        inject.apply_godot_bin_override(None)
        assert inject.godot_command() == str(elf_a)

    def test_blank_explicit_raises(self):
        with pytest.raises(inject.BinaryConfigError, match="--godot-bin"):
            inject.apply_godot_bin_override("   ")

    def test_missing_path_raises_with_flag_label(self, tmp_path):
        with pytest.raises(inject.BinaryConfigError,
                           match=r"--godot-bin path does not exist"):
            inject.apply_godot_bin_override(str(tmp_path / "no_such"))

    def test_not_executable_raises(self, tmp_path):
        p = tmp_path / "noexec"
        p.write_bytes(ELF_MAGIC)
        with pytest.raises(inject.BinaryConfigError,
                           match=r"--godot-bin path is not executable"):
            inject.apply_godot_bin_override(str(p))


class TestPathFormSameSource:
    """--path 形态随 detect_binary_kind() 同源（HIGH 风险面）：linux 二进制
    不得收到 Windows 形式 --path，win64 通道转换行为逐字节保留。"""

    def test_win64_converts_mnt(self, monkeypatch):
        monkeypatch.setattr(paths, "wslpath_win", lambda p: "D:\\proj")
        assert paths.godot_project_path("/mnt/d/proj", kind="win64") == "D:\\proj"

    def test_linux_keeps_mnt_raw(self):
        assert paths.godot_project_path("/mnt/d/proj", kind="linux") == "/mnt/d/proj"

    def test_kind_none_resolves_via_detect(self, tmp_path, monkeypatch):
        elf = _mk_binary(tmp_path, "godot_lin")
        exe = _mk_binary(tmp_path, "Godot_win64.exe", b"MZ\x90\x00")
        monkeypatch.setattr(paths, "wslpath_win", lambda p: "D:\\proj")
        monkeypatch.setenv("GQT_GODOT_BIN", str(elf))
        assert paths.godot_project_path("/mnt/d/proj") == "/mnt/d/proj"
        monkeypatch.setenv("GQT_GODOT_BIN", str(exe))
        inject.reset_binary_kind_cache()
        assert paths.godot_project_path("/mnt/d/proj") == "D:\\proj"

    def test_relative_and_abs_non_mnt_untouched(self):
        assert paths.godot_project_path("rel/proj", kind="win64") == "rel/proj"
        assert paths.godot_project_path("/home/x/proj", kind="win64") == "/home/x/proj"
        assert paths.godot_project_path("rel/proj", kind="linux") == "rel/proj"

    def test_mutation_runner_delegates(self, tmp_path, monkeypatch):
        exe = _mk_binary(tmp_path, "Godot_win64.exe", b"MZ\x90\x00")
        elf = _mk_binary(tmp_path, "godot_lin")
        monkeypatch.setattr(paths, "wslpath_win", lambda p: "D:\\proj")
        monkeypatch.setenv("GQT_GODOT_BIN", str(exe))
        assert mrunner._godot_project_path("/mnt/d/proj") == "D:\\proj"
        monkeypatch.setenv("GQT_GODOT_BIN", str(elf))
        inject.reset_binary_kind_cache()
        assert mrunner._godot_project_path("/mnt/d/proj") == "/mnt/d/proj"

    def test_coverage_runner_delegates(self, tmp_path, monkeypatch):
        elf = _mk_binary(tmp_path, "godot_lin")
        exe = _mk_binary(tmp_path, "Godot_win64.exe", b"MZ\x90\x00")
        monkeypatch.setattr(paths, "wslpath_win", lambda p: "D:\\proj")
        monkeypatch.setenv("GQT_GODOT_BIN", str(elf))
        assert cov_runner._godot_project_path("/mnt/d/proj") == "/mnt/d/proj"
        monkeypatch.setenv("GQT_GODOT_BIN", str(exe))
        inject.reset_binary_kind_cache()
        assert cov_runner._godot_project_path("/mnt/d/proj") == "D:\\proj"


class TestPrewarmWiring:
    def _prewarm(self, tmp_path, monkeypatch) -> dict:
        root = tmp_path / "proj"
        root.mkdir()
        (root / "project.godot").write_text("config/name=\"t\"\n")
        seen: dict = {}
        # SEE-1571 A5 §SPEC-506 seam 重锚 → SEE-1704 M6 再锚：预热拉起已
        # 并入 gutexec/engine（run_godot 原语），patch 面落在 engine 自身
        # 命名空间（inject 是经 sys.modules 指向 engine 的同一模块对象）。
        # 旧 seam（mproof.subprocess / mexec.subprocess）不再命中拉起点；
        # 本钉子不得因 prewarm 侧该 import 的去留而失效。
        monkeypatch.setattr(inject, "subprocess", SimpleNamespace(
            run=_fake_gut_run(seen),
            TimeoutExpired=stdlib_subprocess.TimeoutExpired))
        mexec.prewarm_import(str(root))
        return seen

    def test_seam_does_not_depend_on_executor_subprocess_import(
            self, tmp_path, monkeypatch):
        """重锚实证 + LOW-1 收口（Final Review）：假替身只存在于 engine
        命名空间，executor 不再携带 subprocess 导入。"""
        seen = self._prewarm(tmp_path, monkeypatch)
        assert seen["argv"][1:] == ["--headless", "--import", "--path",
                                    str(tmp_path / "proj")]
        assert inject.subprocess.run.__name__ == "fake_run"
        assert not hasattr(mexec, "subprocess"), (
            "executor 不得再携带 subprocess 导入——LOW-1 死 seam 已删除，"
            "测试 patch 面唯一落在 engine 命名空间")

    def test_env_set_uses_resolved_binary(self, tmp_path, monkeypatch):
        elf = _mk_binary(tmp_path / "bin", "godot_lin")
        monkeypatch.setenv("GQT_GODOT_BIN", str(elf))
        seen = self._prewarm(tmp_path, monkeypatch)
        assert seen["argv"][0] == str(elf)

    def test_unset_empty_path_falls_back_literal_af728f5(self, tmp_path,
                                                         monkeypatch):
        monkeypatch.setenv("PATH", str(tmp_path / "empty"))
        monkeypatch.delenv("GQT_GODOT_BIN", raising=False)
        seen = self._prewarm(tmp_path, monkeypatch)
        assert seen["argv"][0] == "godot"

    def test_argv_tail_unchanged(self, tmp_path, monkeypatch):
        elf = _mk_binary(tmp_path / "bin", "godot_lin")
        monkeypatch.setenv("GQT_GODOT_BIN", str(elf))
        seen = self._prewarm(tmp_path, monkeypatch)
        root = tmp_path / "proj"
        assert seen["argv"][1:] == ["--headless", "--import", "--path",
                                    str(root)]


class TestCliGodotBin:
    def test_flag_registered_on_all_godot_launching_subcommands(self):
        from godot_qa_toolkit.cli import build_parser
        for argv in (
            ["mutation", "f.gd", "--project-root", "r", "--godot-bin", "/x"],
            ["measure", "coverage", "f.gd", "--project-root", "r", "--godot-bin", "/x"],
            ["gherkin", "run", "--project-root", "r", "--key", "k",
             "--godot-bin", "/x"],
            ["gherkin", "mutate", "--project-root", "r", "--key", "k",
             "--godot-bin", "/x"],
        ):
            args = build_parser().parse_args(argv)
            assert args.godot_bin == "/x"

    def test_compile_has_no_godot_bin(self):
        from godot_qa_toolkit.cli import build_parser
        with pytest.raises(SystemExit):
            build_parser().parse_args(
                ["gherkin", "compile", "f.feature", "--project-root", "r",
                 "--godot-bin", "/x"])

    def _run_main(self, argv, capsys):
        from godot_qa_toolkit.cli import main
        rc = main(argv)
        out = capsys.readouterr().out
        return rc, json.loads(out)

    def test_mutation_invalid_override_contract(self, capsys):
        rc, payload = self._run_main(
            ["mutation", "f.gd", "--project-root", "r",
             "--godot-bin", "/no/such"], capsys)
        assert rc == 1
        assert payload["tool"] == "mutation"
        assert payload["ok"] is False
        assert "--godot-bin" in payload["summary"]["error"]

    def test_coverage_invalid_override_contract(self, capsys):
        rc, payload = self._run_main(
            ["measure", "coverage", "f.gd", "--project-root", "r",
             "--godot-bin", "/no/such"], capsys)
        assert rc == 1
        assert payload["tool"] == "measure.coverage"
        assert payload["ok"] is False
        assert "--godot-bin" in payload["summary"]["error"]

    def test_accept_run_invalid_override_contract(self, capsys):
        rc, payload = self._run_main(
            ["gherkin", "run", "--project-root", "r", "--key", "k",
             "--godot-bin", "/no/such"], capsys)
        assert rc == 1
        assert payload["tool"] == "gherkin"
        assert payload["ok"] is False
        assert "--godot-bin" in payload["summary"]["error"]

    def test_accept_mutate_invalid_override_contract(self, capsys):
        rc, payload = self._run_main(
            ["gherkin", "mutate", "--project-root", "r", "--key", "k",
             "--godot-bin", "/no/such"], capsys)
        assert rc == 1
        assert payload["tool"] == "gherkin"
        assert payload["ok"] is False
        assert "--godot-bin" in payload["summary"]["error"]

    def test_coverage_flag_visible_to_runner(self, tmp_path, capsys,
                                             monkeypatch):
        elf = _mk_binary(tmp_path / "bin", "godot_lin")
        target = tmp_path / "f.gd"
        target.write_text("func a():\n\tpass\n")
        captured: dict = {}

        def fake_run_coverage(**kwargs):
            captured["env_bin"] = godot_bin_slot.get_godot_bin() or os.getenv("GQT_GODOT_BIN")
            return {"tool": "measure.coverage", "ok": True, "summary": {},
                    "failures": []}

        monkeypatch.setattr(cov_runner, "run_coverage", fake_run_coverage)
        rc, payload = self._run_main(
            ["measure", "coverage", str(target), "--project-root", str(tmp_path),
             "--godot-bin", str(elf)], capsys)
        assert rc == 0
        assert payload["ok"] is True
        assert captured["env_bin"] == str(elf)

    def test_accept_run_flag_visible_to_runner(self, tmp_path, capsys,
                                               monkeypatch):
        from godot_qa_toolkit.gherkin import run as accept_run
        elf = _mk_binary(tmp_path / "bin", "godot_lin")
        captured: dict = {}

        def fake_run_suite(root, feature_key, timeout_s=120):
            captured["env_bin"] = godot_bin_slot.get_godot_bin() or os.getenv("GQT_GODOT_BIN")
            return {"tool": "gherkin", "ok": True, "summary": {},
                    "failures": []}

        monkeypatch.setattr(accept_run, "run_suite", fake_run_suite)
        rc, payload = self._run_main(
            ["gherkin", "run", "--project-root", str(tmp_path), "--key", "k",
             "--godot-bin", str(elf)], capsys)
        assert rc == 0
        assert captured["env_bin"] == str(elf)


class TestFreezeUnset:
    """§SPEC-006：未设变量路径冻结——win64 env 通道键集与 af728f5 一致，
    未传 flag 时 CLI 不触碰 GQT_GODOT_BIN。"""

    def test_mutant_env_win64_keyset_frozen(self, tmp_path, monkeypatch):
        monkeypatch.delenv("GQT_GODOT_BIN", raising=False)
        monkeypatch.setenv("PATH", str(tmp_path / "empty"))
        monkeypatch.setattr(paths, "wslpath_win", lambda p: "D:\\" + p)
        env_extra, cfg = inject.mutant_env(str(tmp_path / "cfg.json"),
                                           str(tmp_path / "user"))
        assert set(env_extra) == {"XDG_DATA_HOME", "APPDATA",
                                  "GQT_MUTATION_CFG", "WSLENV"}

    def test_unset_cli_leaves_env_untouched(self, tmp_path, capsys,
                                            monkeypatch):
        from godot_qa_toolkit.cli import main
        target = tmp_path / "f.gd"
        target.write_text("func a():\n\tpass\n")
        captured: dict = {}

        def fake_run_coverage(**kwargs):
            captured["had_env"] = "GQT_GODOT_BIN" in os.environ
            return {"tool": "measure.coverage", "ok": True, "summary": {},
                    "failures": []}

        monkeypatch.delenv("GQT_GODOT_BIN", raising=False)
        monkeypatch.setattr(cov_runner, "run_coverage", fake_run_coverage)
        rc = main(["measure", "coverage", str(target), "--project-root", str(tmp_path)])
        assert rc == 0
        assert captured["had_env"] is False


class TestFixRoundF1F2:
    """修复轮 F-1/F-2（hardener 上报，Leader 复现确认）回归钉子。

    F-1：coverage / gherkin run|mutate 的显式二进制配置错误（env 或 flag 非法
    路径）必须走统一 JSON 错误契约（ok:false + summary.error + failures），且
    先于任何其他校验（GUT runner 缺失不得掩盖二进制配置错误）。
    F-2：命令级覆盖注入后 binary kind 必须重新判定——coverage / accept 不得
    沿用同进程旧缓存；--path 形态与 timing 键成分取覆盖后真实类型。
    """

    def _run_main(self, argv, capsys):
        from godot_qa_toolkit.cli import main
        rc = main(argv)
        out = capsys.readouterr().out
        return rc, json.loads(out)

    def _mk_target(self, tmp_path: Path) -> Path:
        target = tmp_path / "f.gd"
        target.write_text("func a():\n\tpass\n", encoding="utf-8")
        return target

    def test_coverage_invalid_env_contract_not_traceback(self, tmp_path,
                                                         capsys, monkeypatch):
        monkeypatch.setenv("GQT_GODOT_BIN", "/no/such")
        target = self._mk_target(tmp_path)
        rc, payload = self._run_main(
            ["measure", "coverage", str(target), "--project-root", str(tmp_path)], capsys)
        assert rc == 1
        assert payload["tool"] == "measure.coverage"
        assert payload["ok"] is False
        assert "GQT_GODOT_BIN" in payload["summary"]["error"]
        assert "GQT_GODOT_BIN" in payload["failures"][0]["reason"]

    def test_accept_run_invalid_env_contract(self, tmp_path, capsys,
                                             monkeypatch):
        monkeypatch.setenv("GQT_GODOT_BIN", "/no/such")
        rc, payload = self._run_main(
            ["gherkin", "run", "--project-root", str(tmp_path), "--key", "k"],
            capsys)
        assert rc == 1
        assert payload["tool"] == "gherkin"
        assert payload["ok"] is False
        assert "GQT_GODOT_BIN" in payload["summary"]["error"]

    def test_accept_mutate_invalid_env_contract(self, tmp_path, capsys,
                                                monkeypatch):
        monkeypatch.setenv("GQT_GODOT_BIN", "/no/such")
        rc, payload = self._run_main(
            ["gherkin", "mutate", "--project-root", str(tmp_path), "--key", "k"],
            capsys)
        assert rc == 1
        assert payload["tool"] == "gherkin"
        assert payload["ok"] is False
        assert "GQT_GODOT_BIN" in payload["summary"]["error"]

    def test_accept_binary_config_precedes_gut_check(self, tmp_path, capsys,
                                                     monkeypatch):
        # 项目根无 addons/gut：若 GUT 校验先行会以 "GUT runner not found"
        # 掩盖二进制配置错误——二进制契约必须先行。
        monkeypatch.setenv("GQT_GODOT_BIN", "/no/such")
        rc, payload = self._run_main(
            ["gherkin", "run", "--project-root", str(tmp_path), "--key", "k"],
            capsys)
        assert "GQT_GODOT_BIN" in payload["summary"]["error"]
        assert "GUT runner" not in payload["summary"]["error"]

    def test_mutation_invalid_env_contract_unchanged(self, tmp_path, capsys,
                                                     monkeypatch):
        # 行为不退化钉子：mutation env 通道契约形态保持（修复轮重构不得动它）。
        monkeypatch.setenv("GQT_GODOT_BIN", "/no/such")
        target = self._mk_target(tmp_path)
        rc, payload = self._run_main(
            ["mutation", str(target), "--project-root", str(tmp_path)], capsys)
        assert rc == 1
        assert payload["tool"] == "mutation"
        assert payload["ok"] is False
        assert "GQT_GODOT_BIN" in payload["summary"]["error"]

    def test_kind_repinned_after_flag_switch_same_process(self, tmp_path,
                                                          monkeypatch):
        elf = _mk_binary(tmp_path, "godot_lin")
        exe = _mk_binary(tmp_path, "Godot_w64.exe", b"MZ\x90\x00")
        monkeypatch.setattr(paths, "wslpath_win", lambda p: "D:\\proj")
        monkeypatch.setenv("GQT_GODOT_BIN", str(elf))
        assert inject.detect_binary_kind() == "linux"
        from godot_qa_toolkit.cli import _apply_godot_bin_or_contract
        ns = SimpleNamespace(godot_bin=str(exe))
        assert _apply_godot_bin_or_contract("measure.coverage", ns) is None
        # F-2 主断言：无手动 reset，缓存已随覆盖重判
        assert inject.detect_binary_kind() == "win64"
        assert paths.godot_project_path("/mnt/d/proj") == "D:\\proj"

    def test_kind_repinned_after_env_switch_same_process(self, tmp_path,
                                                         monkeypatch):
        elf = _mk_binary(tmp_path, "godot_lin")
        exe = _mk_binary(tmp_path, "Godot_w64.exe", b"MZ\x90\x00")
        monkeypatch.setenv("GQT_GODOT_BIN", str(elf))
        assert inject.detect_binary_kind() == "linux"
        monkeypatch.setenv("GQT_GODOT_BIN", str(exe))
        from godot_qa_toolkit.cli import _apply_godot_bin_or_contract
        assert _apply_godot_bin_or_contract("gherkin", SimpleNamespace(godot_bin=None)) is None
        assert inject.detect_binary_kind() == "win64"

    def test_cli_coverage_flag_switch_repins_kind(self, tmp_path, capsys,
                                                  monkeypatch):
        elf = _mk_binary(tmp_path, "godot_lin")
        exe = _mk_binary(tmp_path, "Godot_w64.exe", b"MZ\x90\x00")
        target = self._mk_target(tmp_path)
        captured: dict = {}

        def fake_run_coverage(**kwargs):
            captured["kind"] = inject.detect_binary_kind()
            return {"tool": "measure.coverage", "ok": True, "summary": {},
                    "failures": []}

        monkeypatch.setattr(cov_runner, "run_coverage", fake_run_coverage)
        rc1, _ = self._run_main(
            ["measure", "coverage", str(target), "--project-root", str(tmp_path),
             "--godot-bin", str(elf)], capsys)
        rc2, _ = self._run_main(
            ["measure", "coverage", str(target), "--project-root", str(tmp_path),
             "--godot-bin", str(exe)], capsys)
        assert rc1 == 0 and rc2 == 0
        assert captured["kind"] == "win64"

    def test_unset_env_dispatch_proceeds_after_pin(self, tmp_path, capsys,
                                                   monkeypatch):
        # 冻结面（§SPEC-079 B 恢复）：unset + 无 flag 时重判不抛错，派发
        # 照常（PATH 空解析兜底）——启动校验延迟到真实拉起点
        # （spawn_godot），mock 生效前不再静态拦截。
        monkeypatch.delenv("GQT_GODOT_BIN", raising=False)
        monkeypatch.setenv("PATH", str(tmp_path / "empty"))
        inject.reset_binary_kind_cache()
        target = self._mk_target(tmp_path)
        captured: dict = {}

        def fake_run_coverage(**kwargs):
            captured["called"] = True
            return {"tool": "measure.coverage", "ok": True, "summary": {},
                    "failures": []}

        monkeypatch.setattr(cov_runner, "run_coverage", fake_run_coverage)
        assert inject.detect_binary_kind() == "win64"
        rc, payload = self._run_main(
            ["measure", "coverage", str(target), "--project-root", str(tmp_path)], capsys)
        assert rc == 0
        assert captured["called"] is True


def _spawn_worker_load(payload):
    """spawn 池工作进程入口（模块级 picklable）：执行生产 worker 侧
    实际使用的装载逻辑（`_chunk_worker` 入口 with 块里的同款
    `godot_bin_slot.use_godot_bin`），回传装载后的槽值与解析结果。"""
    from godot_qa_toolkit.gutexec import godot_bin_slot
    from godot_qa_toolkit.gutexec.engine import resolved_godot_path
    with godot_bin_slot.use_godot_bin(payload.get("godot_bin")):
        return {"slot": godot_bin_slot.get_godot_bin(),
                "resolved": resolved_godot_path()}


def test_spawn_worker_propagates_godot_bin_via_payload(tmp_path,
                                                       monkeypatch):
    """SEE-1836-s3 §SPEC-010（目标52/53）：生产通道是 payload 穿线——
    executor 的 `_build_chunks` 与 caliper 的 `_chunk_payloads` 两个构造
    方都经 `merging.stamp_godot_bin` 盖章，工作进程经 `_chunk_worker`
    入口的 `use_godot_bin` 按装载。本测对两个构造方各断言槽快照等于
    指定路径，再在 spawn 启动方式的工作进程里用同款装载逻辑验证解析；
    不带该键的 payload 装载后槽为空（校准侧漏盖即在此变红）。"""
    import multiprocessing
    from concurrent.futures import ProcessPoolExecutor

    from godot_qa_toolkit.gutexec import godot_bin_slot

    elf = _mk_binary(tmp_path / "bin", "godot_spawn")
    godot_bin_slot.set_godot_bin(str(elf))

    # 构造方 1：executor._build_chunks 分片带槽快照（位点收集走 seam 替身，
    # 与 test_see1606_h1_hardener 同款——本测只关心盖章，不关心收集）
    from godot_qa_toolkit.mutation import executor as _executor
    chunk = {"file": str(tmp_path / "x.gd"), "total_sites": 1,
             "retry_ids": [1]}
    monkeypatch.setattr(_executor, "_plan_file_chunks",
                        lambda *a, **k: ([chunk], None, None))
    chunks, _settled, _v2ctx = _executor._build_chunks(
        [str(tmp_path / "x.gd")], str(tmp_path), 50, 60, None, 1)
    assert chunks, "夹具必须产出至少一个分片"
    assert all(c["godot_bin"] == str(elf) for c in chunks), \
        "executor 构造方必须给每个分片盖章槽快照"

    # 构造方 2：caliper._chunk_payloads 校准分片带槽快照
    from godot_qa_toolkit.mutation.caliper_parallel import _chunk_payloads
    payloads = _chunk_payloads(
        path="x.gd", project_root=str(tmp_path), slices=[[1], [2]],
        baseline={}, budget=10, timeout_s=60, tests_glob=None,
        binary_kind=None, timeout_factor=2.0, total_sites=2,
        identity=None, worker_channel=None, select_mode="lines",
        selection_meta={}, break_on_baseline_failure=False,
        baseline_break_trigger="red", kill_bail=None, run_id="r",
        hang_run_id="h", n_retry=2, changed_events=None)
    assert payloads, "夹具必须产出至少一个校准分片"
    assert all(p["godot_bin"] == str(elf) for p in payloads), \
        "caliper 构造方必须给每个分片盖章槽快照"

    # spawn 工作进程：同款装载逻辑（use_godot_bin）解析到指定二进制
    ctx = multiprocessing.get_context("spawn")
    with ProcessPoolExecutor(max_workers=1, mp_context=ctx) as pool:
        seen = pool.submit(_spawn_worker_load, dict(payloads[0])).result()
        blank = pool.submit(
            _spawn_worker_load, {"retry_ids": [1]}).result()
    godot_bin_slot.reset_godot_bin()
    assert seen["slot"] == str(elf)
    assert seen["resolved"] == str(elf)
    # 不带 godot_bin 键的 payload 装载后槽为空（漏盖即不可解析）
    assert blank["slot"] is None


def test_toolchain_face_interleaved_bin_changes_hash(tmp_path):
    """SEE-1836-s3 §SPEC-010：同进程交错用不同 --godot-bin 调用时，工具链
    面缓存键随会话槽取值切换——两次键不同，第二次不得复用第一次的缓存
    （cli.main 文档串「交错调用各自行为与在新进程里一致」的契约钉）。"""
    from godot_qa_toolkit import toolchain_face as tf
    from godot_qa_toolkit.gutexec import godot_bin_slot

    proj = tmp_path / "proj"
    proj.mkdir(parents=True)
    from tests.unit.attribution_fixtures import install_recipe
    from tests.unit.gherkin_fixtures import ensure_addon_metadata
    install_recipe(proj)
    ensure_addon_metadata(proj)
    (proj / "tests" / "unit").mkdir(parents=True, exist_ok=True)
    (proj / "tests" / "unit" / "test_a.gd").write_text(
        "extends GutTest\n", encoding="utf-8")
    (proj / "prod.gd").write_text("extends Node\n", encoding="utf-8")
    # 可运行的包装二进制：build_recipe 需真实拉起引擎取 --version。
    # 底层二进制走单源解析回退（conftest 下是 stub 快车道，本机有真
    # godot 时是真引擎）——包装层自行伪造 --version 输出制造两个不同
    # 工具链面，与底层是什么引擎无关。
    from godot_qa_toolkit.gutexec.engine import resolved_godot_path
    godot_bin_slot.reset_godot_bin()
    real = resolved_godot_path()
    assert real, "无可用 godot 二进制（env/PATH 均缺）"
    bin_a = tmp_path / "godot_a"
    bin_a.write_text(f"""#!/bin/sh
if [ "$1" = "--version" ]; then echo "4.6.2-stable.official.wrap_a"; exit 0; fi
exec {real} "$@"
""")
    bin_a.chmod(0o755)
    bin_b = tmp_path / "godot_b"
    bin_b.write_text(f"""#!/bin/sh
if [ "$1" = "--version" ]; then echo "4.6.2-stable.official.wrap_b"; exit 0; fi
exec {real} "$@"
""")
    bin_b.chmod(0o755)

    godot_bin_slot.set_godot_bin(str(bin_a))
    h1 = tf.current_report_recipe_hash(str(proj))
    godot_bin_slot.set_godot_bin(str(bin_b))
    h2 = tf.current_report_recipe_hash(str(proj))
    godot_bin_slot.reset_godot_bin()
    assert h1 is not None and h2 is not None
    # 两个包装二进制各自 --version 输出不同（wrap_a / wrap_b）→ 工具链
    # 版本字典不同 → 工具链面哈希必须不同（交错调用不复用旧键）。
    assert h1 != h2, "换 bin 指向必须换工具链面哈希（交错调用不复用）"
