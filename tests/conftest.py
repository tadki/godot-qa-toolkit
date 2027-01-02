"""Shared pytest fixtures and the BDD migration hooks."""


from __future__ import annotations

import sys
from pathlib import Path

import os

import pytest

# 测试辅助模块（attribution_fixtures 等）与被测用例同目录

_REPO_ROOT = Path(__file__).parent.parent

# SEE-1821 CF1：与 godot_qa_toolkit.attrmap.map_source.ENV_MODE 同值（等价性
# 见交付说明的探针证据）；账本复位仅在 map_source 已被导入时动态调用，避免根
# conftest 静态依赖 attrmap 包级闭包。BDD 钩子已下沉到 tests/bdd/conftest.py。
_ATTRMAP_ENV_MODE = "GQT_ATTRIBUTION_MAP_MODE"


def _reset_attribution_map_ledger() -> None:
    mod = sys.modules.get("godot_qa_toolkit.attrmap.map_source")
    if mod is None:
        return
    reset = getattr(mod, "reset_ledger", None)
    if callable(reset):
        reset()


def _reset_godot_bin_slot() -> None:
    """SEE-1836-s3 §SPEC-010：godot_bin 会话槽动态复位（仅在槽模块已被
    加载时触达，避免根 conftest 静态依赖 gutexec.godot_bin_slot——B lint
    白名单不新增元素）。"""
    mod = sys.modules.get("godot_qa_toolkit.gutexec.godot_bin_slot")
    if mod is None:
        return
    reset = getattr(mod, "reset_godot_bin", None)
    if callable(reset):
        reset()


def pytest_addoption(parser: pytest.Parser) -> None:
    """BDD 插件选项：仅根 conftest/初始插件可注册 addoption。"""
    parser.addoption(
        "--bdd-step-report",
        action="store",
        default=None,
        help="write collection-time pytest-bdd step-resolution JSON",
    )

# SEE-1819：Bazel 车道 runfiles 的 tests/<pkg>/ 下会有 rules_python pytest_test
# 生成的入口脚本 <name>_boot.py（顶层无守卫直接 pytest_bazel.main(args)）——
# 它不是测试模块，收集时必须排除（原生车道无此文件，零影响）。
collect_ignore_glob = ["*_boot.py"]


