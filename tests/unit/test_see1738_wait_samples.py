"""SEE-1738 §SPEC-024 —— 等待上限样本跨进程保存（单元面）。

Owner 2026-12-12 裁决：样本落盘在项目 `.qa-cache` 下、按选面键区分，
跨进程与跨次运行共享；文件缺失或损坏回落 120 秒；并发写不丢样本、不写坏
文件；推导口径不变（4 × 九成分位，下限 30 秒、上限 120 秒，窗口 8，样本
门槛 5）；不进 resume key。
"""

from __future__ import annotations

import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SRC = REPO / "src"

sys.path.insert(0, str(SRC))


class TestHostWaitSamplePersistence:
    """§SPEC-024：等待上限的样本跨进程保存。"""

    def test_samples_shared_across_processes(self, tmp_path):
        from godot_qa_toolkit.mutation import host_wait
        key = host_wait.face_key("res://tests/")
        host_wait.reset_history()
        host_wait.configure(str(tmp_path))
        for _ in range(5):
            host_wait.record_normal_run(key, 10000)
        # 模拟新进程：解除绑定后重新装载同一项目根的盘表
        host_wait.reset_history()
        host_wait.configure(str(tmp_path))
        assert host_wait.derive_wait_ms(key) == (40000, 5), \
            "跨进程装载后 5 条样本 → 推导成立"
        host_wait.reset_history()

    def test_missing_or_corrupt_falls_back_to_default(self, tmp_path):
        from godot_qa_toolkit.mutation import host_wait
        samples = tmp_path / ".qa-cache" / "host-wait-samples.json"
        samples.parent.mkdir(parents=True)
        samples.write_text("not json", encoding="utf-8")
        host_wait.reset_history()
        host_wait.configure(str(tmp_path))
        ms, source, _samples = host_wait.resolve_for_face(
            host_wait.face_key("res://tests/"))
        assert ms == 120000 and source == "default", \
            "文件损坏 → 回落缺省 120 秒（不崩、不猜）"
        host_wait.reset_history()

    def test_derived_source_and_samples_in_resolution(self, tmp_path):
        from godot_qa_toolkit.mutation import host_wait
        host_wait.reset_history()
        host_wait.configure(str(tmp_path))
        key = host_wait.face_key("res://tests/")
        for _ in range(5):
            host_wait.record_normal_run(key, 10000)
        ms, source, samples = host_wait.resolve_for_face(key)
        assert (ms, source, samples) == (40000, "derived", 5)
        last = host_wait.last_resolution()
        assert last == {"ms": 40000, "source": "derived", "samples": 5}, \
            "summary.host_wait 的来源与样本数在场"
        host_wait.reset_history()

    def test_concurrent_record_no_loss(self, tmp_path):
        from godot_qa_toolkit.mutation import host_wait
        host_wait.reset_history()
        host_wait.configure(str(tmp_path))
        key = host_wait.face_key("res://tests/")

        def _rec(i: int) -> None:
            host_wait.record_normal_run(key, 1000 + i)

        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(_rec, range(30)))
        doc = json.loads((tmp_path / ".qa-cache" / "host-wait-samples.json")
                         .read_text(encoding="utf-8"))
        vals = doc[key]
        assert len(vals) == 8, \
            f"并发写不丢样本（窗口上限 8、锁内读改写）：{vals}"
        assert all(isinstance(v, int) and v > 0 for v in vals), \
            "落盘文件必须是合法 JSON 的整数值"
        host_wait.reset_history()
