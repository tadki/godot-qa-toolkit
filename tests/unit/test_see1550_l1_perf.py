"""§SPEC-009：L1 默认性能层单测。

- win64/DrvFS 持久槽 warm 池（冷首建一次性，每 run git 同步 + 定向重链，
  warm 边际 ≈0）；Linux/ext4 fresh 农场；
- coverage prefilter 自动启用（store fresh ∧ 身份包全匹配，任一漂移禁用并
  披露；uncovered 不进 ok 门禁、不跑 GUT）；
- killed_by 证书精确复用（加新 pin 不失效旧 killed）；
- 单点定向同步通道；`.qa-cache` 磁盘预算/LRU/prune；
- 确定性门：warm 全复用仅一次 baseline、零执行零 baseline。
"""

import sys
from pathlib import Path

import pytest

from godot_qa_toolkit.attrmap import map_source as ams


from godot_qa_toolkit.mutation import shadow, shadowpool
from godot_qa_toolkit.mutation.identity import identity_pack
from godot_qa_toolkit.gutexec.engine import detect_binary_kind
from godot_qa_toolkit.mutation import runner as mrunner
from godot_qa_toolkit.mutation.runner import run_mutation
import godot_qa_toolkit.gutexec.cold as _gqt_cold
from tests.support.gut_leg_fake import wrap_gut_fake as _wrap_gut_fake

SRC = ("func add(a, b):\n"
       "\treturn a + b\n"
       "\n"
       "func sub(a, b):\n"
       "\treturn a - b\n")
KILL_TAIL = "* test_x\n\t\ttest_x [Failed]"




def _materialize_selection(proj, names):
    sel_dir = proj / ".gqt-attr-select" / "testsel"
    sel_dir.mkdir(parents=True, exist_ok=True)
    for n in names:
        (sel_dir / n).write_text(f'extends "res://tests/{n}"\n', encoding="utf-8")
    return "res://.gqt-attr-select/testsel/"

def _pin_cold(monkeypatch):
    from godot_qa_toolkit.mutation.identity import COLD_SCHEME
    from godot_qa_toolkit.mutation import worker_channel as wc
    monkeypatch.setattr(wc, "resolve_exec_scheme",
                        lambda *a, **k: (COLD_SCHEME, None))
    monkeypatch.setattr(mrunner, "resolve_exec_scheme",
                        lambda *a, **k: (COLD_SCHEME, None))


@pytest.fixture(autouse=True)
def _pin_cold_auto(monkeypatch):
    _pin_cold(monkeypatch)

def _write_project(tmp_path):
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "addons" / "gut").mkdir(parents=True)
    (proj / "addons" / "gut" / "gut_cmdln.gd").write_text("# stub")
    tests = proj / "tests"
    tests.mkdir()
    (tests / "test_x.gd").write_text("extends GutTest\n\nfunc test_x():\n\tpass\n")
    target = proj / "calc.gd"
    target.write_text(SRC)
    # SEE-1594 A05：/2 种子绑定当前映射——recipe 必须可构建（防 lru_cache
    # 把 recipe 不可构建期的 None 缓存毒化绑定校验）
    import tests.unit.attribution_fixtures as _fx
    from godot_qa_toolkit.mutation import truth_select as _truth
    _fx.install_recipe(proj)
    ams._fresh_recipe_hash.cache_clear()
    (proj / "addons" / "gut" / "gut.gd").write_text("extends Node\n")
    return proj, target


def _seed(proj, target, covered, instrumentable, identity=None):
    """SEE-1594 A04/A05：store 层唯一合法种子 = 绑定映射的 /2 派生缓存。"""
    import tests.unit.attribution_fixtures as _fx
    return _fx.seed_projection(
        proj, target, {"test_x.gd::test_x": {"calc.gd": sorted(covered)}},
        scripts=["res://tests/test_x.gd"],
        instrumentable={"calc.gd": sorted(instrumentable)},
        identity=identity if identity is not None else _ident(proj))


def _ident(proj):
    return identity_pack(str(proj), detect_binary_kind())