def _load_cap_rule():
    """tools/lint/see1819_cap_rule.py（单一规则源；依赖方向 tests → tools）。"""
    import importlib.util
    rule_path = _REPO_ROOT / "tools" / "lint" / "see1819_cap_rule.py"
    spec = importlib.util.spec_from_file_location("see1819_cap_rule", rule_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _see1819_propagate_bazel_syspath_to_subprocesses() -> None:
    """SEE-1819：Bazel 沙箱下测试子进程（sys.executable -m …）的
    PYTHONPATH 继承：hub 第三方包与 src 都在 runfiles 树里，原生 runner
    不经 sys.path 之外的环境导出。pytest_configure 阶段把 runfiles 内
    全部 site-packages 与 _main/src 追加进 os.environ["PYTHONPATH"]，
    子进程继承。原生环境（无 runfiles）零变化。"""
    sd = os.environ.get("TEST_SRCDIR") or ""
    runfiles = os.environ.get("RUNFILES_DIR") or (sd if sd else "")
    if not runfiles:
        return
    parts: "list[str]" = []
    main_src = Path(runfiles) / "_main" / "src"
    if main_src.is_dir():
        parts.append(str(main_src))
    for sp in sorted(Path(runfiles).glob("*/site-packages")):
        parts.append(str(sp))
    if not parts:
        return
    existing = os.environ.get("PYTHONPATH", "")
    merged = os.pathsep.join(parts + ([existing] if existing else []))
    os.environ["PYTHONPATH"] = merged


def _see1819_bazel_lane_defaults() -> None:
    """SEE-1819 Bazel 车道两处环境适配（原生零变化）：

    1. `GQT_PERF_BUDGET_DIR`：预算账本默认 `/var/tmp/gqt-perf-<uid>`，沙箱下
       只读 → 指到可写的 TEST_TMPDIR 子目录（env 覆盖开关是产品既有契约）。
    2. `__main__.__spec__`：rules_python 的 pytest_test 启动模板无
       `if __name__ == "__main__"` 守卫，multiprocessing spawn/forkserver
       子进程按 `__file__` 重跑 `__main__` 会二次进 pytest；原生
       `python -m pytest` 的 `__main__.__spec__`（pytest.__main__）非空、
       spawn 的 `_fixup_main_from_name` 直接返回。Bazel 车道补同名 spec
       等价对齐（不改测试语义）。
    """
    sd = os.environ.get("TEST_SRCDIR") or ""
    runfiles = os.environ.get("RUNFILES_DIR") or sd
    if not runfiles:
        return
    import tempfile
    tmp = os.environ.get("TEST_TMPDIR") or tempfile.gettempdir()
    os.environ.setdefault("GQT_PERF_BUDGET_DIR", str(Path(tmp) / "gqt-perf"))
    import sys
    main_mod = sys.modules.get("__main__")
    if main_mod is not None and getattr(main_mod, "__spec__", None) is None:
        import importlib.machinery
        main_mod.__spec__ = importlib.machinery.ModuleSpec("__main__", None)


def _see1820_resolve_real_input_paths() -> None:
    """SEE-1820：Bazel 车道把真机输入的 rootpath（相对 runfiles 工作区）
    解析为绝对路径。Env 里传 `$(rootpath ...)` 是官方支持的 Make 变量
    形态，但展开值是相对 runfiles 工作区根的相对路径——测试把
    cwd 指到项目/槽位目录后再拉起引擎就会解析不到。原生车道不设这两个
    变量、行为零变化。"""
    runfiles = os.environ.get("RUNFILES_DIR") or os.environ.get("TEST_SRCDIR") or ""
    if not runfiles:
        return
    base = Path(runfiles)
    for key in ("GQT_GODOT_BIN", "GQT_FORMS_GUT_CMDLN"):
        val = os.environ.get(key, "")
        if not val or os.path.isabs(val):
            continue
        for cand in (base / "_main" / val, base / val):
            try:
                resolved = cand.resolve()
            except OSError:
                continue
            if resolved.is_file():
                os.environ[key] = str(resolved)
                break


_see1819_propagate_bazel_syspath_to_subprocesses()
_see1819_bazel_lane_defaults()
_see1820_resolve_real_input_paths()


def _clear_lru_on_module(mod) -> None:
    """对单个模块内所有带 cache_clear 的对象逐个容错清缓存。"""
    for obj in list(vars(mod).values()):
        clear = getattr(obj, "cache_clear", None)
        if callable(clear):
            try:
                clear()
            except Exception:
                pass


def _see1819_clear_lru_caches() -> None:
    """SEE-1819：Bazel 车道下 pytest-bazel 以 `tmp_path_retention_policy=failed`
    在用例通过后即刻删除其 tmp 目录，名称截断到 30 字符同名前缀的两个用例
    会拿到同一个 tmp_path；src 里按路径字符串 lru_cache 的函数因此会返回
    上一个用例的旧值（原生 tmp 目录逐个编号不复用，无此现象）。用例间清
    这些缓存，恢复原生等价语义。模块名逐字写字面量（SEE-1821 CF1 防回归 lint
    只接受字面量动态导入），4 块各自 try/except 与原循环 continue 等价。"""
    import importlib
    try:
        _clear_lru_on_module(importlib.import_module("godot_qa_toolkit.attrmap.map_source"))
    except Exception:
        pass
    try:
        _clear_lru_on_module(importlib.import_module("godot_qa_toolkit.mutation.sitefold"))
    except Exception:
        pass
    try:
        _clear_lru_on_module(importlib.import_module("godot_qa_toolkit.mutation.channel_router"))
    except Exception:
        pass
    try:
        _clear_lru_on_module(importlib.import_module("godot_qa_toolkit.mutation.truth_select"))
    except Exception:
        pass


@pytest.fixture(autouse=True)
def _see1819_bazel_tmp_path_cache_reset():
    """Bazel 车道：每用例后清进程级 lru_cache（见上游注释）。"""
    yield
    if os.environ.get("TEST_SRCDIR"):
        _see1819_clear_lru_caches()


def pytest_collection_modifyitems(session, config: pytest.Config, items) -> None:
    """SEE-1819 §SPEC-A15：收集完成后按文件计「默认 not real_godot 口径」的
    收集条数，违规即 `pytest.UsageError` 使本 pytest 进程以非零码退出（A9
    的单目标负控因此变红并点名当前条数与上限 18）。计数与核对规则见
    tools/lint/see1819_cap_rule.py（与 tools/lint/see1819_cap.py 同源）。
    环境变量 SEE1819_CAP_REPORT_ONLY=1 时只跳过本钩子（tools/lint/
    see1819_cap.py 统一评估并打印）。BDD 收集钩子已移至 tests/bdd/conftest.py
    （SEE-1821 CF1），本钩子不再拉入 BDD 插件链。"""
    if os.environ.get("SEE1819_CAP_REPORT_ONLY") == "1":
        return
    rule = _load_cap_rule()

    counts: "dict[str, int]" = {}
    for item in items:
        if item.get_closest_marker("real_godot"):
            continue
        rel = item.nodeid.split("::", 1)[0]
        if rel.startswith("tests/") and rel.endswith(".py"):
            counts[rel] = counts.get(rel, 0) + 1
    try:
        caps = rule.load_baseline(_REPO_ROOT / rule.BASELINE_RELPATH)
    except (OSError, ValueError) as exc:
        raise pytest.UsageError(f"SEE-1819 基线条目错误: {exc}")
    errors = rule.check_counts(counts, caps, check_stale=False)
    if errors:
        raise pytest.UsageError("SEE-1819 条数上限/基线违规:\n" + "\n".join(errors))


@pytest.fixture(autouse=True)
def _see1819_home_isolated(tmp_path_factory, monkeypatch):
    """SEE-1819：Bazel 车道内测试 HOME 指向各测试独立临时目录。

    M-3：只在 Bazel 环境生效（TEST_SRCDIR 在位）；原生 pytest 行为不变
    （测试写 ~/.cache 等属于既定历史形态）。Bazel 8.x 沙箱 HOME 为空会
    解析到只读挂载点 → 在此隔离到 tmp。"""
    if not os.environ.get("TEST_SRCDIR"):
        return
    monkeypatch.setenv("HOME", str(tmp_path_factory.mktemp("home")))


def pytest_configure(config: pytest.Config) -> None:
    """SEE-1658 §SPEC-004：注册 real_godot marker；默认只跑快车道
    （用户显式传 -m 时尊重用户选择）。--strict-markers 已在
    pyproject addopts 开启（F2）：未注册 marker 收集期直接报错，
    行为由 lint S1b 探针真实覆盖。BDD 报告面 initialize 由
    tests/bdd/conftest.py 的 pytest_configure 承担（SEE-1821 CF1）。"""
    config.addinivalue_line(
        "markers",
        "real_godot: 用例拉起真实 Godot 引擎（真机组；默认快车道自动"
        "反选，未标记用例强制走 stub）")
    config.addinivalue_line(
        "markers",
        "eta_diagnostic: 旧静态 ETA hold-out 判据的诊断面（SEE-1754 "
        "§SPEC-021 起硬门由在线动态 §SPEC-021 承接；诊断可复现、随套件"
        "执行并出报告，不作为通过门）")
    if not config.option.markexpr:
        config.option.markexpr = "not real_godot"


@pytest.fixture(autouse=True)
def _stub_godot_binary_for_unmarked(request, monkeypatch, tmp_path_factory):
    """SEE-1658 §SPEC-004：未标记 real_godot 的用例一律钉 stub——
    机器上有没有真 Godot，快车道结果都相同（旧「真空才注入」的
    嗅探语义退役；真机组用例带 marker，不受本 fixture 影响）。
    机器无关性判据：快车道进程账中非 stub 引擎拉起 = 0。"""
    if request.node.get_closest_marker("real_godot"):
        return
    stub = tmp_path_factory.mktemp("stub-bin") / "godot"
    # --version 输出合法版本串：identity 解析成功，避免 planner/executor
    # disclosure parity 在 stub 下不对称
    stub.write_text('#!/bin/sh\nif [ "$1" = "--version" ]; then '
                    'echo "4.6.2-stable.official.stub"; exit 0; fi\n'
                    'exit 0\n', encoding="utf-8")
    stub.chmod(0o755)
    monkeypatch.setenv("GQT_GODOT_BIN", str(stub))


@pytest.fixture
def bdd_state() -> dict:
    """Fresh mutable scenario context, discarded after each scenario."""

    return {}


@pytest.fixture(autouse=True)
def _attribution_map_default_off(monkeypatch):
    """SEE-1581：测试面默认关闭归属映射的自动生成/刷新（映射不可用即 fail-loud）。

    需要映射语义的用例显式写映射（attribution_fixtures.write_map），新鲜
    映射仍会被正常消费；auto 生成属于 CLI 生产默认，不在单元测试触发。
    """
    monkeypatch.setenv(_ATTRMAP_ENV_MODE, "off")
    monkeypatch.delenv("GQT_ATTRIBUTION_MAP", raising=False)
    # SEE-1594 §SPEC-019：单元测试不得触发真实 `godot --import`（假
    # project.godot fixture 会让自动导入外呼真实引擎）；零配置自动导入只
    # 在真实 KOL 矩阵/生产路径生效。
    monkeypatch.setenv("GQT_AUTO_IMPORT", "0")
    _reset_attribution_map_ledger()
    yield
    _reset_attribution_map_ledger()


@pytest.fixture(autouse=True)
def _mutation_baseline_default_cold(monkeypatch):
    """SEE-1631 §SPEC-020：单元测试面默认 legacy 冷启动判定基线。

    生产默认（map 源）由 CLI 消费方生效；单元套件的大量 mutation 机制
    反例（并行分片/预算重试/prefilter 复用/进度面等）以冷启动为既定主体
    ——统一在此回退 cold，map 源行为由 test_c2_verdict_source_see1631.py
    专属覆盖（该文件显式改写本默认）。"""
    monkeypatch.setenv("GQT_MUTATION_BASELINE_SOURCE", "cold")
    yield


# SEE-1756 R2-L17：仓库根 .qa-cache 防线——任何用例把 hang-registry /
# host-wait 样本写进真仓库根时，用例结束即清场（产物属于临时根）。
import os as _os


@pytest.fixture(autouse=True)
def _guard_repo_root_qa_cache():
    yield
    try:
        root = _os.getcwd()
    except OSError:
        return  # SEE-1819：用例把 cwd 删了（teardown 期 getcwd 失败）——无 .qa-cache 可清
    cache = _os.path.join(root, ".qa-cache")
    if not _os.path.isdir(cache):
        return
    import shutil as _shutil
    for name in ("hang-registry.lock", "host-wait-samples.json",
                 "host-wait-samples.json.lock", "hang-registry.json"):
        _p = _os.path.join(cache, name)
        try:
            _os.unlink(_p)
        except OSError:
            pass
    _sub = _os.path.join(cache, "see1726")
    if _os.path.isdir(_sub) and not any(_os.scandir(_sub)):
        try:
            _shutil.rmtree(_sub)
        except OSError:
            pass


@pytest.fixture(name="pin_perf_cores")
def _pin_perf_cores_fixture(monkeypatch):
    """§SPEC-024 测试钉核缝：`_perf_budget_isolated` 的快照核数钉 16
    （宿主无关）后，需要验证其他核数口径的用例经此显式钉快照——钉法
    换缝、验证语义不变。"""
    from godot_qa_toolkit.gutexec import perf

    def _pin(cores: int) -> None:
        def _snapshot():
            import time as _time
            return {"sampled_at": _time.time(),
                    "mem_total_mib": 262144, "mem_available_mib": 240000,
                    "mem_available_source": "memavailable",
                    "cgroup_mem_max_mib": None, "cgroup_headroom_mib": None,
                    "load1": 0.0, "load5": 0.0, "cores": int(cores)}

        monkeypatch.setattr(perf, "sample_snapshot", _snapshot)
        perf.reset_snapshot_cache()

    return _pin


@pytest.fixture(autouse=True)
def _perf_budget_isolated(request, monkeypatch, tmp_path_factory):
    """SEE-1796 Code 2A（设计 §8.3 基线注入，现行命名）：每个测试把
    `GQT_PERF_BUDGET_DIR` 隔离到临时目录（子进程继承），并把公开
    `perf.sample_snapshot` patch 成充足内存快照。§SPEC-024（终批后 CI
    回归窄修）：快照核数**钉常量 16**，不随宿主核数变化——动态上限
    （25% CPU 余量口径：16 核 → D=6；`slot_capacity` 缺省 8）在
    小规格宿主与本机一致，快车道并行期望不随 runner 缩水。需要验证
    小上限/低核公式的用例改用 `pin_perf_cores` 夹具显式钉核（换缝不
    换语义）。`real_godot` 标记的用例
    保留真快照但仍隔离预算目录。1 秒缓存 `snapshot_cached` 在 patch
    前后清空（公开 `perf.reset_snapshot_cache`），避免读到替换前
    ≤1 秒的旧缓存。"""
    from godot_qa_toolkit.gutexec import perf
    monkeypatch.setenv("GQT_PERF_BUDGET_DIR",
                       str(tmp_path_factory.mktemp("gqt-budget") / "root"))
    perf.reset_snapshot_cache()
    # SEE-1811 §SPEC-023 R2（M2 测试隔离）：命令级披露登记与命令作用域
    # 每用例复位——登记/投影断言不依赖用例执行顺序。
    perf.clear_command_perf_block()
    perf.close_command_scope()
    if request.node.get_closest_marker("real_godot"):
        yield
        perf.reset_snapshot_cache()
        perf.clear_command_perf_block()
        perf.close_command_scope()
        return

    def _abundant_snapshot():
        import time as _time
        return {"sampled_at": _time.time(),
                "mem_total_mib": 262144, "mem_available_mib": 240000,
                "mem_available_source": "memavailable",
                "cgroup_mem_max_mib": None, "cgroup_headroom_mib": None,
                "load1": 0.0, "load5": 0.0,
                "cores": 16}

    monkeypatch.setattr(perf, "sample_snapshot", _abundant_snapshot)
    yield
    perf.reset_snapshot_cache()
    perf.clear_command_perf_block()
    perf.close_command_scope()


@pytest.fixture(autouse=True)
def _godot_bin_slot_isolated():
    """SEE-1836-s3 §SPEC-010：godot_bin 会话槽每用例隔离复位——入口解析
    门注入的覆盖值不得跨用例泄漏（镜像 run_switches 的测试隔离口径）；
    用例内经 set_godot_bin 注入的值在用例结束自动清除。"""
    _reset_godot_bin_slot()
    yield
    _reset_godot_bin_slot()


# 同型泄漏守卫（§SPEC-016 C）：在 setup 阶段前记原值、teardown 阶段全部夹具
# 与 monkeypatch 收尾后按对象身份比对，只抓「本用例内替换后未还原」的改动。
# 合规的模块级一次性替身原值即替身自身，前后身份一致不误伤；发现替换先还原
# 保护后续用例，再把泄漏报告判到泄漏用例自身为 failed（原生与 Bazel 通用）。
@pytest.hookimpl(wrapper=True)
def pytest_runtest_setup(item):
    import subprocess as _sp

    item._subprocess_guard_orig = (_sp.run, _sp.Popen)
    res = yield
    return res


@pytest.hookimpl(wrapper=True)
def pytest_runtest_teardown(item, nextitem):
    res = yield
    import subprocess as _sp

    orig = getattr(item, "_subprocess_guard_orig", None)
    if orig is not None:
        orig_run, orig_popen = orig
        leaked = []
        if _sp.run is not orig_run:
            leaked.append("subprocess.run")
        if _sp.Popen is not orig_popen:
            leaked.append("subprocess.Popen")
        if leaked:
            _sp.run = orig_run
            _sp.Popen = orig_popen
            item._subprocess_leak_message = (
                f"subprocess 全局属性替换未还原（{', '.join(leaked)}），"
                f"泄漏用例 {item.nodeid}")
    return res


_SUBPROCESS_LEAK_NODEIDS: set[str] = set()


@pytest.hookimpl(tryfirst=True)
def pytest_report_teststatus(report):
    if report.nodeid in _SUBPROCESS_LEAK_NODEIDS and report.when == "teardown":
        return "failed", "F", "FAILED"
    return None


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item, call):
    report = yield
    msg = getattr(item, "_subprocess_leak_message", None)
    if msg and call.when == "teardown":
        report.longrepr = (f"{report.longrepr}\n{msg}"
                           if call.excinfo is not None else msg)
        report.outcome = "failed"
        _SUBPROCESS_LEAK_NODEIDS.add(item.nodeid)
    return report
