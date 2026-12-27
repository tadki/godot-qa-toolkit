"""measure map-update 入口测试共享 helper（自 test_c3r19_map_contract_
fixes_see1645 迁出，S4：测试模块不得互相 import）。"""


from __future__ import annotations


from godot_qa_toolkit import cli_preflight

import io
import json
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path


def _run_cli(argv: list) -> tuple:
    from godot_qa_toolkit import cli as cli_mod

    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        rc = cli_mod.main(argv)
    return rc, out.getvalue(), err.getvalue()


def _bypass_entry_helpers(monkeypatch, proj: Path) -> None:
    """入口 helper 单元替换：项目根解析与 godot-bin 注入与本测无关
    （聚焦 map-update 处理函数契约：导入面 / mode / 具名出口）。"""
    import godot_qa_toolkit.cli as cli_mod

    def fake_root(tool, args, *, target=None):
        args.project_root = str(proj)
        return None

    monkeypatch.setattr(cli_preflight, "_resolve_project_root_or_contract",
                        fake_root)
    monkeypatch.setattr(cli_preflight, "_apply_godot_bin_or_contract",
                        lambda tool, args: None)
