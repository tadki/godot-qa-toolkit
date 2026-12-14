#!/usr/bin/env python3
"""SEE-1726 §SPEC-003 测试臂包装：为 perf1 harness 的 "changed" 面在 prepare
之后注入预设的新增/变更测试事件（真实 prepare 的 tests_face 对账等价形态）。

仅测试面用途：产品代码零新增开关；事件经 face_events 既有 run-local 通道，
与真实 prepare 捕获的字典同形（{"test_new": [...]}）。
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SRC = REPO / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from godot_qa_toolkit.mutation import face_events, map_contract

_ORIG_REFRESH = map_contract.refresh


def _refresh_then_seed(*args, **kwargs):
    out = _ORIG_REFRESH(*args, **kwargs)
    events = json.loads(os.environ.get("SEE1726_CHANGED_EVENTS") or "{}")
    face_events.record_prepare_events(events)
    return out


def main(argv: list[str]) -> int:
    map_contract.refresh = _refresh_then_seed
    face_events.record_prepare_events(
        json.loads(os.environ.get("SEE1726_CHANGED_EVENTS") or "{}"))
    from godot_qa_toolkit import cli
    return cli_main(argv)


def cli_main(argv: list[str]) -> int:
    from godot_qa_toolkit.cli import main as _main
    return _main(argv)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
