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


def test_registration_stubs_carry_site_signature_and_scope_hash():
    """契约 13：报告为执行过的位点给出登记桩（位点签名 + scope_id +
    scope_hash，file 为项目内相对路径）——没有它就没人能写项目条目。"""
    from godot_qa_toolkit.mutation.planner import registration_stubs
    _, _, tagged, _scopes = build_manifest(
        SRC_ZERO, "proj/src/x.gd", _collect_mutations(SRC_ZERO, "x.gd"))
    scopes = {"func:f": "sha-1"}
    stubs = registration_stubs(tagged, scopes, "/p", "/p/src/x.gd")
    assert stubs and len(stubs) == len(tagged)
    st = stubs[0]
    for key in ("file", "scope_id", "scope_hash", "line", "column", "kind",
                "operator", "original", "mutated"):
        assert key in st, key
    assert st["file"] == "src/x.gd"
    assert st["scope_hash"] == scopes.get(st["scope_id"])


def test_dry_run_equivalent_sites_excluded_from_retry(monkeypatch):
    """契约 12：--dry-run 过等价账本——等价位点带着判定单列、不计入
    retry_estimate（M8 修复钉）。"""
    from godot_qa_toolkit.mutation.planner import dry_run_estimate
    _, _, tagged, scopes = build_manifest(SRC_ZERO, "x.gd",
                                          _collect_mutations(SRC_ZERO, "x.gd"))
    result = query_file("/p", SRC_ZERO, tagged, scopes=scopes)
    assert result.matches, "夹具应含系统条目命中的位点"
    est = dry_run_estimate(
        "x.gd", tagged, 50, True, len(tagged), "/p", None, None, None,
        False, "H", scopes, equivalent=result.matches)
    s = est["summary"]
    assert s["retry_estimate"] == len(tagged) - len(result.matches)
    # 等价位点带着判定单列（equivalent(system:条目)），其余位点 executed
    eq_decisions = {sid: v for sid, v in s["site_decisions"].items()
                    if v.startswith("equivalent(")}
    assert eq_decisions == {sid: f"equivalent(system:{info['id']})"
                            for sid, info in result.matches.items()}
    # R3 词表：执行位点保留更具体触发器（无差分清单时为 no_prior_manifest），
    # 等价判定单列不变
    assert all(v in ("executed", "new_site", "no_prior_manifest")
               for sid, v in s["site_decisions"].items()
               if sid not in eq_decisions)


class TestConstEmptyString:
    """R3 顺手项：`const K := ""` 静态确定为空串字面量值的标识符与
    `""` 同处理（EQ_EMPTY_STRING_ORDER）；非空 const / 可变 var /
    shadow 一律不认（保守不剪）。"""

    @staticmethod
    def _pruned_ids(src):
        _, _, tagged, scopes = build_manifest(
            src, "x.gd", _collect_mutations(src, "x.gd"))
        res = query_file("/p", src, tagged, scopes=scopes)
        kept = [m for m in tagged
                if m.kind == "ROR" and m.operator == "=="
                and m.mutated == "<="]
        pruned = [m.stable_id for m in kept
                  if m.stable_id in res.matches]
        return pruned, kept

    def test_const_empty_prunes_ordered_variant(self):
        src = ('const K := ""\n\n'
               "func f(x: String) -> bool:\n"
               "\tif x == K:\n"
               "\t\treturn true\n"
               "\tif K == x:\n"
               "\t\treturn false\n"
               "\treturn x != K\n")
        pruned, kept = self._pruned_ids(src)
        assert kept, "夹具应含 == → <= 位点"
        assert len(pruned) == len(kept), \
            f"const 空串标识符两侧都应剪 == → <=：pruned={pruned} kept={kept}"

    def test_nonempty_const_not_pruned(self):
        src = ('const K := "x"\n\n'
               "func f(v: String) -> bool:\n"
               "\tif v == K:\n"
               "\t\treturn true\n"
               "\treturn false\n")
        pruned, kept = self._pruned_ids(src)
        assert kept and not pruned, \
            f"非空 const 不得剪：pruned={pruned}"

    def test_mutable_var_not_pruned(self):
        src = ("func f(v: String) -> bool:\n"
               '\tvar K := ""\n'
               "\tif v == K:\n"
               "\t\treturn true\n"
               "\treturn false\n")
        pruned, kept = self._pruned_ids(src)
        assert kept and not pruned, \
            f"可变 var 不得按空串剪：pruned={pruned}"

    def test_shadowed_const_not_pruned(self):
        src = ('const K := ""\n\n'
               "func f(K: String, v: String) -> bool:\n"
               "\tif v == K:\n"
               "\t\treturn true\n"
               "\treturn false\n")
        pruned, kept = self._pruned_ids(src)
        assert kept and not pruned, \
            f"参数 shadow 后不得剪：pruned={pruned}"
