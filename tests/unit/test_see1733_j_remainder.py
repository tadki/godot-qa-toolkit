"""SEE-1733 ①f —— 工作项 J 余量（§SPEC-022 / 原 SEE-1729 §SPEC-001～004
行为面）：地图源报错面的读回与落键、worker 通道的腿响应赋值、「基线没有
报错」与「拿不到基线」的区分、增量续新按重跑面合并。

替身约定与 SEE-1728 J 用例一致：引擎输出层替身（marker / 腿响应 dict /
sink 文件）走产品代码路径；钩子取数方式的定性在真机用例
（test_see1728_j_hook_real.py 的 real_godot 形态）。
"""

from __future__ import annotations

import json
import sys
import types
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SRC = REPO / "src"

sys.path.insert(0, str(SRC))

from godot_qa_toolkit.measurement.shadowio import _read_error_sinks  # noqa: E402
from godot_qa_toolkit.mutation import runner  # noqa: E402
from godot_qa_toolkit.mutation.error_diff import (  # noqa: E402
    error_diff_keys, merge_gut_error_map, normalize_gut_error)
from godot_qa_toolkit.mutation.truth_lines import (  # noqa: E402
    _baseline_gut_error_keys_of)

REC = {"test": "res://tests/unit/test_probe.gd:test_kills",
       "type": 1,
       "msg": "Attempt to call function 'null' in base 'Nil'",
       "loc": "res://src/calc.gd:108", "handled": True}

KEY = normalize_gut_error(REC)


# ---------------------------------------------------------------------------
# §SPEC-001：地图源报错面的落键与读回（全量建图与增量续新同一键位置；
# 读侧展平赋 baseline_gut_error_keys；error_diff_keys 兼容已归一化键）
# ---------------------------------------------------------------------------


class TestMapSourceSurface:
    def test_gut_error_map_empty_is_known_empty(self):
        from godot_qa_toolkit.measurement.attribution import _gut_error_map

        assert _gut_error_map(None) is None, "sink 缺席 = 不可得"
        assert _gut_error_map([]) == {}, "钩子跑过且零报错 = 已知空集"
        grouped = _gut_error_map([REC])
        assert grouped == {"res://tests/unit/test_probe.gd::test_kills":
                           [KEY]}

    def test_artifact_gut_errors_lands_in_gut_full_arm(self):
        """§SPEC-001 根因收口：全量建图的报错面落 `arms.gut_full
        .gut_errors`（与增量续新的读写同一键），不再落文档顶层。"""
        from godot_qa_toolkit.measurement.attribution import (
            _attribution_artifact)

        def _artifact(gut_error_map, arms_attr=None):
            return _attribution_artifact(
                "rh", "pr", Path("."), {"enabled": False}, {}, [], {},
                (), arms_attr or {"gut_full": {"observed_pairs": []}}, [],
                gut_error_map=gut_error_map, instrumentable_lines={})

        surface = {"res://t.gd::test_x": ["type|msg|loc|test"]}
        doc = _artifact(dict(surface))
        assert doc["arms"]["gut_full"]["gut_errors"] == surface
        assert "gut_errors" not in doc, "顶层键退役"
        assert _artifact(None).get("arms", {}).get("gut_full", {}) \
            .get("gut_errors", "absent") == "absent", \
            "不可得 = 不写键（旧图缺键即退回）"
        assert _artifact({})["arms"]["gut_full"]["gut_errors"] == {}
        # GUT 臂缺席时不得把报错面写到别的臂或顶层
        doc2 = _artifact(dict(surface), arms_attr={"gherkin": {}})
        assert "gut_errors" not in doc2.get("arms", {}).get("gherkin", {})
        assert "gut_errors" not in doc2

    def test_ownership_baseline_keys_three_states(self):
        """「基线没有报错」与「拿不到基线」分得开：键缺席/形态残缺 =
        None（不可得）；键在场 = 展平值（空 dict = 已知空集）。"""
        assert _baseline_gut_error_keys_of({}) is None, "旧图缺键 = 不可得"
        assert _baseline_gut_error_keys_of({"gut_errors": "bogus"}) is None
        assert _baseline_gut_error_keys_of(
            {"gut_errors": {"res://a.gd::t": [KEY, 3]}}) is None, \
            "残缺的面不当基线"
        assert _baseline_gut_error_keys_of({"gut_errors": {}}) == set(), \
            "已知空集不是不可得"
        assert _baseline_gut_error_keys_of(
            {"gut_errors": {"res://a.gd::t": [KEY],
                            "res://b.gd::u": ["k2"]}}) == {KEY, "k2"}

    def test_error_diff_keys_accepts_normalized_key_baseline(self):
        """读侧与入参形态一致：地图源基线是**已归一化键**，不得被当成
        非 dict 记录丢弃（那会把基线悄悄折成空集，假击杀方向）。"""
        other = dict(REC, msg="a different failure")
        assert error_diff_keys([REC], {KEY}) == set(), "基线已有 = 无差集"
        assert error_diff_keys([other, REC], {KEY}) == {
            normalize_gut_error(other)}
        assert error_diff_keys([REC], [KEY, "k2"]) == set(), \
            "列表形态的键同样直通"
        assert error_diff_keys([REC], None) is None


