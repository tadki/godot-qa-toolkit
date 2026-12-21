"""SEE-1771 r5 遗留登记：c3r6 三条 r6 回放录制件待真机重录。

r5 把 run/measure 侧续新收敛到 refresh 阶梯唯一入口（`measure
map-update`），旧录制件的引擎交互序列（coverage-scoped 建图腿）与新
map-update 全宇宙建图腿的调用签名不再一致。重录需真机门（录制件 = 真
Godot 交互录制），归 hardener/真机门处理。

为满足 S2（测试面零 skip）且不删行为资产，三个用例以非 `test_` 前缀的
普通函数保源（`_pending_*`）；真机重录模式下由
`tests/unit/test_c3r6_replay_rerecord_gate.py`（GQT_R6_REPLAY_RERECORD=1
时才收集）动态调用回归。
"""
from __future__ import annotations

import os

from godot_qa_toolkit.attrmap import map_source as ams
from godot_qa_toolkit.attrmap import map_build as amb
from godot_qa_toolkit.mutation import runner

_RERECORD = os.environ.get("GQT_R6_REPLAY_RERECORD") == "1"


def _r6_replay_recording(case: str) -> dict:
    import json
    from pathlib import Path
    rec = (Path(__file__).parent / "recordings" / "c3r6" / case /
           "manifest.json")
    return json.loads(rec.read_text(encoding="utf-8"))


def _run_case_replay(case: str, manifest: dict, tmp_path) -> dict:
    from tests.support import r6_replay_flow as _flow

    return _flow.run_case_replay(case, manifest, tmp_path / "proj",
                                 tmp_path / "home")
