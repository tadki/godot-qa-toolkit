"""SEE-1645 C3-R21：QA 退回两条 LOW 的常驻回归。

- LOW ①：`measure scope` 对不存在的项目根具名失败（§SPEC-031——缺
  目录不是「未配置走默认」，不得 ok=true + defaults_used）。
- LOW ②：`status` 因素标签与载荷一致——生产内容改动的漂移只出一条
  content: 因素（载荷 changed:<file>），不再重复出标签语义相悖的
  new_production: 因素（同函数在 content 探针内已被调用一次）。
"""


from __future__ import annotations

import io
import json
from contextlib import redirect_stdout
from pathlib import Path

import pytest


# ───────────────────────────── LOW ① ─────────────────────────────
def test_measure_scope_missing_root_named_failure(tmp_path, capsys):
    """不存在的项目根 → 具名 JSON（ok=false、error 含 not found）、
    exit 1；不得 ok=true + defaults_used。"""
    from godot_qa_toolkit.cli import build_parser

    missing = tmp_path / "no-such-project"
    args = build_parser().parse_args(
        ["measure", "scope", "--project-root", str(missing)])
    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = args.func(args)
    assert rc == 1
    payload = json.loads(buf.getvalue())
    assert payload.get("ok") is False
    summary = payload.get("summary") or {}
    assert "not found" in str(summary.get("error")), summary
    assert summary.get("defaults_used") is not True


# ───────────────────────────── LOW ② ─────────────────────────────
def test_status_production_content_factor_label_matches_payload(
        tmp_path):
    """生产内容改动：唯一漂移因素标签为 content:（载荷 changed:<file>
    语义一致）；不再重复出现标签相悖的 new_production: 因素。"""
    from tests.support import ledger_seed as seed

    proj = seed.make_project(tmp_path, "factor_label", files={
        "prod.gd": "extends Node\nfunc f():\n\treturn 1\n",
        "tests/unit/test_a.gd": seed.gut_src(["t1"]),
    }, features=())
    rec = seed.make_rec(str(proj), "res://tests/unit/test_a.gd::t1",
                        "res://tests/unit/test_a.gd", {"prod.gd": [2]})
    seed.seed_ledger(proj, [rec])
    (proj / "prod.gd").write_text("extends Node\nfunc f():\n\treturn 2\n")
    from godot_qa_toolkit.attrmap.map_status import status
    st = status(str(proj), [])
    # B08-3a (b)：标签与载荷 reason 一致（每条 factor 含对应 mismatch 的
    # reason 与文件段，不混贴相悖标签）。
    assert st["fresh"] is False and st["mismatches"] and st["factors"]
    for f in st["factors"]:
        assert any(m["reason"] in f for m in st["mismatches"]), f
    assert not any("new_production" in f for f in st["factors"])