# ---------------------------------------------------------------------------
# §SPEC-002：worker 通道——腿响应的 gut_errors 赋进 WorkerLegResult
# ---------------------------------------------------------------------------


class TestWorkerChannelAssignment:
    def _interpret(self, resp, tmp_path):
        from godot_qa_toolkit.gutexec.resident import WorkerSession

        session = WorkerSession(str(tmp_path), str(tmp_path), "mutation")
        session._target_res = "res://src/calc.gd"
        return session._interpret(0, resp)

    def test_leg_result_reads_gut_errors_from_response(self, tmp_path):
        leg = self._interpret({"hash_ok": True, "gut_ran": True,
                               "gut_errors": [dict(REC)]}, tmp_path)
        assert leg.gut_errors == [dict(REC)], \
            "§SPEC-002 根因收口：响应的 gut_errors 必须赋进腿结果"

    def test_leg_result_three_states_for_response_key(self, tmp_path):
        """J-R15 三态：响应无 `gut_errors` 键 = None（不可得，parity 基线
        按退回披露，不折成空集）；键在场 = 记录列表（零记录 = [] 已知
        空集）。"""
        leg = self._interpret({"hash_ok": True, "gut_ran": True}, tmp_path)
        assert leg.gut_errors is None, "响应无键 = 不可得"
        leg2 = self._interpret({"hash_ok": True, "gut_ran": True,
                                "gut_errors": []}, tmp_path)
        assert leg2.gut_errors == [], "键在场的零记录 = 已知空集"

    def test_worker_leg_error_diff_kill_uses_leg_records(self, tmp_path,
                                                         monkeypatch):
        """worker 腿的并列判定端到端：腿记录 + 归一化键基线 → killed。"""
        from godot_qa_toolkit.mutation.reporting import \
            _classify_worker_leg_impl

        baseline_key = normalize_gut_error(dict(REC, msg="baseline only"))
        monkeypatch.setattr(runner, "_BASELINE_GUT_ERRORS", {baseline_key})
        script = "res://tests/unit/test_probe.gd"
        owner = types.SimpleNamespace(
            _by_name={"test_kills": [script]},
            owner_of=lambda n: script if n == "test_kills" else None)
        leg = types.SimpleNamespace(gut_errors=[dict(REC)],
                                    dir_capped=False, tests_ran=1,
                                    fail_count=0, hash_ok=True, gut_ran=True,
                                    target_compile_invalid=False,
                                    allow_info=None)
        verdict = _classify_worker_leg_impl(
            types.SimpleNamespace(kind="boundary", original="0",
                                  mutated="1", line=108, column=1,
                                  operator="0→1", stable_id="s#108",
                                  file="res://src/calc.gd"),
            leg, set(), False, lambda m=None: owner, str(tmp_path),
            "extends Node\n")
        assert verdict["verdict"] == "killed"
        assert verdict.get("killed_by_error_diff") is True


# ---------------------------------------------------------------------------
# §SPEC-003：parity 腿空基线不折 None；sink 三态（缺席/残缺 = 不可得）
# ---------------------------------------------------------------------------


