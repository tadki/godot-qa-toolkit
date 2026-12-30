"""SEE-1667 §SPEC-008（R-BUG-3）：killed 证书在真图身份形态下签发并随
复用记录带回。

- 真建图身份的脚本段是 res:// 全路径（`res://script::test_name`）——
  归属查询按 basename 索引反查两形态归一（`function_tests` 的 C3-R21
  D2 同型先例）；修前真图形态恒查空 → 证书恒不签发 → 差分复用静默
  失效（killed 全量重跑）。
- 复用条目重建的报告记录带回 killed_by（串行重建与 worker 注入两条
  路径同构）；worker 注入把复用 killed 证书并入 killed_by_certificates。
- 输出披露：本轮 killed 记录缺证书的条数以具名键披露（复用条数沿用
  resumed 键）。
"""


from __future__ import annotations

from godot_qa_toolkit.mutation.ops import Mutant
from godot_qa_toolkit.mutation.reporting import _mutant_record, \
    _mutation_report
from godot_qa_toolkit.mutation.runhelp import _rebuild_reused_records
from godot_qa_toolkit.mutation.truth_lines import RuntimeOwnership
from godot_qa_toolkit.mutation.identity import (CERT_SCHEMA,
                                                  killer_certificate)


def _ownership_fixture(tmp_path):
    (tmp_path / "tests").mkdir()
    script = tmp_path / "tests" / "test_calc.gd"
    script.write_text("extends GutTest\n\n\nfunc test_add() -> void:\n"
                      "\tassert_eq(1, 1)\n", encoding="utf-8")
    doc = {"arms": {"gut_full": {
        # 真建图身份形态（measurement/attribution._ATTRIBUTION_IDENTITY）
        "test_to_files": {"res://tests/test_calc.gd::test_add": []},
        "script_to_files": {},
    }}}
    return RuntimeOwnership(str(tmp_path), doc)


def test_owner_of_resolves_real_map_identity(tmp_path):
    owner = _ownership_fixture(tmp_path)
    assert owner.owner_of("test_add") == "res://tests/test_calc.gd"


def test_certificate_issued_for_real_map_identity(tmp_path):
    owner = _ownership_fixture(tmp_path)
    cert = killer_certificate({"test_add"}, owner, str(tmp_path))
    assert cert is not None
    assert cert[0]["test_name"] == "test_add"
    assert cert[0]["script_path"] == "res://tests/test_calc.gd"
    assert cert[0]["killer_sha1"] and cert[0]["deps_sha1"] and cert[0]["schema"] == CERT_SCHEMA  # SEE-1728 H 改钉（/4：DEF-4 组成变更）


def test_owner_of_basename_identity_unchanged(tmp_path):
    _ownership_fixture(tmp_path)
    doc2 = {"arms": {"gut_full": {
        "test_to_files": {"test_calc.gd::test_add": []},
        "script_to_files": {},
    }}}
    owner2 = RuntimeOwnership(str(tmp_path), doc2)
    assert owner2.owner_of("test_add") == "res://tests/test_calc.gd"


def test_owner_of_ambiguous_basename_conservative(tmp_path):
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "a").mkdir()
    (tmp_path / "tests" / "b").mkdir()
    (tmp_path / "tests" / "a" / "test_x.gd").write_text("extends GutTest\n",
                                                        encoding="utf-8")
    (tmp_path / "tests" / "b" / "test_x.gd").write_text("extends GutTest\n",
                                                        encoding="utf-8")
    doc = {"arms": {"gut_full": {
        "test_to_files": {"res://tests/a/test_x.gd::test_add": []},
        "script_to_files": {},
    }}}
    owner = RuntimeOwnership(str(tmp_path), doc)
    assert owner.owner_of("test_add") is None


def _mutant(site: int) -> Mutant:
    return Mutant(file="calc.gd", line=site, column=10, operator="AOR",
                  original="+", mutated="-", kind="AOR",
                  stable_id=f"calc.gd#func:add#{site}")


