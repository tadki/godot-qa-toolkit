"""§SPEC-1420-04（报告 id 列）+ §SPEC-1420-10（一致性回归：差分 vs
--mutate-all 全量跑 verdict 完全一致 / untouched 全披露）。
"""

from godot_qa_toolkit.mutation import runner_batch  # noqa: E402,F401 — SEE-1831② 补丁宿主随定义模块（E4a 可见）
from godot_qa_toolkit.attrmap import map_source as ams

import sys
from pathlib import Path


from godot_qa_toolkit.mutation import runner as mrunner
import godot_qa_toolkit.gutexec.cold as _gqt_cold
from tests.support.gut_leg_fake import (
    install_role_leg as _install_role_leg,
    make_leg_result as _make_leg_result)
from tests.support.gut_leg_fake import wrap_gut_fake as _wrap_gut_fake

TARGET_SRC = ("func add(a, b):\n"
              "\treturn a + b\n"
              "\n"
              "func sub(a, b):\n"
              "\treturn a - b\n")


def _sel_face_killer(proj):
    """SEE-1756 A2 改钉：运行面用物化选择目录且含 killer wrapper——
    证书选面门按选面判 killer 在场。"""
    from godot_qa_toolkit.mutation.truth_select import materialize_selection
    return materialize_selection(str(proj), ["res://tests/test_x.gd"])


def _write_project(tmp_path, src=TARGET_SRC):
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "addons" / "gut").mkdir(parents=True)
    (proj / "addons" / "gut" / "gut_cmdln.gd").write_text("# stub")
    # SEE-1550：killer 测试脚本必须在场（killed_by 证书按真实 tests 树解析）
    tests = proj / "tests"
    tests.mkdir()
    (tests / "test_x.gd").write_text(
        "extends GutTest\n\nfunc test_x():\n\tpass\n")
    target = proj / "calc.gd"
    target.write_text(src)
    return proj, target


KILL_TAIL = "* test_x\n\t\ttest_x [Failed]"


class TestReportIdColumn:
    def test_failures_carry_stable_id(self, tmp_path, monkeypatch):
        proj, target = _write_project(tmp_path)

        def all_pass(root, timeout_s=60, tests_glob=None):
            return (0, "all passed")

        monkeypatch.setattr(_gqt_cold, "run_once", _wrap_gut_fake(all_pass))
        r = runner_batch.run_mutation(str(target), str(proj), budget=10,
                                 tests_glob="res://tests/")
        assert r["failures"]
        for f in r["failures"]:
            # id = <file>#<scope_id>#<n>（D3）
            parts = f["id"].split("#")
            assert parts[-1].isdigit()
            assert parts[-2] in ("func:add", "func:sub")
            assert f["id"].endswith("calc.gd#") is False
            assert f["id"].split("#")[0].endswith("calc.gd")

    def test_id_stable_across_runs_same_scope_content(self, tmp_path,
                                                      monkeypatch):
        proj, target = _write_project(tmp_path)

        def all_pass(root, timeout_s=60, tests_glob=None):
            return (0, "all passed")

        monkeypatch.setattr(_gqt_cold, "run_once", _wrap_gut_fake(all_pass))
        r1 = runner_batch.run_mutation(str(target), str(proj), budget=10,
                                  tests_glob="res://tests/")
        r2 = runner_batch.run_mutation(str(target), str(proj), budget=10,
                                  tests_glob="res://tests/")
        key = lambda fs: sorted((f["kind"], f["original"], f["mutated"],
                                 f["id"]) for f in fs)  # noqa: E731
        assert key(r1["failures"]) == key(r2["failures"])