class TestEmptyVsUnavailable:
    def test_capture_parity_empty_is_known_empty(self):
        runner._BASELINE_GUT_ERRORS = None
        try:
            runner.capture_parity_baseline_errors(
                types.SimpleNamespace(gut_errors=[dict(REC)]))
            assert runner._BASELINE_GUT_ERRORS == [dict(REC)]
            runner.capture_parity_baseline_errors(
                types.SimpleNamespace(gut_errors=[]))
            assert runner._BASELINE_GUT_ERRORS == [], \
                "parity 腿跑过且零报错 = 已知空基线（差集击杀要能生效）"
            runner.capture_parity_baseline_errors(
                types.SimpleNamespace(gut_errors=None))
            assert runner._BASELINE_GUT_ERRORS is None, \
                "腿记录缺席 = 不可得"
        finally:
            runner._BASELINE_GUT_ERRORS = None

    def _write_sink(self, root: Path, run_uuid: str, body: str) -> Path:
        xdg = root / "xdg"
        shard = xdg / "godot" / "app_userdata" / root.name
        shard.mkdir(parents=True)
        sink = shard / f"qa-cov-attr-errors-{run_uuid}-123.txt"
        sink.write_text(body, encoding="utf-8")
        return xdg

    def test_read_error_sinks_three_states(self, tmp_path):
        assert _read_error_sinks(tmp_path, "nope", [str(tmp_path)],
                                 consume=False) is None, "sink 缺席 = 不可得"
        xdg = self._write_sink(tmp_path, "u1", json.dumps([dict(REC)]))
        recs = _read_error_sinks(tmp_path, "u1", [str(xdg)], consume=False)
        assert recs == [dict(REC)]
        (xdg / "godot" / "app_userdata" / tmp_path.name /
         "qa-cov-attr-errors-u2-123.txt").write_text("[]",
                                                     encoding="utf-8")
        assert _read_error_sinks(tmp_path, "u2", [str(xdg)],
                                 consume=False) == [], "零记录 = 已知空集"
        shard = xdg / "godot" / "app_userdata" / tmp_path.name
        (shard / "qa-cov-attr-errors-u3-123.txt").write_text(
            "{not json", encoding="utf-8")
        assert _read_error_sinks(tmp_path, "u3", [str(xdg)],
                                 consume=False) is None, \
            "残缺的面不当基线（不猜）"
        (shard / "qa-cov-attr-errors-u4-123.txt").write_text(
            '{"not": "a list"}', encoding="utf-8")
        assert _read_error_sinks(tmp_path, "u4", [str(xdg)],
                                 consume=False) is None


# ---------------------------------------------------------------------------
# §SPEC-004：增量续新按重跑面合并——重跑换新（跑干净清掉）、未跑保留、
# 被删清掉；基线无面 = 不可得（面残缺不当基线）
# ---------------------------------------------------------------------------


