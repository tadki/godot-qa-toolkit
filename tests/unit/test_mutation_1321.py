"""SEE-1321 SPEC-003~009：内存注入 / XDG 隔离 / baseline 复用 / 契约兼容单测。"""

from godot_qa_toolkit.gutexec import paths  # noqa: F401 — SEE-1831② 补丁目标随迁（E4a 可见）
from godot_qa_toolkit.measurement import arms_exec  # noqa: F401 — SEE-1831② 补丁目标随迁（E4a 可见）
from godot_qa_toolkit.measurement import arms_gate  # noqa: F401 — SEE-1831② 补丁目标随迁（E4a 可见）
from godot_qa_toolkit.mutation import runner_plan  # noqa: F401 — SEE-1831② 补丁目标随迁（E4a 可见）
from godot_qa_toolkit.mutation import runner_batch  # noqa: F401 — SEE-1831② 补丁目标随迁（E4a 可见）


import sys
from pathlib import Path

import pytest


from godot_qa_toolkit.mutation import executor
from godot_qa_toolkit.mutation.runner import run_mutation
import godot_qa_toolkit.mutation.runner as runner_mod
import godot_qa_toolkit.gutexec.cold as _gqt_cold
from tests.support.gut_leg_fake import wrap_gut_fake as _wrap_gut_fake

GD_TARGET = "func add(a, b):\n\treturn a + b\n"


def _write_project(tmp_path, files=("calc.gd",)):
    proj = tmp_path / "proj"
    (proj / "addons" / "gut").mkdir(parents=True)
    (proj / "addons" / "gut" / "gut_cmdln.gd").write_text("# stub")
    tests = proj / "tests" / "unit" / "save"
    tests.mkdir(parents=True)
    (tests / "test_save.gd").write_text('preload("res://calc.gd")\n')
    paths = []
    for name in files:
        p = proj / name
        p.write_text(GD_TARGET)
        paths.append(str(p))
    return str(proj), paths


@pytest.fixture()
def fake_gut(monkeypatch):
    """默认 baseline 通过、每 mutant 通过；记录每轮进程窗口的活跃 env。"""
    state = {"calls": [], "globs": []}

    def fake_run(root, timeout_s=60, tests_glob=None):
        state["calls"].append(runner_mod._ACTIVE_ENV)
        state["globs"].append(tests_glob)
        return (0, "pass")

    monkeypatch.setattr(_gqt_cold, "run_once", _wrap_gut_fake(fake_run))
    return state