class TestWarmPool:
    def test_cold_build_then_warm_zero_cost_reuse(self, tmp_path):
        """冷首建一次；第二次 acquire 复用同一槽（warm 边际 ≈0）。"""
        proj, _ = _write_project(tmp_path)
        s1 = shadowpool.acquire_slot(str(proj), "win64", ["calc.gd"],
                                     wiring_hash="w1")
        root1 = s1.root
        assert "warm:created" in " ".join(s1.freshness)
        shadowpool.release_slot(s1)
        s2 = shadowpool.acquire_slot(str(proj), "win64", ["calc.gd"],
                                     wiring_hash="w1")
        try:
            assert Path(s2.root) == Path(root1), "warm 池复用同一槽树"
            assert "warm:reused" in " ".join(s2.freshness)
            assert "warm:created" not in s2.freshness
        finally:
            shadowpool.release_slot(s2)

    def test_each_run_single_baseline_via_shared_snapshot(self, tmp_path,
                                                          monkeypatch):
        """确定性门：warm 全复用仅一次 baseline——零执行回退必须注入父层
        共享 baseline（B 场景 GUT 调用 = 1）。A09：证书唯一来源 = 新鲜
        运行时映射（种子 killer 身份；coverage 过滤关断以隔离证书复用）。"""
        proj, target = _write_project(tmp_path)
        calls = {"gut": 0}
        state = {"n": 0}

        def fake(root, timeout_s=60, tests_glob=None):
            state["n"] += 1
            calls["gut"] += 1
            if state["n"] == 1:
                return (0, "* t0\n[passed]")
            return (1, KILL_TAIL)

        monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
        # SEE-1631 §SPEC-020 映射：本测试主体为 legacy 冷启动机制
        # （共享快照/预算重试/prefilter 复用）——显式回退 cold 源；
        # map 源行为由 test_c2_verdict_source_see1631.py 专属覆盖。
        monkeypatch.setenv("GQT_MUTATION_BASELINE_SOURCE", "cold")
        monkeypatch.setattr(_gqt_cold, "run_once", _wrap_gut_fake(fake))
        _seed(proj, target, {2}, {2, 5})
        r1 = run_mutation(str(target), str(proj), budget=10,
                          tests_glob=_materialize_selection(proj, ["test_x.gd"]),
                          reuse_coverage=False)
        assert r1["summary"]["killed"] == 6
        assert calls["gut"] == 7, "一轮 = 1 baseline + 6 mutant 轮"
        r2 = run_mutation(str(target), str(proj), budget=10,
                          tests_glob=_materialize_selection(proj, ["test_x.gd"]),
                          reuse_coverage=False)
        # 二轮：全 killed 复用 → 仅 baseline 一次（零执行零额外 baseline）
        assert r2["summary"]["resumed"] == 6
        assert calls["gut"] == 8, "二轮只增 1 次 baseline（复用零 GUT）"

    def test_warm_reuse_across_runs_keeps_pool_record(self, tmp_path):
        proj, _ = _write_project(tmp_path)
        s1 = shadowpool.acquire_slot(str(proj), "win64", ["calc.gd"],
                                     wiring_hash="w1")
        shadowpool.release_slot(s1)
        import json
        pool = json.loads((proj / ".qa-cache" / "mutation-pool" /
                           "pool.json").read_text(encoding="utf-8"))
        assert len(pool["slots"]) == 1
        rec = list(pool["slots"].values())[0]
        assert rec["in_use"] is False
        assert rec["wiring_hash"] == "w1"


def _tamper_projection_identity(proj, target, tests_glob_contains):
    """把 materialized glob 下的 /2 条目身份改成漂移形态（读侧必须拒绝）。"""
    import json as _json
    cache = (Path(proj) / ".qa-cache" / "gqt-coverage")
    for entry in sorted(cache.glob("*.json")):
        raw = _json.loads(entry.read_text(encoding="utf-8"))
        if tests_glob_contains in (raw.get("tests_glob") or ""):
            ident = raw.get("identity") or {}
            ident["gut_addon_hash"] = "drifted"
            raw["identity"] = ident
            entry.write_text(_json.dumps(raw, ensure_ascii=False),
                             encoding="utf-8")
            return entry
    raise AssertionError("no projected entry under the selection glob")


