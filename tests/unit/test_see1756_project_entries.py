"""SEE-1756 B3–B6：项目等价条目（.gqt-equivalents.json）。

钉死的语义：
- 登记后位点跳过执行并单列 equivalent_registered；未登记照跑（B3）；
- 字段统一与 schema 具名失败（缺必填/类别词表外/data_convention 无守护
  测试 → EquivalenceLedgerError，零位点执行）（B4）；
- 位点签名不符 site_not_found；scope_hash 变 function_changed（B5）；
- data_convention 守护测试缺失/红/拿不到判定表 → 登记不生效、位点照跑、
  报告具名（B6）。
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

import pytest

from godot_qa_toolkit.mutation import equivalent as EQ
from godot_qa_toolkit.mutation.equivalent import (
    EquivalenceLedgerError,
    load_project_ledger,
    query_file,
)
from godot_qa_toolkit.mutation.ops import _collect_mutations
from godot_qa_toolkit.mutation.scopemanifest import build_manifest

SRC = ("func add(a, b):\n"
       "\treturn a + b\n")


def _real_scope_hash() -> str:
    _, _, _tagged, scopes = build_manifest(SRC, "x.gd",
                                           _collect_mutations(SRC, "x.gd"))
    return scopes["func:add"]


def _proj(tmp_path, ledger=None):
    root = tmp_path / "proj"
    root.mkdir(parents=True, exist_ok=True)
    (root / "calc.gd").write_text(SRC)
    if ledger is not None:
        (root / EQ.PROJECT_LEDGER_NAME).write_text(
            json.dumps(ledger, ensure_ascii=False), encoding="utf-8")
    return root


def _run(root, verdict_table=None):
    _, _, tagged, scopes = build_manifest(SRC, "x.gd",
                                          _collect_mutations(SRC, "x.gd"))
    result = query_file(str(root), SRC, tagged, file_label="x.gd",
                        scopes=scopes, verdict_table=verdict_table)
    return tagged, result


def _entry(**overrides):
    match = {"file": "x.gd", "scope_id": "func:add",
             "scope_hash": _real_scope_hash(),
             "line": 2, "column": 11, "kind": "AOR", "operator": "+",
             "original": "+", "mutated": "-"}
    base = {"match": match, "category": "static_undecidable",
            "reason": "防御性空值检查在该程序里恒走不到",
            "premise": "b 恒非零；b 变零即失效",
            "guard_tests": [], "registered_by": "harti",
            "date": "2026-12-16", "review_status": "accepted"}
    base["match"].update(overrides.pop("match", {}))
    base.update(overrides)
    return {"schema": EQ.PROJECT_LEDGER_SCHEMA, "entries": [base]}


class TestProjectEntryLifecycle:
    def test_registered_site_is_matched_and_listed(self, tmp_path):
        root = _proj(tmp_path, _entry())
        tagged, result = _run(root)
        assert result.matches, "登记位点应命中账本"
        assert all(info["source"] == "project"
                   for info in result.matches.values())
        assert result.registered and not result.ineffective
        row = result.registered[0]
        for key in ("category", "reason", "premise", "guard_tests",
                    "registered_by", "date", "review_status"):
            assert key in row
        assert not EQ.disclose_summary(result).get("equivalent_ineffective")
        assert EQ.disclose_summary(result)["equivalent_registered"]

    def test_unregistered_sites_run_normal(self, tmp_path):
        root = _proj(tmp_path)
        tagged, result = _run(root)
        assert result.matches == {}
        assert result.registered == [] and result.ineffective == []


class TestSchemaFailLoud:
    def test_missing_required_field_named_error(self, tmp_path):
        bad = _entry()
        del bad["entries"][0]["reason"]
        root = _proj(tmp_path, bad)
        with pytest.raises(EquivalenceLedgerError) as ei:
            load_project_ledger(str(root))
        assert "reason" in str(ei.value)

    def test_category_out_of_vocabulary_named_error(self, tmp_path):
        bad = _entry(category="vibes")
        root = _proj(tmp_path, bad)
        with pytest.raises(EquivalenceLedgerError) as ei:
            load_project_ledger(str(root))
        assert "category" in str(ei.value)

    def test_data_convention_requires_guard_tests(self, tmp_path):
        bad = _entry(category="data_convention")
        root = _proj(tmp_path, bad)
        with pytest.raises(EquivalenceLedgerError) as ei:
            load_project_ledger(str(root))
        assert "guard_tests" in str(ei.value)

    def test_query_surfaces_ledger_error_zero_sites(self, tmp_path):
        bad = _entry()
        del bad["entries"][0]["match"]
        root = _proj(tmp_path, bad)
        # schema 不合法 → 具名 fail-loud（零位点执行；串行/父层入口转
        # run_error 中止，见 runner._core_prepare 的捕获）。
        with pytest.raises(EquivalenceLedgerError):
            load_project_ledger(str(root))  # 全文件校验（schema 全局）


class TestEffectiveness:
    def test_site_not_found_when_signature_moves(self, tmp_path):
        bad_match = _entry(match={"line": 2, "column": 99})
        root = _proj(tmp_path, bad_match)
        tagged, result = _run(root)
        assert result.matches == {}
        assert result.ineffective and \
            result.ineffective[0]["why"] == "site_not_found"

    def test_function_changed_when_scope_hash_drifts(self, tmp_path):
        root = _proj(tmp_path, _entry(match={"scope_hash": "drifted-hash"}))
        tagged, result = _run(root)
        assert result.matches == {}
        assert result.ineffective and \
            result.ineffective[0]["why"] == "function_changed"

    def test_site_runs_after_ineffective(self, tmp_path):
        """登记不生效 → 位点照跑（不在 matches = 不被 gate 排除）。"""
        root = _proj(tmp_path, _entry(match={"line": 2, "column": 99}))
        tagged, result = _run(root)
        assert all(m.stable_id not in result.matches for m in tagged)


class TestGuardVerdictsEndToEnd:
    """B6 守护判定的**真实路径**（HIGH-1 回归钉，R8）：经
    `_fresh_verdict_table` 消费真实 /7 归属图——红集 = 快照 `red_pairs`
    （map `test_verdicts` 派生），身份集 = `arms.gut_full.test_to_files`。
    不再喂自带 `{"…": "passed"}` 表（R6 首版读快照不存在的 passing/
    failing 键、判定表恒空，自带表钉恰是这条断路没被发现的原因）。

    守护路径写法归一：条目用项目内相对路径、身份是 `res://` 全路径，
    两种写法都必须命中。"""

    @staticmethod
    def _map_project(tmp_path, monkeypatch):
        monkeypatch.setenv("GQT_MUTATION_BASELINE_SOURCE", "map")
        root = _proj(tmp_path)
        (root / "tests").mkdir(exist_ok=True)
        (root / "tests" / "test_guard.gd").write_text(
            "extends RefCounted\n\nfunc t() -> void:\n\tpass\n")
        from attribution_fixtures import write_map
        green_id = "res://tests/test_guard.gd::test_guard_green"
        red_id = "res://tests/test_guard.gd::test_guard_red"
        write_map(root, {"calc.gd": [green_id, red_id]})
        return root, green_id, red_id

    @staticmethod
    def _inject_red(root, red_id):
        mp = root / ".qa-cache" / "attribution-map.json"
        doc = json.loads(mp.read_text(encoding="utf-8"))
        doc["test_verdicts"][red_id] = {"verdict": "red",
                                        "classification": "new"}
        mp.write_text(json.dumps(doc, ensure_ascii=False),
                      encoding="utf-8")

    def test_verdict_table_built_from_real_map(self, tmp_path, monkeypatch):
        """`_fresh_verdict_table` 直接钉：绿守护 = passed（身份在归属图）、
        红守护 = failed（快照 red_pairs）、缺失身份不在表。"""
        root, green_id, red_id = self._map_project(tmp_path, monkeypatch)
        self._inject_red(root, red_id)
        gv = EQ._fresh_verdict_table(str(root))
        assert gv is not None, "新鲜图在场时判定面不得为 None"
        assert gv.table["res://tests/test_guard.gd::test_guard_green"] == \
            "passed"
        assert gv.table["res://tests/test_guard.gd::test_guard_red"] == \
            "failed"
        assert any(k.endswith("test_guard.gd::test_guard_green")
                   for k in gv.identities)
        assert "res://tests/test_absent.gd::t_x" not in gv.identities

    def test_guard_red(self, tmp_path, monkeypatch):
        """守护在 map 红集 → guard_test_red（e2e：经 _fresh_verdict_table）。"""
        root, _g, red_id = self._map_project(tmp_path, monkeypatch)
        self._inject_red(root, red_id)
        e = _entry(category="data_convention",
                   guard_tests=["res://tests/test_guard.gd::test_guard_red"])
        (root / EQ.PROJECT_LEDGER_NAME).write_text(
            json.dumps(e, ensure_ascii=False), encoding="utf-8")
        tagged, result = _run(root)
        assert result.matches == {}
        assert result.ineffective[0]["why"] == "guard_test_red"

    def test_guard_green_is_effective_with_relative_path(self, tmp_path,
                                                         monkeypatch):
        """守护绿（身份在归属图、不在红集）→ 条目生效；条目用**相对路径**
        写法、身份是 res:// 全路径——归一后命中（写法不失配）。"""
        root, _g, _r = self._map_project(tmp_path, monkeypatch)
        e = _entry(category="data_convention",
                   guard_tests=["tests/test_guard.gd::test_guard_green"])
        (root / EQ.PROJECT_LEDGER_NAME).write_text(
            json.dumps(e, ensure_ascii=False), encoding="utf-8")
        tagged, result = _run(root)
        assert result.matches and not result.ineffective
        assert result.registered[0]["guard_tests"] == [
            "tests/test_guard.gd::test_guard_green"]

    def test_guard_missing(self, tmp_path, monkeypatch):
        """守护身份不在归属图 → guard_test_missing。"""
        root, _g, _r = self._map_project(tmp_path, monkeypatch)
        e = _entry(category="data_convention",
                   guard_tests=["tests/test_absent.gd::t_x"])
        (root / EQ.PROJECT_LEDGER_NAME).write_text(
            json.dumps(e, ensure_ascii=False), encoding="utf-8")
        tagged, result = _run(root)
        assert result.matches == {}
        assert result.ineffective[0]["why"] == "guard_test_missing"

    def test_guard_green_without_attribution_files_effective(
            self, tmp_path, monkeypatch):
        """MEDIUM-1（R9）：跑过且绿的守护测试但没有归属生产文件
        （test_to_files 缺席，只读数据表/断言约定的典型形态）——存在性
        以判定表 `test_verdicts` 全集为准，条目仍生效（不得误判
        guard_test_missing）。"""
        root, green_id, red_id = self._map_project(tmp_path, monkeypatch)
        # guard_green2 在 verdicts 里（跑过、绿）但不在 test_to_files
        green2 = "res://tests/test_guard.gd::test_guard_green2"
        mp = root / ".qa-cache" / "attribution-map.json"
        doc = json.loads(mp.read_text(encoding="utf-8"))
        doc["test_verdicts"][green2] = {"verdict": "green"}
        mp.write_text(json.dumps(doc, ensure_ascii=False),
                      encoding="utf-8")
        e = _entry(category="data_convention",
                   guard_tests=["tests/test_guard.gd::test_guard_green2"])
        (root / EQ.PROJECT_LEDGER_NAME).write_text(
            json.dumps(e, ensure_ascii=False), encoding="utf-8")
        tagged, result = _run(root)
        assert result.matches and not result.ineffective, \
            f"绿守护无归属文件不得误判缺失: {result.ineffective}"

    def test_guard_absent_everywhere_is_missing(self, tmp_path,
                                                monkeypatch):
        """MEDIUM-1 反例：身份在 test_verdicts 与 test_to_files 两边都不
        在 → 才判 guard_test_missing。"""
        root, _g, _r = self._map_project(tmp_path, monkeypatch)
        e = _entry(category="data_convention",
                   guard_tests=["tests/test_absent.gd::t_x"])
        (root / EQ.PROJECT_LEDGER_NAME).write_text(
            json.dumps(e, ensure_ascii=False), encoding="utf-8")
        tagged, result = _run(root)
        assert result.matches == {}
        assert result.ineffective[0]["why"] == "guard_test_missing"

    def test_stale_map_is_unverified(self, tmp_path, monkeypatch):
        """图不新鲜（tests_face 失配）→ 判定面 None → guard_test_unverified。"""
        root, _g, _r = self._map_project(tmp_path, monkeypatch)
        e = _entry(category="data_convention",
                   guard_tests=["tests/test_guard.gd::test_guard_green"])
        (root / EQ.PROJECT_LEDGER_NAME).write_text(
            json.dumps(e, ensure_ascii=False), encoding="utf-8")
        # 图建好后改测试脚本内容 → tests_face 失配 → 图不新鲜
        (root / "tests" / "test_guard.gd").write_text(
            "extends RefCounted\n\nfunc t() -> void:\n\treturn 1\n")
        tagged, result = _run(root)
        assert result.matches == {}
        assert result.ineffective[0]["why"] == "guard_test_unverified"

    def test_review_status_rejected_never_effective(self, tmp_path,
                                                    monkeypatch):
        """steer-4：rejected 条目一律不生效并具名（pending/accepted 生效）。"""
        root, _g, _r = self._map_project(tmp_path, monkeypatch)
        e = _entry(category="data_convention",
                   guard_tests=["tests/test_guard.gd::test_guard_green"],
                   review_status="rejected")
        (root / EQ.PROJECT_LEDGER_NAME).write_text(
            json.dumps(e, ensure_ascii=False), encoding="utf-8")
        tagged, result = _run(root)
        assert result.matches == {}
        assert result.ineffective[0]["why"] == "review_status_rejected"

    def test_review_status_pending_effective(self, tmp_path, monkeypatch):
        root, _g, _r = self._map_project(tmp_path, monkeypatch)
        e = _entry(category="data_convention",
                   guard_tests=["tests/test_guard.gd::test_guard_green"],
                   review_status="pending")
        (root / EQ.PROJECT_LEDGER_NAME).write_text(
            json.dumps(e, ensure_ascii=False), encoding="utf-8")
        tagged, result = _run(root)
        assert result.matches and not result.ineffective


def test_other_file_entries_not_reported_here(tmp_path):
    """契约 13：只评估 match.file 是本文件的条目——别的文件的条目不出现在
    本文件的报告里（site_not_found 也不出现）。"""
    e = _entry(match={"file": "other.gd"})
    root = _proj(tmp_path, e)
    tagged, result = _run(root)
    assert result.matches == {}
    assert result.registered == []
    assert result.ineffective == [], "别的文件的条目不得进本文件报告"