class TestSpec006XdgIsolation:
    def test_xdg_env_injected_per_process(self, tmp_path, monkeypatch, fake_gut):
        """SPEC-006：每个 Godot 子进程注入 per-process XDG_DATA_HOME。"""
        proj, files = _write_project(tmp_path)
        import godot_qa_toolkit.gutexec.engine as inject_mod
        # 本测试中断言 WSL 侧绝对路径；win64 转换在真机 subprocess 层生效
        monkeypatch.setattr(paths, "_win_path", lambda p: p)
        run_mutation(files[0], proj, budget=2)
        envs = [c for c in fake_gut["calls"] if c]
        assert envs, "mutant loop must populate _ACTIVE_ENV"
        xdg_values = {e["XDG_DATA_HOME"] for e in envs if "XDG_DATA_HOME" in e}
        assert xdg_values, "XDG_DATA_HOME must be present in child env"
        for v in xdg_values:
            assert Path(v).is_absolute()

    def test_xdg_inject_failure_is_named_error(self, tmp_path, monkeypatch,
                                               fake_gut):
        """SEE-1674 §SPEC-019：user 目录创建失败 → 具名失败中止，不再打
        告警后回退共享 user://（旧 SPEC-006 回退契约废除）。注入打在真
        mkdtemp 调用点（gqt-user- 前缀）——证明产品代码真 fail-loud。

        顺序独立（§SPEC-009）：不假设进程级 `_TEMP_FILES` 登记表为空
        （别的用例可能留有条目）——改为断言本次运行「净增条目为零」且
        「本次注册过的 cfg 已摘除登记、已从磁盘删除」。
        """
        proj, files = _write_project(tmp_path)
        import godot_qa_toolkit.gutexec.engine as inject_mod
        from godot_qa_toolkit.mutation import runhelp as runhelp_mod
        real_mkdtemp = inject_mod.tempfile.mkdtemp

        def boom(prefix=None, *a, **k):
            if prefix == "gqt-user-":
                raise OSError("simulated: no space left on device")
            return real_mkdtemp(prefix, *a, **k)

        monkeypatch.setattr(inject_mod.tempfile, "mkdtemp", boom)
        # cfg 注册点侦点（runhelp._sm_inject 经 runhelp 命名空间调
        # register_temp）：证明注册确实发生，随后被显式摘除。
        registered: list[str] = []
        real_register = runhelp_mod.register_temp

        def spy_register(path):
            registered.append(str(path))
            real_register(path)

        monkeypatch.setattr(runhelp_mod, "register_temp", spy_register)
        before = set(inject_mod._TEMP_FILES)
        result = run_mutation(files[0], proj, budget=2)
        after = set(inject_mod._TEMP_FILES)
        assert result["ok"] is False
        assert result["summary"]["run_error"] is True
        assert "isolation" in result["summary"]["error"]
        # 失败之后零（非隔离）引擎拉起：baseline 在首个 mkdtemp 之前（1 次），
        # mutant 腿引擎拉起 = 0。
        assert len(fake_gut["calls"]) == 1, "mutant 腿引擎拉起必须为 0"
        # 具名失败不得留 cfg 临时文件：注册发生 + 登记摘除 + 磁盘删除
        # （显式清理，不依赖 atexit 兜底），且本次运行对登记表净增为零。
        assert registered, "cfg 临时文件必须经过注册（注册点在场）"
        assert all(Path(p).name.startswith(".gqt_beacon_cfg_")
                   for p in registered)
        assert after == before, "失败路径不得在登记表留下净增条目"
        assert all(p not in after for p in registered), \
            "具名失败必须显式摘除 cfg 登记"
        assert all(not Path(p).exists() for p in registered), \
            "具名失败必须已删除 cfg 临时文件"

    @pytest.mark.parametrize("kind", ["linux", "win64"])
    def test_xdg_inject_failure_no_bare_env_both_branches(
            self, tmp_path, monkeypatch, fake_gut, kind):
        """§SPEC-019：linux 与 win64 两个 env 分支都不产出缺 XDG_DATA_HOME
        的子进程 env——具名失败先于 env 装配发生。"""
        proj, files = _write_project(tmp_path)
        import godot_qa_toolkit.gutexec.engine as inject_mod
        real_mkdtemp = inject_mod.tempfile.mkdtemp

        def boom(prefix=None, *a, **k):
            if prefix == "gqt-user-":
                raise OSError("simulated: read-only filesystem")
            return real_mkdtemp(prefix, *a, **k)

        monkeypatch.setattr(inject_mod.tempfile, "mkdtemp", boom)
        monkeypatch.setattr(inject_mod, "_BINARY_KIND_CACHE", kind)
        result = run_mutation(files[0], proj, budget=2)
        assert result["ok"] is False
        assert result["summary"]["run_error"] is True
        # 已发生的引擎拉起（baseline）无一携带 mutant env——失败路径根本
        # 走不到 env 装配，两个分支同样具名中止。
        assert len(fake_gut["calls"]) == 1
        assert fake_gut["calls"][0] is None

    def test_mutant_loop_passes_host_script(self, tmp_path, monkeypatch):
        proj, files = _write_project(tmp_path)
        scripts = []
        orig = runner_mod._run_gut_on_project

        def fake(root, timeout_s=60, tests_glob=None):
            scripts.append(runner_mod._ACTIVE_SCRIPT)
            return (0, "pass")

        monkeypatch.setattr(_gqt_cold, "run_once", _wrap_gut_fake(fake))
        run_mutation(files[0], proj, budget=2)
        # beacon 宿主脚本按 PID 隔离命名（.gqt_beacon_host_<pid>.gd，
        # SEE-1550 磁盘影子注入宿主）
        assert any(".gqt_beacon_host_" in s and s.endswith(".gd")
                   for s in scripts)

    def test_no_env_leakage_after_loop(self, tmp_path, monkeypatch):
        proj, files = _write_project(tmp_path)
        # CI 密闭：无 godot——patch GUT 调用 seam，行为断言只看模块态复位
        monkeypatch.setattr(
            _gqt_cold, "run_once",
            _wrap_gut_fake(lambda root, timeout_s=60, tests_glob=None: (0, "pass")))
        executor.run_mutation_files([files[0]], proj, budget=1,
                                        select_mode="full")
        assert runner_mod._ACTIVE_ENV is None
        assert runner_mod._ACTIVE_SCRIPT == runner_mod.GUT_SCRIPT_RES_PATH