class TestIncrementMergeRerunFace:
    OLD = {"res://tests/a.gd::test_red": ["old-red-key"],
           "res://tests/b.gd::test_keep": ["keep-key"]}

    def test_rerun_clean_test_cleared(self):
        """重跑且跑干净的测试：旧预期报错换新为空（残留会把真击杀当成
        「基线已有」漏杀）。"""
        out = merge_gut_error_map(dict(self.OLD), [],
                                  rerun_scripts={"res://tests/a.gd"})
        assert out == {"res://tests/b.gd::test_keep": ["keep-key"]}

    def test_rerun_with_fresh_records_replaced(self):
        fresh = [dict(REC, test="res://tests/a.gd:test_red",
                      msg="rerun new error")]
        new_key = normalize_gut_error(fresh[0])
        out = merge_gut_error_map(dict(self.OLD), fresh,
                                  rerun_scripts={"res://tests/a.gd"})
        assert out["res://tests/a.gd::test_red"] == [new_key], \
            "重跑且有记录的测试按 fresh 换新"
        assert out["res://tests/b.gd::test_keep"] == ["keep-key"]

    def test_not_rerun_kept_and_dropped_cleared(self):
        # J-R14 分态后 fresh=None + rerun 非空 = 不可得；本用例钉「未重跑
        # 保留 + 被删清掉」改用已知空集（语义钉点不变）。
        out = merge_gut_error_map(dict(self.OLD), [],
                                  dropped_scripts={"res://tests/gone.gd"},
                                  rerun_scripts={"res://tests/other.gd"})
        assert out == dict(self.OLD)

    def test_unreadable_fresh_surface_is_unavailable_not_clean(self):
        """J-R14：fresh=None（本腿报错面不可得——sink 缺席或解析不出）且
        确实重跑了测试 = 面残缺，不得当成「跑干净」清掉旧条目，按不可得
        处理（缺掉的预期报错在变异体下出现会被当成新报错假击杀）。同条件
        下 fresh=[]（sink 在场、零记录 = 已知空集）的既有断言不变。"""
        out = merge_gut_error_map(dict(self.OLD), None,
                                  rerun_scripts={"res://tests/a.gd"})
        assert out is None, \
            f"面不可得必须按不可得退回，不得清成「跑干净」：{out}"
        out2 = merge_gut_error_map(dict(self.OLD), [],
                                   rerun_scripts={"res://tests/a.gd"})
        assert out2 == {"res://tests/b.gd::test_keep": ["keep-key"]}

    def test_fresh_none_without_rerun_keeps_old_face(self):
        """J-R14 边界：fresh=None 但本轮没有重跑面（rerun_scripts 空）——
        旧面未被本轮续新触碰，原样保留仍是合法基线。"""
        out = merge_gut_error_map(dict(self.OLD), None)
        assert out == dict(self.OLD)

    def test_old_surface_missing_is_unavailable_even_with_fresh(self):
        """基线无面（旧图缺键）时续新只补重跑部分——面残缺，不得当基线。"""
        assert merge_gut_error_map(None, [dict(REC)]) is None
        assert merge_gut_error_map(None, []) is None
        assert merge_gut_error_map(None, None) is None


class TestJErrorFaceThreeState:
    """DEF-5（QA 第四轮，HIGH）：增量续新把报错面写成 null 的根因——
    `_run_increment_arm` 把 `gut_errors_records` 挂在 arm_map 上，但
    `_group_fresh_edges` 只拷 `_FWD_KEYS + _LINE_KEYS`，报错记录被丢弃，
    `fresh.get("gut_errors_records")` 恒 None → merge 返回 None → 落键点
    直接赋值把 `null` 写进图。契约只有两种合法形态：字典（含已知空集
    `{}`）与键缺席（不可得）；`null` 是未定义第三态。"""

    def test_group_fresh_edges_keeps_gut_error_records(self):
        from godot_qa_toolkit.measurement.increment import _group_fresh_edges
        from godot_qa_toolkit.mutation.error_diff import normalize_gut_error
        from godot_qa_toolkit.measurement.shadowio import _read_error_sinks

        assert _read_error_sinks is not None
        rec = {"test": "res://tests/test_a.gd:test_red", "type": 1,
               "msg": "appended-leg error", "loc": "res://a.gd:3"}
        rec_key = normalize_gut_error(rec)
        inc_arm = {"test_to_files": {"res://tests/test_a.gd::test_red":
                                     ["src/a.gd"]},
                   "gut_errors_records": [dict(rec)]}
        out = _group_fresh_edges(inc_arm)
        assert out.get("gut_errors_records") == [dict(rec)], \
            "增量腿的报错记录必须随 fresh 边事实集上行（DEF-5 根因）"

    def test_merge_consumes_increment_leg_records(self):
        from godot_qa_toolkit.mutation.error_diff import merge_gut_error_map
        from godot_qa_toolkit.measurement.increment import _group_fresh_edges
        old = {"res://tests/test_a.gd::test_red": ["old-key"]}
        fresh_records = [{"test": "res://tests/test_a.gd:test_red",
                          "type": 1, "msg": "appended-leg error",
                          "loc": "res://a.gd:3"}]
        inc_arm = {"test_to_files": {}, "gut_errors_records": fresh_records}
        fresh = _group_fresh_edges(inc_arm)
        merged = merge_gut_error_map(
            old, fresh.get("gut_errors_records"),
            rerun_scripts={"res://tests/test_a.gd"})
        assert merged and list(merged["res://tests/test_a.gd::test_red"]) \
            and merged["res://tests/test_a.gd::test_red"] != ["old-key"], \
            "merge 必须消费到增量腿的报错记录（修前恒 None）"
