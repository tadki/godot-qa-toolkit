"""SEE-1720 M-1 — 等待上限接线钉（机制路径表面钉，S8 家族口径）。

复核 M-1：等待上限只覆盖冷通道与 `map_contract.refresh`；gherkin 四处
闸、常驻 worker 闸、`ensure_map` 增量与默认位重建的锁仍是无限等待。
本钉钉住**每一处闸/锁构造都带 `wait_timeout_s`**；上限本身的行为
（推导、具名超限）由 engine/truth_select 的既有行为用例承载。

规则：这些文件里每一处 `GlobalGodotGate(` 与 `_refresh_lock(` 调用
都必须传 `wait_timeout_s`——新增裸构造即红。
"""


from __future__ import annotations  # gazelle:include_dep //:cat_root_all_info,//:cat_src_all_info

import re
from pathlib import Path

REPO = Path(__file__).parents[2]

GATE_FILES = [
    "src/godot_qa_toolkit/gherkin/addon.py",
    "src/godot_qa_toolkit/gherkin/mutate_runner.py",
    "src/godot_qa_toolkit/gherkin/run.py",
    "src/godot_qa_toolkit/gherkin/suite.py",
    "src/godot_qa_toolkit/gutexec/resident.py",
]
LOCK_FILES = [
    "src/godot_qa_toolkit/mutation/truth_select.py",
]


def _call_sites(text: str, name: str) -> "list[str]":
    out = []
    for m in re.finditer(re.escape(name) + r"\(", text):
        depth = 0
        start = m.end() - 1
        for i in range(start, min(len(text), start + 400)):
            if text[i] == "(":
                depth += 1
            elif text[i] == ")":
                depth -= 1
                if depth == 0:
                    out.append(text[start:i + 1])
                    break
        else:
            out.append(text[start:start + 400])
    return out


def test_every_gate_construction_carries_wait_cap():
    offenders = []
    for rel in GATE_FILES:
        text = (REPO / rel).read_text(encoding="utf-8")
        for call in _call_sites(text, "GlobalGodotGate"):
            if "wait_timeout_s" not in call:
                offenders.append(f"{rel}: {call[:120]}")
    assert offenders == [], (
        "每处引擎槽位闸都必须带 wait_timeout_s（SEE-1720 §SPEC-003 M-1）: "
        + "; ".join(offenders))


def test_every_map_lock_construction_carries_wait_cap():
    offenders = []
    for rel in LOCK_FILES:
        text = (REPO / rel).read_text(encoding="utf-8")
        for call in _call_sites(text, "_refresh_lock("):
            if "wait_timeout_s" not in call:
                offenders.append(f"{rel}: {call[:120]}")
    assert offenders == [], (
        "每处地图锁都必须带 wait_timeout_s（SEE-1720 §SPEC-003 M-1）: "
        + "; ".join(offenders))