class TestSpec007MemoryInjection:
    def test_target_disk_never_mutated_during_loops(self, tmp_path, monkeypatch):
        """SPEC-007/SEE-1550：真实仓目标文件全程保持原始内容（mutant 只写
        影子槽——fake 收到的 root 即影子根，真实仓路径是 files[0]）。"""
        proj, files = _write_project(tmp_path)
        target = Path(files[0])
        original = target.read_text()
        snapshot = {}

        def disk_guard(root, timeout_s=60, tests_glob=None):
            snapshot["at_run"] = target.read_text()
            if "first" not in snapshot:
                snapshot["first"] = True
                return (0, "pass [passed]")
            return (1, "* test_kill_x\n    [Failed]: caught\n")

        monkeypatch.setattr(_gqt_cold, "run_once", _wrap_gut_fake(disk_guard))
        result = run_mutation(files[0], proj, budget=2)
        assert snapshot["at_run"] == original, "disk must stay original"
        assert result["summary"]["killed"] == result["summary"]["mutants"]

    def test_mutated_source_lands_in_shadow_target(self, tmp_path, monkeypatch):
        """SEE-1550：mutant 在引擎启动前落影子内目标 .gd，cfg 携带其 sha256
        ——磁盘内容 == cfg 哈希 == _apply_mutation 产物（beacon L1 契约）。"""
        import hashlib
        import json
        proj, files = _write_project(tmp_path)
        original = Path(files[0]).read_text()
        seen = []
        import godot_qa_toolkit.gutexec.engine as inject_mod
        # cfg 路径关掉 wslpath 转换（真机才需要 win64 形式，本测试用 Linux 侧读回）
        monkeypatch.setattr(paths, "_win_path", lambda p: p)

        def capture(root, timeout_s=60, tests_glob=None):
            if runner_mod._ACTIVE_ENV:
                cfg = json.loads(
                    Path(runner_mod._ACTIVE_ENV["GQT_MUTATION_CFG"]).read_text())
                disk = (Path(root) / "calc.gd").read_text()
                seen.append((cfg, disk))
            return (0, "pass [passed]")

        monkeypatch.setattr(_gqt_cold, "run_once", _wrap_gut_fake(capture))
        run_mutation(files[0], proj, budget=2)
        assert seen, "mutant beacon cfg must be handed over"
        for cfg, disk in seen:
            assert cfg["target_res"].endswith("/calc.gd")
            assert cfg["mutant_sha256"] == hashlib.sha256(
                disk.encode("utf-8")).hexdigest()
        assert seen[0][1] != original, "shadow target must hold the mutant at run time"


class TestSpec005AdaptiveTimeoutAnchor:
    def test_precomputed_baseline_anchors_timeout(self, tmp_path, monkeypatch):
        proj, files = _write_project(tmp_path)
        monkeypatch.setattr(
            _gqt_cold, "run_once",
            _wrap_gut_fake(lambda root, timeout_s=60, tests_glob=None: (0, "pass")))
        pre = {"rc": 0, "tail": "", "elapsed": 10.0}
        result = run_mutation(files[0], proj, budget=1, timeout_s=20,
                              precomputed_baseline=pre)
        # 10*2+1：锚 = 非并发单进程 baseline 耗时 × k
        assert result["summary"]["adaptive_timeout_s"] == 21
        assert result["summary"]["baseline_reused"] is True


class TestSpec003Jobs:
    def test_jobs_default_clamp(self, monkeypatch):
        monkeypatch.setattr(executor.os, "cpu_count", lambda: 16)
        # §SPEC-018：16 核 12 权重 → 6 包（§8.3 表「D=J_static」前提作废）
        assert executor.default_jobs(None) == 6

    def test_jobs_oversize_clamped(self):
        assert executor.default_jobs(999) == executor.default_jobs(None)

    def test_jobs_zero_positive_floor(self):
        assert executor.default_jobs(0) == 1  # §8.3 表：非 CLI 直调下限 1

    def test_prewarm_called_for_concurrent(self, tmp_path, monkeypatch):
        proj, files = _write_project(tmp_path, files=("calc.gd", "other.gd"))
        calls = {"n": 0}
        monkeypatch.setattr(
            executor, "prewarm_import", lambda root: calls.__setitem__("n", calls["n"] + 1))
        monkeypatch.setattr(
            executor, "_run_baseline_snapshot", lambda root, g, t: None)
        # 串行假 executor（避免真进程池跑真 godot）；worker 路由回本进程的
        # mock seam（真 worker 是独立进程、丢失 monkeypatch）
        with monkeypatch.context() as mp:
            mp.setattr(executor, "_worker_pool", _SerialPool)
            mp.setattr(_gqt_cold, "run_once",
                       _wrap_gut_fake(lambda root, timeout_s=60, tests_glob=None: (0, "pass")))
            result = executor.run_mutation_files(
                files, proj, budget=2, timeout_s=60, dry_run=False,
                tests_glob="res://tests/unit/save/", jobs=2)
        assert calls["n"] == 1
        assert result["jobs"] == 2

    def test_no_prewarm_for_serial(self, tmp_path, monkeypatch):
        proj, files = _write_project(tmp_path)
        # CI 密闭：串行单文件路径内部 run_mutation 的 GUT 调用同样必须遮蔽
        monkeypatch.setattr(
            _gqt_cold, "run_once",
            _wrap_gut_fake(lambda root, timeout_s=60, tests_glob=None: (0, "pass")))
        calls = {"n": 0}
        monkeypatch.setattr(
            executor, "prewarm_import", lambda root: calls.__setitem__("n", calls["n"] + 1))
        executor.run_mutation_files(files, proj, budget=1, timeout_s=60,
                                    dry_run=False, tests_glob=None, jobs=1)
        assert calls["n"] == 0


