from godot_qa_toolkit.attrmap import map_source as ams
"""SEE-1420 code-fix 续派回归测试：D3（不可插桩行 ≠ uncovered）+ O1（损坏
manifest 告警）+ O2（executed 实际执行语义）+ O3（--mutate-all 披露对齐）。

每项断言均锚定修复前的具体错误形态（红→绿实证）。
"""

from godot_qa_toolkit.mutation import runner_batch  # noqa: E402,F401 — SEE-1831② 补丁宿主随定义模块（E4a 可见）

import sys
from pathlib import Path


import tests.unit.attribution_fixtures as fx
from godot_qa_toolkit.mutation import runner as mrunner
from godot_qa_toolkit.coverlink import save_coverage
from godot_qa_toolkit.mutation.identity import identity_pack
from godot_qa_toolkit.gutexec.engine import detect_binary_kind


def _ident(proj):
    # SEE-1550 L1：prefilter 身份包全匹配——测试侧与 run_mutation 同源落盘
    return identity_pack(str(proj), detect_binary_kind())
from godot_qa_toolkit.mutation.resume2 import ResumeStoreV2

KILL_TAIL = "* test_x\n\t\ttest_x [Failed]"

# SEE-1594 A04/A05：store 层唯一合法种子 = 绑定映射的 /2 派生缓存
IDENT = "test_x.gd::t1"  # 运行时注册表裸名形态（auto 选面按名查表）


def _seed(proj, target, covered, instrumentable):
    fx.seed_projection(
        proj, target, {IDENT: {"calc.gd": sorted(covered)}},
        scripts=["res://tests/test_x.gd"],
        instrumentable={"calc.gd": sorted(instrumentable)},
        identity=_ident(proj), legacy_compat=True)


def _write_project(tmp_path, src):
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "addons" / "gut").mkdir(parents=True)
    (proj / "addons" / "gut" / "gut_cmdln.gd").write_text("# stub")
    target = proj / "calc.gd"
    target.write_text(src)
    fx.install_recipe(proj)
    # 真实测试文件：auto 选面按 tests 树查表解析身份（S2.1 行为钉走选面路径）
    (proj / "tests" / "test_x.gd").write_text("extends GutTest\n")
    from godot_qa_toolkit.mutation import truth_select
    ams._fresh_recipe_hash.cache_clear()
    return proj, target


def _mk_kill_fake():
    state = {"n": 0}

    def kill_all(root, timeout_s=60, tests_glob=None):
        state["n"] += 1
        if state["n"] == 1:
            return (0, "baseline ok")
        return (1, KILL_TAIL)

    return kill_all


# ---------------------------------------------------------------------------
# D3（MEDIUM）：不可插桩行 ≠ uncovered
# ---------------------------------------------------------------------------

# 位点行集合：var 初始化器（3, 4 行——可插桩面外）+ func 体（7 行）
INIT_SRC = ("extends Node\n"
            "\n"
            "var base_hp := 10 - 3\n"  # line 3：成员初始化器（不可插桩行）
            "var scale := 2 + 1\n"     # line 4：成员初始化器（不可插桩行）
            "\n"
            "func damage(amount: int = 5 - 1) -> int:\n"
            "\treturn base_hp - amount * scale\n")  # line 7（可插桩）