def test_reused_records_carry_certificate():
    m = _mutant(3)
    entry = {"verdict": "killed", "reason": "new failures",
             "killed_by": [{"test_name": "test_add"}]}
    results = _rebuild_reused_records({"calc.gd#func:add#3": entry}, [m],
                                      "func add():\n\tpass\n")
    assert results[0]["verdict"] == "killed"
    assert results[0]["killed_by"] == entry["killed_by"]


def test_reused_records_without_certificate_unchanged():
    m = _mutant(3)
    entry = {"verdict": "killed", "reason": "new failures"}
    results = _rebuild_reused_records({"calc.gd#func:add#3": entry}, [m],
                                      "func add():\n\tpass\n")
    assert "killed_by" not in results[0]


def test_worker_inject_reused_carries_certificate():
    from godot_qa_toolkit.mutation.executor import _inject_reused

    m = _mutant(3)
    entry = {"verdict": "killed", "reason": "new failures",
             "killed_by": [{"test_name": "test_add"}]}
    ctx = {"plan": type("P", (), {"reused": {"calc.gd#func:add#3": entry}})(),
           "mutants": [m], "src": "func add():\n\tpass\n"}
    r = {"summary": {"mutants": 0, "killed": 0, "survived": 0, "timeout": 0,  # pin: implementation-behavior: 带证书复用分支合成 summary 初始变异计数为 0 条
                     "run_errors": 0, "suspect": 0},
         "failures": []}
    _inject_reused(r, ctx)
    s = r["summary"]
    assert s["killed"] == 1
    assert s["resumed"] == 1
    certs = s.get("killed_by_certificates") or []
    assert certs and certs[0]["id"] == "calc.gd#func:add#3"
    assert certs[0]["killed_by"] == entry["killed_by"]
    assert r["failures"] == [], "killed reuse must not re-enter failures"


def test_worker_inject_reused_without_certificate_counts_omitted():
    """worker 注入通道的非零 omitted 样例：复用 killed 条目缺 killed_by
    证书时 killed_cert_omitted 计 1，且不进 killed_by_certificates。"""
    from godot_qa_toolkit.mutation.executor import _inject_reused

    m = _mutant(3)
    entry = {"verdict": "killed", "reason": "new failures"}
    ctx = {"plan": type("P", (), {"reused": {"calc.gd#func:add#3": entry}})(),
           "mutants": [m], "src": "func add():\n\tpass\n"}
    r = {"summary": {"mutants": 0, "killed": 0, "survived": 0, "timeout": 0,  # pin: implementation-behavior: 无证书计数省略分支合成结果计数全为 0 值
                     "run_errors": 0, "suspect": 0},
         "failures": []}
    _inject_reused(r, ctx)
    s = r["summary"]
    assert s["killed"] == 1
    assert s.get("killed_cert_omitted") == 1
    assert "killed_by_certificates" not in s
    assert r["failures"] == []


def test_killed_cert_omitted_disclosed_when_missing():
    m = _mutant(3)
    rec = _mutant_record(m, "killed", "new failures",
                         src="func add():\n\tpass\n")
    report = _mutation_report(
        "calc.gd", killed=1, survived=0, timeout_count=0, run_error_count=0,
        suspect_count=0, invalid_count=0, budget=5, results=[rec])
    assert report["summary"]["killed_cert_omitted"] == 1


def test_killed_cert_omitted_absent_when_all_certified():
    m = _mutant(3)
    rec = _mutant_record(m, "killed", "new failures",
                         src="func add():\n\tpass\n")
    rec["killed_by"] = [{"test_name": "test_add"}]
    report = _mutation_report(
        "calc.gd", killed=1, survived=0, timeout_count=0, run_error_count=0,
        suspect_count=0, invalid_count=0, budget=5, results=[rec])
    assert "killed_cert_omitted" not in report["summary"]