class TestCoveragePrefilterAuto:
    def test_auto_enabled_with_matching_identity(self, tmp_path, monkeypatch):
        """默认自动启用：selection 解析映射 → /2 绑定命中 → uncovered 过滤
        生效（S2.1 起显式 --tests 不再消费 map 派生 prefilter，行为钉走
        真实选面路径）。"""
        proj, target = _write_project(tmp_path)
        _seed(proj, target, {2}, {2, 5})
        state = {"n": 0}

        def fake(root, timeout_s=60, tests_glob=None):
            state["n"] += 1
            if state["n"] == 1:
                return (0, "* t0\n[passed]")
            return (1, KILL_TAIL)

        monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
        # SEE-1631 §SPEC-020 映射：本测试主体为 legacy 冷启动机制
        # （共享快照/预算重试/prefilter 复用）——显式回退 cold 源；
        # map 源行为由 test_c2_verdict_source_see1631.py 专属覆盖。
        monkeypatch.setenv("GQT_MUTATION_BASELINE_SOURCE", "cold")
        monkeypatch.setattr(_gqt_cold, "run_once", _wrap_gut_fake(fake))
        r = run_mutation(str(target), str(proj), budget=10,
                         select_mode="line")
        uncovered = [f for f in r["failures"] if f["verdict"] == "uncovered"]
        assert len(uncovered) == 3, "sub 的 3 个 uncovered 位点被过滤"
        assert r["ok"] is True, "uncovered 不进 ok 门禁"

    def test_drifted_leftover_entry_leaks_nothing_under_explicit_tests(
            self, tmp_path, monkeypatch, capsys):
        """S2.1 单真源性质：/1 时代的身份漂移读拒绝保留在解析链单点钉
        （test_line_mutation_cli_see1587）；显式 --tests 下盘上残留漂移
        条目不参与任何消费——不泄漏不毒化（全量跑 = 未过滤）。"""
        proj, target = _write_project(tmp_path)
        _seed(proj, target, {2}, {2, 5},
              identity=dict(_ident(proj), gut_addon_hash="drifted"))
        state = {"n": 0}

        def fake(root, timeout_s=60, tests_glob=None):
            state["n"] += 1
            if state["n"] == 1:
                return (0, "* t0\n[passed]")
            return (1, KILL_TAIL)

        monkeypatch.setattr(_gqt_cold, "run_once", _wrap_gut_fake(fake))
        r = run_mutation(str(target), str(proj), budget=10,
                         tests_glob="res://tests/")
        assert r["summary"]["killed"] == 6, "残留条目不消费 = 全量跑"
        err = capsys.readouterr().err
        # 漂移原因聚合披露可见（宁披露），但绝不参与过滤
        assert "identity drift" in err
        assert "selection resolved no attribution map" in err

    def test_no_reuse_coverage_flag_disables(self, tmp_path, monkeypatch):
        proj, target = _write_project(tmp_path)
        _seed(proj, target, {2}, {2, 5})
        state = {"n": 0}

        def fake(root, timeout_s=60, tests_glob=None):
            state["n"] += 1
            if state["n"] == 1:
                return (0, "* t0\n[passed]")
            return (1, KILL_TAIL)

        monkeypatch.setattr(_gqt_cold, "run_once", _wrap_gut_fake(fake))
        r = run_mutation(str(target), str(proj), budget=10,
                         tests_glob=_materialize_selection(proj, ["test_x.gd"]),
                          reuse_coverage=False)
        assert r["summary"]["killed"] == 6, "--no-reuse-coverage 全跑"


class TestKilledCertExactReuse:
    def test_new_pin_does_not_invalidate_old_killed(self, tmp_path,
                                                    monkeypatch):
        """killed_by 证书精确复用：加新 pin 不失效旧 killed（零额外重跑）。
        A09：证书 = 新鲜运行时映射（种子 killer 身份）。"""
        proj, target = _write_project(tmp_path)
        state = {"n": 0}

        def fake(root, timeout_s=60, tests_glob=None):
            state["n"] += 1
            if state["n"] == 1:
                return (0, "* t0\n[passed]")
            return (1, KILL_TAIL)

        monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
        # SEE-1631 §SPEC-020 映射：本测试主体为 legacy 冷启动机制
        # （共享快照/预算重试/prefilter 复用）——显式回退 cold 源；
        # map 源行为由 test_c2_verdict_source_see1631.py 专属覆盖。
        monkeypatch.setenv("GQT_MUTATION_BASELINE_SOURCE", "cold")
        monkeypatch.setattr(_gqt_cold, "run_once", _wrap_gut_fake(fake))
        _seed(proj, target, {2}, {2, 5})
        r1 = run_mutation(str(target), str(proj), budget=10,
                          tests_glob=_materialize_selection(proj, ["test_x.gd"]),
                          reuse_coverage=False)
        assert r1["summary"]["killed"] == 6
        assert r1["summary"].get("killed_by_certificates"), \
            "killed 记录必须携带证书"
        # 新增一个测试文件（加新 pin 的 hardener 循环形态）
        (proj / "tests" / "test_new_pin.gd").write_text(
            "extends GutTest\n\nfunc test_new_pin():\n\tpass\n")
        r2 = run_mutation(str(target), str(proj), budget=10,
                          tests_glob=_materialize_selection(proj, ["test_x.gd"]))
        assert r2["summary"]["resumed"] == 6, \
            "新增测试不失效旧 killed（kill 单调性）"
        assert r2["summary"]["killed"] == 6