class TestD3NonInstrumentableNotUncovered:
    def test_non_instrumentable_lines_classified_load_time(self, tmp_path,
                                                           monkeypatch):
        """SEE-1420 修复意图（不误标 uncovered）保留；SEE-1754 §SPEC-007
        收紧归类：行 3/4（module 级 var 初始化器，不可插桩）现在标
        load_time——不计 uncovered、不进执行数；行 7（可插桩且未覆盖）
        仍是唯一合法 uncovered。"""
        proj, target = _write_project(tmp_path, INIT_SRC)
        # 可插桩面 = {7}（行 7 可插桩但未覆盖——它才是合法 uncovered 对象）
        _seed(proj, target, set(), {7})
        monkeypatch.setattr(mrunner, "_run_gut_on_project", _mk_kill_fake())
        monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
        r = runner_batch.run_mutation(str(target), str(proj), budget=10,
                                 select_mode="line", reuse_coverage=True)
        s = r["summary"]
        # 行 3/4（不可插桩）位点绝不标 uncovered（原修复意图不变）
        uncovered = [f for f in r["failures"] if f["verdict"] == "uncovered"]
        assert not any(f["line"] in (3, 4) for f in uncovered), \
            "non-instrumentable lines must never enter the uncovered skip set"
        # 行 7（可插桩且未覆盖）才是合法 uncovered（该行 3 个变异位点全数）
        assert uncovered and all(f["line"] == 7 for f in uncovered)
        assert s["uncovered"] == len(uncovered) == \
            sum(1 for f in r["failures"] if f["verdict"] == "uncovered")
        # §SPEC-007：行 3/4 位点具名单列为 load_time（不占 uncovered，
        # 不进执行数——site_decisions 可追踪）
        disc = s.get("load_time") or {}
        assert disc.get("count", 0) >= 2, (
            f"declaration-line sites must be disclosed as load_time: {s}")
        assert set(disc.get("sites", {}).values()) >= {3, 4}
        assert s.get("site_decisions") and \
            any(t == "load_time" for t in s["site_decisions"].values())

    def test_instrumentable_face_missing_falls_back_unfiltered(self, tmp_path,
                                                               monkeypatch,
                                                               capsys):
        """/2 条目无 instrumentable_lines（盘上手写残留形态）→ 不过滤
        （宁多跑不假阴性；face 缺失降级路径保留；S2.1 起解析链单点钉）。"""
        import json as _json


        from godot_qa_toolkit import coverlink
        from godot_qa_toolkit.attrmap import ledger_entry as _le
        from godot_qa_toolkit.digest import sha256_file
        from godot_qa_toolkit.mutation import prefilter
        proj, target = _write_project(tmp_path, INIT_SRC)
        map_file = fx.line_facts_map(
            proj, {IDENT: {"calc.gd": []}},
            instrumentable={"calc.gd": [7]}, legacy_compat=True)
        # B07b 账本绑定口径：/2 条目绑定包 = 账本指纹 + 目标 sha
        fingerprint = _le.ledger_fingerprint(str(proj))
        # 无 instrumentable_lines 键的 /2 条目（绑定仍对当前账本有效）
        assert save_coverage(set(), 6, str(proj), str(target), "res://tests/",
                             identity=_ident(proj),
                             projection={"source": coverlink.PROJECTION_SOURCE_LEDGER,
                                         "ledger_fingerprint": fingerprint,
                                         "tests_glob": "res://tests/",
                                         "target_file_sha256": sha256_file(
                                             target)}) is True
        cov, inst, reason, state = prefilter.resolve_coverage_for_prefilter(
            str(proj), str(target), "res://tests/",
            scripts=None, identity=_ident(proj),
            map_path=map_file)
        assert cov is None and inst is None
        assert state == "instrumentable_face_missing"
        assert "instrumentable face unavailable" in (reason or "")


# ---------------------------------------------------------------------------
# O1（LOW）：损坏 manifest JSON 告警（与坏条目同口径）
# ---------------------------------------------------------------------------


class TestO1CorruptManifestWarns:
    def test_corrupt_manifest_warns_once(self, tmp_path, capsys):
        proj, target = _write_project(tmp_path, INIT_SRC)
        store = ResumeStoreV2(str(proj), str(target), "res://tests/")
        store.ensure_store_dir()
        store.manifest_path.write_text("{not valid json", encoding="utf-8")
        assert store.load_manifest() is None
        assert store.load_manifest() is None
        err = capsys.readouterr().err
        assert "manifest corrupted" in err  # 修复前：静默吞（零告警）
        # 每实例告警一次口径（不重刷）
        assert err.count("manifest corrupted") == 1

    def test_missing_manifest_stays_silent(self, tmp_path, capsys):
        """正对照：首跑无 manifest 是正常形态——不得误报。"""
        proj, target = _write_project(tmp_path, INIT_SRC)
        store = ResumeStoreV2(str(proj), str(target), "res://tests/")
        store.ensure_store_dir()
        assert store.load_manifest() is None
        assert "manifest corrupted" not in capsys.readouterr().err


# ---------------------------------------------------------------------------
# O2（LOW）：summary.executed = 实际执行语义（剔除静态 invalid）
# ---------------------------------------------------------------------------


