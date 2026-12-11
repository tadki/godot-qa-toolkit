"""SEE-1738 —— 增量续新的报错面三态收口（自 SEE-1733 迁出：同类第三次
退回，J-R14 → DEF-5 → `_group_fresh_edges` 的 `list(… or [])` 折算）。

管线层三态用例经**真实函数链**（`_group_fresh_edges` 上行 →
`_land_gut_error_map` 落键 → `truth_lines._baseline_gut_error_keys_of`
读侧三态判定）覆盖：本腿 sink 缺席或解析不出（`_read_error_sinks` 返回
None）时「不可得」原样走到落键点——键缺席，读侧按不可得退回并披露；
sink 在场时空数组得 `{}`、有记录则进面，两种情形不变。图契约只有两种
合法形态：字典（含已知空集 `{}`）或键缺席（不可得）；「拿不到」不得
当成「没有报错」（J-R14 假击杀方向：缺掉的预期报错在变异体下出现会被
当成新报错假击杀）。

`d31b282`（把 None 折成 `list(… or [])`）导出树上 None 用例红、交付头
绿（同一份用例文件，换 `PYTHONPATH`）；交付头才引入的落键函数
`_land_gut_error_map`（零行为搬动的提取）在 d31b282 上不存在，其余用例
在那棵树上是 ImportError（读数在交付中如实记录；空数组/有记录两种情形
的语义钉点另由 `test_see1733_j_remainder.py` 在两侧树上绿）。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SRC = REPO / "src"

sys.path.insert(0, str(SRC))

SCRIPT = "res://tests/test_a.gd"
IDENT = SCRIPT + "::test_red"
REC = {"test": SCRIPT + ":test_red", "type": 1, "msg": "expected error",
       "loc": "res://src/a.gd:3"}
OLD = {IDENT: ["baseline-key"]}
# 增量腿的基线：图里已有报错面（字典），本轮重跑 test_a.gd。
BASELINE = {"arms": {"gut_full": {"gut_errors": dict(OLD)}}}
RAN = [{"script": SCRIPT}]


def _fresh(leg_records) -> dict:
    from godot_qa_toolkit.measurement.increment import _group_fresh_edges
    return _group_fresh_edges({"test_to_files": {},
                               "gut_errors_records": leg_records})


def _land_and_read(baseline: dict, fresh: dict, ran: list) -> tuple:
    """真实落键（产品函数 `_land_gut_error_map`）+ 读侧三态判定——
    不在用例里重写落键逻辑。"""
    from godot_qa_toolkit.measurement.increment import _land_gut_error_map
    from godot_qa_toolkit.mutation.truth_lines import (
        _baseline_gut_error_keys_of)
    merged: dict = {}
    _land_gut_error_map(merged, baseline, fresh,
                        dropped_scripts=set(), removed_scripts=set(),
                        ran=ran)
    return merged, _baseline_gut_error_keys_of(merged)


class TestPipelineThreeStates:
    """§SPEC-001：sink 缺席（None）→ 键缺席且读侧判不可得；空数组 →
    `{}`；有记录 → 记录进面。上行、合并、落键、读侧全部产品代码。"""

    def test_none_sink_lands_as_absent_and_reads_unavailable(self):
        fresh = _fresh(None)
        assert fresh.get("gut_errors_records") is None, (
            "本腿 sink 缺席/解析不出（None）必须原样上行，不得折成已知空集"
            " []（d31b282 的 list(… or []) 折算，J-R14 从管线层回归）："
            f"{fresh.get('gut_errors_records')!r}")
        merged, read = _land_and_read(BASELINE, fresh, RAN)
        assert "gut_errors" not in merged, (
            "不可得必须落成键缺席，不得清掉重跑脚本的旧预期报错假装"
            f"「跑干净」：{merged.get('gut_errors')!r}")
        assert read is None, (
            f"读侧必须按键缺席判不可得（None），不得当已知空集：{read!r}")

    def test_empty_array_sink_lands_as_known_empty(self):
        merged, read = _land_and_read(BASELINE, _fresh([]), RAN)
        assert merged.get("gut_errors") == {}, (
            "sink 在场且为零报错 = 已知空集，键照写（空面才让差集击杀"
            f"生效）：{merged.get('gut_errors')!r}")
        assert read == set(), (
            f"读侧已知空集（set()），不是不可得（None）：{read!r}")

    def test_records_land_in_face_and_read_side_sees_keys(self):
        from godot_qa_toolkit.mutation.error_diff import normalize_gut_error
        fresh = _fresh([REC])
        assert fresh.get("gut_errors_records") == [REC], \
            "有记录时记录列表原样上行"
        merged, read = _land_and_read(BASELINE, fresh, RAN)
        assert merged.get("gut_errors") == {IDENT: [normalize_gut_error(REC)]
                                            }, \
            f"重跑且有记录的测试按 fresh 换新：{merged.get('gut_errors')!r}"
        assert read == {normalize_gut_error(REC)}, \
            f"读侧展平看到换新后的归一化键：{read!r}"

    def test_none_sink_without_rerun_keeps_old_face(self):
        """J-R14 边界经真实链：本腿不可得但本轮没有重跑面（ran 空）——
        旧面未被本轮续新触碰，原样保留仍是合法基线。"""
        merged, read = _land_and_read(BASELINE, _fresh(None), [])
        assert merged.get("gut_errors") == dict(OLD), \
            f"没有重跑面时旧面原样保留：{merged.get('gut_errors')!r}"
        assert read == {"baseline-key"}