class TestBudgetPrune:
    def test_pool_prune_by_count(self, tmp_path, monkeypatch):
        """超槽数（缺省 8）LRU prune：最久未用未持锁槽被删。"""
        proj, _ = _write_project(tmp_path)
        monkeypatch.setattr(shadow, "DEFAULT_POOL_MAX_SLOTS", 2)
        for i in range(3):
            s = shadowpool.acquire_slot(str(proj), "win64", ["calc.gd"],
                                        wiring_hash=f"w{i}")
            shadowpool.release_slot(s)
        import json
        pool = json.loads((proj / ".qa-cache" / "mutation-pool" /
                           "pool.json").read_text(encoding="utf-8"))
        assert len(pool["slots"]) <= 2, "超槽数必须 prune"

    def test_pool_prune_by_budget(self, tmp_path, monkeypatch):
        proj, _ = _write_project(tmp_path)
        monkeypatch.setenv(shadow.ENV_POOL_BUDGET_MB, "1")
        for i in range(2):
            s = shadowpool.acquire_slot(str(proj), "win64", ["calc.gd"],
                                        wiring_hash=f"wb{i}")
            shadowpool.release_slot(s)
        import json
        pool = json.loads((proj / ".qa-cache" / "mutation-pool" /
                           "pool.json").read_text(encoding="utf-8"))
        total = sum(int(v.get("size_bytes") or 0) for v in pool["slots"].values())
        assert total <= 1 * 1024 * 1024

    def test_pool_budget_floor_rejects_zero_and_negative(self, monkeypatch):
        """预算下限：ENV 0/负数按 1MB 下限钳制（0 预算 = 每轮清空池，
        warm 池永久失效）。"""
        monkeypatch.setenv(shadow.ENV_POOL_BUDGET_MB, "0")
        assert shadow.pool_budget_bytes() >= 1024 * 1024
        monkeypatch.setenv(shadow.ENV_POOL_BUDGET_MB, "-5")
        assert shadow.pool_budget_bytes() >= 1024 * 1024

    def test_locked_slot_never_pruned(self, tmp_path, monkeypatch):
        proj, _ = _write_project(tmp_path)
        monkeypatch.setattr(shadow, "DEFAULT_POOL_MAX_SLOTS", 1)
        held = shadowpool.acquire_slot(str(proj), "win64", ["calc.gd"],
                                       wiring_hash="wh")
        s2 = shadowpool.acquire_slot(str(proj), "win64", ["calc.gd"],
                                     wiring_hash="wh")
        # held 持锁 → prune 不删它；s2 是同 wiring 新槽（held 占用中）
        shadowpool.release_slot(s2)
        assert Path(held.root).is_dir(), "持锁槽不得被 prune"
        shadowpool.release_slot(held)


class TestLinuxFreshFarm:
    def test_linux_warm_slot_lifecycle(self, tmp_path):
        """SEE-1589 B：Linux 与 win64 同走 warm 池（复用），不再每 run 新建。"""
        proj, _ = _write_project(tmp_path)
        s1 = shadowpool.acquire_slot(str(proj), "linux", ["calc.gd"],
                                     wiring_hash="w")
        root1 = Path(s1.root)
        assert s1.mode == "warm"
        assert s1.farm["decision"] == "created"
        shadowpool.release_slot(s1)
        assert root1.exists(), "warm 槽保留供下一轮复用"

    def test_targeted_channel_on_single_point(self, tmp_path, monkeypatch):
        """单点定向同步通道：targeted_only acquire 跳过全量 delta。"""
        proj, _ = _write_project(tmp_path)
        import subprocess as sp
        calls = {"git": 0}
        real_run = sp.run

        def counting_run(*a, **k):
            if a and a[0] and a[0][0] == "git":
                calls["git"] += 1
            return real_run(*a, **k)

        monkeypatch.setattr(shadow.subprocess, "run", counting_run)
        slot = shadowpool.acquire_slot(str(proj), "win64", ["calc.gd"],
                                       wiring_hash="w", targeted_only=True)
        try:
            assert calls["git"] == 0, "定向通道不付全量 git status"
        finally:
            shadowpool.release_slot(slot)