class _SerialPool:
    """进程池替身：当前进程顺序执行任务映射。"""

    def __init__(self, max_workers=None):
        pass

    def map(self, fn, iterable):
        return [fn(x) for x in iterable]

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False
    def submit(self, fn, item):
        import concurrent.futures as _cf
        f = _cf.Future()
        f.set_result(fn(item))
        return f


class TestSpec008BaselineReuse:
    def test_baseline_shared_across_files_same_glob(self, tmp_path, monkeypatch):
        proj, files = _write_project(tmp_path, files=("calc.gd", "other.gd"))
        # SPEC-014 密闭化：替换 _worker_pool 避免真实 ProcessPoolExecutor 起
        # 子进程（编排环境无 godot / 启动停滞 → pytest 挂起的第一疑因）
        monkeypatch.setattr(executor, "_worker_pool", _SerialPool)
        monkeypatch.setattr(executor, "prewarm_import", lambda root: None)
        calls = {"baseline": 0}

        def counting_snapshot(root, g, t):
            calls["baseline"] += 1
            return {"rc": 0, "tail": "", "elapsed": 5.0}

        monkeypatch.setattr(
            executor, "_run_baseline_snapshot", counting_snapshot)
        monkeypatch.setattr(
            _gqt_cold, "run_once",
            _wrap_gut_fake(lambda root, timeout_s=60, tests_glob=None: (0, "pass")))
        result = executor.run_mutation_files(
            files, proj, budget=1, timeout_s=60, dry_run=False,
            tests_glob="res://tests/unit/save/", jobs=1)
        assert calls["baseline"] == 1, "same-glob baseline runs once"


class TestSpec009ContractCompat:
    def test_single_file_shape_unchanged(self, tmp_path, monkeypatch):
        proj, files = _write_project(tmp_path)
        monkeypatch.setattr(
            _gqt_cold, "run_once",
            _wrap_gut_fake(lambda root, timeout_s=60, tests_glob=None: (0, "pass")))
        result = run_mutation(files[0], proj, budget=1)
        assert set(result) == {"tool", "ok", "summary", "failures"}
        assert result["summary"]["file"].endswith("calc.gd")

    def test_new_fields_only_added(self, tmp_path, monkeypatch):
        proj, files = _write_project(tmp_path)
        monkeypatch.setattr(
            _gqt_cold, "run_once",
            _wrap_gut_fake(lambda root, timeout_s=60, tests_glob=None: (0, "pass")))
        s = run_mutation(files[0], proj, budget=1)["summary"]
        assert "scoped" in s and "baseline_reused" in s


class TestSpec001AutoScan:
    def test_auto_scan_scopes_when_refs_found(self, tmp_path, monkeypatch, fake_gut):
        """SEE-1581：新鲜运行时映射 → 精确测试脚本集（选择目录包装）。"""
        proj, files = _write_project(tmp_path)
        from pathlib import Path as _P
        from tests.unit.attribution_fixtures import write_map
        rel = _P(files[0]).resolve().relative_to(_P(proj).resolve()).as_posix()
        write_map(_P(proj), {rel: ["test_save.gd::test_ok"]})
        executor.run_mutation_files([files[0]], proj, budget=1,
                                    select_mode="file")
        assert fake_gut["globs"][0].startswith(
            "res://.gqt-attr-select/")


class TestSpec013DefensiveSameFile:
    def test_repeated_file_raises(self):
        with pytest.raises(ValueError):
            executor._group_by_file(["a.gd", "a.gd"])