class TestDiffVsMutateAllConsistency:
    def test_no_truncation_verdicts_identical(self, tmp_path, monkeypatch):
        """定案 §四.3：无截断 fixture——差分跑 vs --mutate-all 全量跑，
        逐位点 verdict 完全一致（100%）。

        verdict 按 mutant 谓词确定性判定（add scope 杀、sub scope 活）——
        call 序 fake 对差分重跑子集天然不同位，不能充当逐位点 oracle。"""
        proj, target = _write_project(tmp_path)

        calls = {"n": 0}
        src_lines = TARGET_SRC.splitlines()

        def _slot_leg(request):
            calls["n"] += 1
            p = Path(str(request.project_root)) / "calc.gd"
            text = p.read_text(encoding="utf-8") if p.is_file() else TARGET_SRC
            cur = text.splitlines()
            diff_idx = next((i for i in range(min(len(src_lines), len(cur)))
                             if cur[i] != src_lines[i]), None)
            if diff_idx is not None and diff_idx < 3:
                from tests.support.gut_leg_fake import KILL_TAIL_STD
                return _make_leg_result(1, KILL_TAIL_STD, status="failed")
            from tests.support.gut_leg_fake import SURVIVE_TAIL_STD
            return _make_leg_result(0, SURVIVE_TAIL_STD, status="passed")

        monkeypatch.setattr(_gqt_cold, "run_once", _slot_leg)
        diff_run = runner_batch.run_mutation(str(target), str(proj), budget=10,
                                        tests_glob="res://tests/")
        assert diff_run["summary"]["killed"] == 3
        assert diff_run["summary"]["survived"] == 3
        # 二轮（零改动）：add 的 killed 复用 + sub 的 survived 重跑
        r2 = runner_batch.run_mutation(str(target), str(proj), budget=10,
                                  tests_glob="res://tests/")
        # 三轮 --mutate-all：全位点重跑
        all_run = runner_batch.run_mutation(str(target), str(proj), budget=10,
                                       tests_glob=_sel_face_killer(proj),
                                       mutate_all=True)
        # verdict 面：非 killed 明细逐一对照 + killed 计数对照
        fkey = lambda fs: sorted(  # noqa: E731
            (f["kind"], f["original"], f["mutated"], f["verdict"])
            for f in fs)
        assert fkey(r2["failures"]) == fkey(all_run["failures"])
        assert r2["summary"]["killed"] == all_run["summary"]["killed"]
        assert r2["ok"] == all_run["ok"] == diff_run["ok"]
        # 一致性口径：--mutate-all 全量位点的 verdict 集与差分位点的 verdict
        # 集逐位点相同（同一 fake 对同一 mutant 给同一 verdict——killed 复用
        # 的位点其 verdict 即首跑 verdict）
        assert diff_run["summary"]["killed"] == all_run["summary"]["killed"]

    def test_truncation_covered_consistent_and_untouched_disclosed(
            self, tmp_path, monkeypatch):
        """截断 fixture：covered verdict 一致 + untouched 全披露（行号区间）。"""
        src = ("func one(a):\n"
               "\treturn a + 1\n"
               "\n"
               "func two(a):\n"
               "\treturn a + 2\n")
        proj, target = _write_project(tmp_path, src)
        # 位点数手算：one = AOR 3（+→-,*,/）+ boundary 2（1→0,-1）= 5；
        # two = AOR 3（"2" 无 boundary 变异）→ 共 8。

        def mk_kill_all():
            state = {"n": 0}

            def kill_all(root, timeout_s=60, tests_glob=None):
                state["n"] += 1
                if state["n"] == 1:
                    return (0, "baseline ok")
                return (1, KILL_TAIL)

            return kill_all

        monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
        # A09：证书复用隔离——coverage 过滤关断
        # A09：killed 复用唯一依据 = 新鲜运行时映射证书——首跑前与源码
        # 变更后各刷新一次映射（模拟生产 map 刷新）；coverage 过滤关断。
        import tests.unit.attribution_fixtures as _fx
        from godot_qa_toolkit.mutation import truth_select as _ts

        def _seed_map():
            _fx.install_recipe(proj)
            _fx.line_facts_map(proj, {"test_x.gd::test_x": {"calc.gd": [2, 5]}},
                               instrumentable={"calc.gd": [2, 5]})
            ams._fresh_recipe_hash.cache_clear()
            ams._test_scripts_by_name.cache_clear()

        monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
        monkeypatch.setattr(_gqt_cold, "run_once", _wrap_gut_fake(mk_kill_all()))
        _seed_map()
        # SEE-1631 §SPEC-020 映射：本测试主体为 legacy 冷启动
        # 判定链——显式回退 cold 源（map 源行为有专属新测试）。
        monkeypatch.setenv("GQT_MUTATION_BASELINE_SOURCE", "cold")
        full = runner_batch.run_mutation(str(target), str(proj), budget=10,
                                    tests_glob=_sel_face_killer(proj),
                                    reuse_coverage=False)
        assert full["summary"]["killed"] == 8
        # 差分 + 预算截断：改 two 的函数体 → retry 3，budget=2 → untouched 1
        target.write_text(src.replace("return a + 2", "return a + 20"))
        _seed_map()
        # SEE-1631 §SPEC-020 映射：本测试主体为 legacy 冷启动
        # 判定链——显式回退 cold 源（map 源行为有专属新测试）。
        monkeypatch.setenv("GQT_MUTATION_BASELINE_SOURCE", "cold")
        monkeypatch.setattr(_gqt_cold, "run_once", _wrap_gut_fake(mk_kill_all()))
        r2 = runner_batch.run_mutation(str(target), str(proj), budget=2,
                                  tests_glob=_sel_face_killer(proj),
                                  reuse_coverage=False)
        s = r2["summary"]
        assert s["executed"] == 2 and s["retry_total"] == 3
        assert s["untouched_ranges"] and len(s["untouched_ranges"]) == 1
        # covered verdict 一致：two 已执行位点全 killed（同 fake 确定性）
        # 口径：复用 5（one 全 killed）+ executed 2（two 前两位点）= killed 7
        assert s["killed"] == 7
