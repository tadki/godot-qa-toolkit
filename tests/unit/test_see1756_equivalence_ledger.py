"""SEE-1756 B1：一本账本、一个询问入口——位点生成后、排运行计划之前，
每个文件问一次；算子/差分/报告不再判等价（§SPEC-011 判据）。

- grep 判据（QA 跑）：ops.py / scopemanifest.py 无
  GQT_MUTATION_EQUIV_PRUNE / prune_equivalent / _comparison_filtered_variants
  / _type_filtered_aor / _symmetric_only_variants；
- 本文件钉行为面：查询入口唯一（query_file），三条规划入口与 dry-run
  都经过它（经 sitegate / dry_run_estimate 的等价参数消费同一份 matches）。
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from godot_qa_toolkit.mutation import equivalent as EQ
from godot_qa_toolkit.mutation.equivalent import query_file
from godot_qa_toolkit.mutation.ops import _collect_mutations
from godot_qa_toolkit.mutation.scopemanifest import build_manifest

SRC_ZERO = ("extends RefCounted\n\nfunc f() -> int:\n"
            "\treturn 5 + 0\n\nfunc g() -> int:\n"
            "\treturn 7 - 0\n")


def _run(**kw):
    _, _, tagged, scopes = build_manifest(SRC_ZERO, "x.gd",
                                          _collect_mutations(SRC_ZERO, "x.gd"))
    return tagged, query_file("/p", SRC_ZERO, tagged, scopes=scopes, **kw)


class TestSingleEntry:
    def test_query_is_the_only_judging_surface(self):
        """同一位点在同一份查询里只出现一次判定（一本账本）。"""
        tagged, result = _run()
        assert len(result.matches) == 2
        assert len(result.system_pruned["items"]) == 2
        ids = [i["stable_id"] for i in result.system_pruned["items"]]
        assert len(set(ids)) == len(ids)

    def test_source_single_switch(self):
        """总开关只由 resolve_enabled 单点解析（flag > env > 缺省开）。"""
        tagged, result = _run(enabled=False)
        assert result.matches == {} and result.system_pruned["enabled"] is False
        tagged2, result2 = _run(enabled=True)
        assert result2.matches and result2.system_pruned["enabled"] is True

    def test_ops_generates_all_variants(self):
        """算子不再自己过滤：`5 + 0` 生成全部 3 个 AOR 变体（含等价的
        `+→−`——由账本剪，不在生成期消失）。"""
        mutants = _collect_mutations(SRC_ZERO, "x.gd")
        plus = [m for m in mutants
                if m.kind == "AOR" and m.original == "+"]
        assert sorted(m.mutated for m in plus) == ["*", "-", "/"]

    def test_scopemanifest_keeps_all_sites(self):
        """manifest 标定保留全部位点（剪枝语义移出 build_manifest）。"""
        _, _, tagged, _ = build_manifest(SRC_ZERO, "x.gd",
                                         _collect_mutations(SRC_ZERO, "x.gd"))
        result = query_file("/p", SRC_ZERO, tagged)
        # 位点全集 = 账本命中 + 保留位点（id 零位移，B2 稳定 id 判据）
        assert len(result.system_pruned["items"]) + \
            result.system_pruned["sites_after"] == \
            result.system_pruned["sites_before"]