class TestO2ExecutedIsActualExecution:
    def test_executed_excludes_static_invalid_mutants(self, tmp_path,
                                                      monkeypatch):
        """修复前红：executed 为计划面（含 invalid），20 vs mutants 19 实证
        漂移；修复后：executed = 实际跑 GUT 的位点数。"""
        src = ("func one(a):\n"
               "\treturn a + 1\n"
               "\n"
               "func two(a):\n"
               "\treturn a + 2\n")
        proj, target = _write_project(tmp_path, src)
        monkeypatch.setattr(mrunner, "_run_gut_on_project", _mk_kill_fake())

        from godot_qa_toolkit.mutation import reporting as _rep
        orig_split = _rep._split_invalid_mutants

        def split_with_one_invalid(src_text, mutants):
            # 强制首个 mutant 为静态 invalid（语法预检剔除）——不动生产逻辑
            valid, invalid = orig_split(src_text, mutants)
            if valid:
                return valid[1:], invalid + valid[:1]
            return valid, invalid

        monkeypatch.setattr(_rep, "_split_invalid_mutants",
                            split_with_one_invalid)
        r = runner_batch.run_mutation(str(target), str(proj), budget=10,
                                 tests_glob="res://tests/", mutate_all=True)
        s = r["summary"]
        # 8 位点（手算见 §13 口径）；1 个被静态预检剔除 → 实际执行 7
        assert s["mutants"] == 8
        assert s["invalid_mutants"] == 1
        assert s["executed"] == 7, "executed must count real GUT runs only"
        assert s["executed"] <= s["mutants"]

    def test_executed_equals_valid_count_under_budget(self, tmp_path,
                                                      monkeypatch):
        """budget 截断场景：executed ≤ 截断面且不含 invalid。"""
        src = ("func one(a):\n"
               "\treturn a + 1\n")
        proj, target = _write_project(tmp_path, src)
        monkeypatch.setattr(mrunner, "_run_gut_on_project", _mk_kill_fake())
        r = runner_batch.run_mutation(str(target), str(proj), budget=2,
                                 tests_glob="res://tests/", mutate_all=True)
        s = r["summary"]
        assert s["executed"] == 2
        assert s["executed"] <= s["mutants"]


# ---------------------------------------------------------------------------
# O3（LOW）：--mutate-all 串行/并行披露键集对齐
# ---------------------------------------------------------------------------


class TestO3MutateAllDisclosureAligned:
    def test_parallel_mutate_all_discloses_same_keys(self, tmp_path,
                                                     monkeypatch):
        """并行路径 mutate_all 也须披露 retry_total/executed/untouched_ranges/
        diff_skipped——与串行口径一致（修复前并行缺失，红）。"""
        from godot_qa_toolkit.mutation import executor

        class _SerialPool:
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


        proj, target = _write_project(tmp_path, INIT_SRC)
        monkeypatch.setattr(mrunner, "_run_gut_on_project", _mk_kill_fake())
        monkeypatch.setattr(executor, "_worker_pool", _SerialPool)
        monkeypatch.setattr(
            executor, "_run_baseline_snapshot",
            lambda root, g, t: {"rc": 0, "tail": "", "elapsed": 5.0})
        r = executor.run_mutation_files(
            [str(target)], str(proj), budget=50, timeout_s=60,
            tests_glob="res://tests/", jobs=2, mutate_all=True)
        s = r["results"][0]["summary"]
        for key in ("retry_total", "executed", "untouched_ranges",
                    "diff_skipped"):
            assert key in s, f"parallel mutate_all summary must carry {key}"
        assert s["diff_skipped"] == []
        assert s["executed"] == s["retry_total"]

    def test_serial_mutate_all_discloses_same_keys(self, tmp_path,
                                                   monkeypatch):
        proj, target = _write_project(tmp_path, INIT_SRC)
        monkeypatch.setattr(mrunner, "_run_gut_on_project", _mk_kill_fake())
        r = runner_batch.run_mutation(str(target), str(proj), budget=50,
                                 tests_glob="res://tests/", mutate_all=True)
        s = r["summary"]
        for key in ("retry_total", "executed", "untouched_ranges",
                    "diff_skipped"):
            assert key in s, f"serial mutate_all summary must carry {key}"
        assert s["diff_skipped"] == []
        assert s["executed"] == s["retry_total"]  # 无截断面：全量执行
