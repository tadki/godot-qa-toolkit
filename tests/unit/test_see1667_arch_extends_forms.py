"""SEE-1667 §SPEC-001（A-BUG-02）：arch extends 守卫覆盖同行与内部类写法。

- 同行 `class_name X extends Y`（classname_extends_stmt）与内部类/嵌套
  `extends Y` 都必须命中 `core/extends-whitelist`——修前这两种写法
  `ok=true` 零违规（假绿）。
- extends 基类 token 独占：`extends Node` 只由 extends 规则报，
  `no-engine-api` 不再对同一基类重复计数（存量两行写法的 no-engine-api
  计数减一，exit code 不变）。
- 对照不变：两行 Button 写法照旧命中；白名单基类零违规；非 extends
  位置的引擎标识符仍由 no-engine-api 计数。
"""


from __future__ import annotations

import json

from godot_qa_toolkit.cli import main as cli_main


def _write(tmp_path, name: str, text: str):
    p = tmp_path / name
    p.write_text(text, encoding="utf-8")
    return p


def _run_gate(capsys, path) -> dict:
    rc = cli_main(["measure", "arch", str(path)])
    assert rc in (0, 1)
    return json.loads(capsys.readouterr().out)


SAMELINE_BTN = "class_name SamelineBtn extends Button\n\n\nfunc v() -> int:\n\treturn 1\n"
SAMELINE_CTL = "class_name SamelineCtl extends Control\n\n\nfunc v() -> int:\n\treturn 1\n"
INNER_BTN = (
    "class_name Outer\n\n\n"
    "class Helper extends Button:\n"
    "\tfunc v() -> int:\n"
    "\t\treturn 1\n"
)
TWOLINE_BTN = "class_name TwolineBtn\n\n\nextends Button\n\n\nfunc v() -> int:\n\treturn 1\n"
SAMELINE_NODE = "class_name SamelineNode extends Node\n\n\nfunc v() -> int:\n\treturn 1\n"
TWOLINE_NODE = "class_name TwolineNode\n\n\nextends Node\n\n\nfunc v() -> int:\n\treturn 1\n"


def test_sameline_extends_button_is_caught(tmp_path, capsys):
    p = _write(tmp_path, "sameline_btn.gd", SAMELINE_BTN)
    doc = _run_gate(capsys, p)
    assert doc["ok"] is False
    assert doc["summary"]["by_rule"] == {"core/extends-whitelist": 1}
    assert doc["failures"][0]["rule"] == "core/extends-whitelist"
    assert doc["failures"][0]["line"] == 1


def test_sameline_extends_control_is_caught(tmp_path, capsys):
    p = _write(tmp_path, "sameline_ctl.gd", SAMELINE_CTL)
    doc = _run_gate(capsys, p)
    assert doc["ok"] is False
    assert doc["summary"]["by_rule"] == {"core/extends-whitelist": 1}


def test_inner_class_extends_button_is_caught(tmp_path, capsys):
    p = _write(tmp_path, "inner_btn.gd", INNER_BTN)
    doc = _run_gate(capsys, p)
    assert doc["ok"] is False
    assert doc["summary"]["by_rule"] == {"core/extends-whitelist": 1}


def test_twoline_extends_button_control_unchanged(tmp_path, capsys):
    p = _write(tmp_path, "twoline_btn.gd", TWOLINE_BTN)
    doc = _run_gate(capsys, p)
    assert doc["ok"] is False
    assert doc["summary"]["by_rule"] == {"core/extends-whitelist": 1}


def test_sameline_extends_node_single_count(tmp_path, capsys):
    p = _write(tmp_path, "sameline_node.gd", SAMELINE_NODE)
    doc = _run_gate(capsys, p)
    assert doc["ok"] is False
    assert doc["summary"]["by_rule"] == {"core/extends-whitelist": 1}


def test_twoline_extends_node_engine_double_count_removed(tmp_path, capsys):
    p = _write(tmp_path, "twoline_node.gd", TWOLINE_NODE)
    doc = _run_gate(capsys, p)
    assert doc["ok"] is False
    assert doc["summary"]["by_rule"] == {"core/extends-whitelist": 1}


def test_non_extends_engine_reference_still_counted(tmp_path, capsys):
    p = _write(tmp_path, "typed_node.gd",
               "extends RefCounted\n\n\nvar peer: Node = null\n")
    doc = _run_gate(capsys, p)
    assert doc["summary"]["by_rule"] == {"no-engine-api": 1}


def test_whitelisted_extends_clean(tmp_path, capsys):
    p = _write(tmp_path, "clean.gd",
               "extends RefCounted\n\n\nfunc v() -> int:\n\treturn 1\n")
    doc = _run_gate(capsys, p)
    assert doc["ok"] is True
    assert doc["summary"]["by_rule"] == {}


def test_sameline_string_path_extends_caught(tmp_path, capsys):
    """同行字符串路径 extends（复核返工顺手项）：白名单无法核验路径指向，
    同行形态同样必须命中 extends-whitelist。"""
    p = _write(tmp_path, "sameline_str.gd",
               'class_name ByPath extends "res://scenes/thing.gd"\n')
    doc = _run_gate(capsys, p)
    assert doc["ok"] is False
    assert doc["summary"]["by_rule"] == {"core/extends-whitelist": 1}


def test_nested_class_extends_caught(tmp_path, capsys):
    """嵌套类 extends（复核返工顺手项）：两层嵌套同样由 extends-whitelist
    本体命中。"""
    p = _write(tmp_path, "nested.gd",
               "class_name Outer\n\n\n"
               "class Mid:\n"
               "\tclass Inner extends Node:\n"
               "\t\tfunc v() -> int:\n"
               "\t\t\treturn 1\n")
    doc = _run_gate(capsys, p)
    assert doc["ok"] is False
    assert doc["summary"]["by_rule"] == {"core/extends-whitelist": 1}
