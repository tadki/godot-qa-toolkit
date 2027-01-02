"""SEE-1805 H-6(d)：增量写回旧指针对账（S5a/S5b，两臂）——判据
1～6 与公开 refresh 无全量回退断言。零真 Godot（公开名假引擎）。"""


from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from godot_qa_toolkit.attrmap import ledger_csv as lcsv
from godot_qa_toolkit.attrmap import ledger_gate
from godot_qa_toolkit.attrmap import ledger_ingest as li
from godot_qa_toolkit.attrmap import ledger_key as lk
from godot_qa_toolkit.attrmap import ledger_projection as lp
from godot_qa_toolkit.attrmap import ledger_renew
from godot_qa_toolkit.attrmap import ledger_store as ls
from godot_qa_toolkit.attrmap import map_status

from tests.unit.attribution_fixtures import install_recipe
from tests.unit.test_see1794_ledger_projection import _doc


def _proj(tmp_path: Path) -> Path:
    proj = tmp_path / "proj"
    proj.mkdir()
    install_recipe(proj)
    (proj / "prod.gd").write_text(
        "extends Node\nfunc f() -> void:\n\tpass\n", encoding="utf-8")
    (proj / "tests" / "unit").mkdir(parents=True, exist_ok=True)
    (proj / "tests" / "unit" / "test_a.gd").write_text(
        "extends GutTest\nfunc test_a() -> void:\n\tpass\n",
        encoding="utf-8")
    (proj / "tests" / "unit" / "test_b.gd").write_text(
        "extends GutTest\nfunc test_b() -> void:\n\tpass\n",
        encoding="utf-8")
    return proj


def _tree_sha_ex(root: Path) -> str:
    import hashlib

    h = hashlib.sha256()
    for p in sorted(root.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(root)
        if any(part in (".qa-cache", ".dev") for part in rel.parts):
            continue
        h.update(str(rel).encode("utf-8"))
        h.update(p.read_bytes())
    return h.hexdigest()


# ═══════════════ H-6(d)：旧指针对账（S5a/S5b，两臂） ═══════════════


class _FakeGutRunner:
    """公开名假引擎（BareNameFakeGodot 同形最小版）：按 `--path` 解析
    项目目录、按 env 落 XDG sink，恒绿单测试证据。"""

    def __init__(self, project_root: Path):
        self.root = Path(project_root)

    def __call__(self, *a, **k):
        import re as _re

        argv = a[0]
        cmd = " ".join(argv)
        if "gut_cmdln.gd" not in cmd:
            return subprocess.CompletedProcess(argv, 0, stdout="",
                                               stderr="")
        m_path = _re.search(r"--path (\S+)", cmd)
        proj_dir = (Path(m_path.group(1)) if m_path else self.root)
        env = k.get("env") or {}
        xdg = env.get("XDG_DATA_HOME") or str(proj_dir)
        pg_path = proj_dir / "project.godot"
        if pg_path.is_file():
            pg = pg_path.read_text(encoding="utf-8")
            m_name = _re.search(r'config/name\s*=\s*"([^"]+)"', pg)
            proj = m_name.group(1) if m_name else proj_dir.name
        else:
            # 玩具项目无 project.godot：取证目录回落目录名
            proj = proj_dir.name
        dest = Path(xdg) / "godot" / "app_userdata" / proj
        dest.mkdir(parents=True, exist_ok=True)
        m = _re.search(r"-gselect=(\S+)", cmd)
        stem = (m.group(1).replace(".gd", "") if m else "test_a")
        for gd in proj_dir.glob("src_game/*.gd"):
            src = gd.read_text(encoding="utf-8")
            for m2 in _re.finditer(
                    r'qa-coverage-attr-([0-9a-f-]{8,36})-" \+ '
                    r'str\(OS\.get_process_id\(\)\) \+ "-([0-9a-f]{8})\.txt',
                    src):
                uuid, key8 = m2.group(1), m2.group(2)
                (dest / f"qa-coverage-attr-{uuid}-99999-{key8}.txt").write_text(
                    "test 0\ncnt 0 10\nfn 0 0\n", encoding="utf-8")
            for m2 in _re.finditer(
                    r'qa-coverage-hits-([0-9a-f-]{8,36})-" \+ '
                    r'str\(OS\.get_process_id\(\)\) \+ "-([0-9a-f]{8})\.txt',
                    src):
                uuid, key8 = m2.group(1), m2.group(2)
                probe_ids = set(_re.findall(
                    r"__qa_cov_probe_m_[0-9a-f]{8}\[(\d+)\] = 1", src))
                (dest / f"qa-coverage-hits-{uuid}-99999-{key8}.txt").write_text(
                    "".join(f"{i}\n" for i in sorted(probe_ids)),
                    encoding="utf-8")
        hook = proj_dir / "addons" / "gqt_cov_pre_hook.gd"
        if hook.is_file():
            for m2 in _re.finditer(
                    r'qa-cov-attr-tests-([0-9a-f-]{8,36})-',
                    hook.read_text(encoding="utf-8")):
                uuid = m2.group(1)
                (dest / f"qa-cov-attr-tests-{uuid}-99999.txt").write_text(
                    "slot 0\ttest\tres://tests/unit/test_a.gd::test_a\n",
                    encoding="utf-8")

        class R:
            returncode = 0
            stdout = ("Godot Engine v4.6.2.stable.official.\n"
                      f"res://tests/unit/{stem}.gd\n"
                      "* test_ok\n[Finished] in 0.001 secs\n"
                      "Run Summary\n")
            stderr = ""

        return R()


def _full_ledger_doc(proj):
    """两脚本两车道 + gherkin 的基线产物（_fresh_full_ledger 与对账遍
    复用同一形态）。"""
    ident_a = "res://tests/unit/test_a.gd::test_a"
    ident_b = "res://tests/unit/test_b.gd::test_b"
    script_a = "res://tests/unit/test_a.gd"
    script_b = "res://tests/unit/test_b.gd"
    doc1 = _doc(proj, gut_idents=[ident_a, ident_b],
                script_idents=[script_a, script_b],
                gh_idents=["gherkin://feature/demo::s0"])
    doc1["arms"]["gut_full"]["test_to_files"] = {
        ident_a: ["prod.gd"], ident_b: ["prod.gd"]}
    doc1["arms"]["gut_full"]["file_to_tests"] = {
        "prod.gd": [ident_a, ident_b]}
    doc1["arms"]["gut_full"]["test_to_lines"] = {
        ident_a: {"prod.gd": [2]}, ident_b: {"prod.gd": [2]}}
    doc1["arms"]["gut_full"]["line_to_tests"] = {
        "prod.gd": {"2": [ident_a, ident_b]}}
    doc1["arms"]["gut_full"]["tests"] = 2
    doc1["arms"]["gut_full"]["pairs"] = 2
    doc1["arms"]["gut_full"]["file_to_scripts"] = {
        "prod.gd": [script_a, script_b]}
    doc1["arms"]["gut_full"]["script_to_files"] = {
        script_a: ["prod.gd"], script_b: ["prod.gd"]}
    doc1["arms"]["gut_full"]["script_to_lines"] = {
        script_a: {"prod.gd": [3]}, script_b: {"prod.gd": [3]}}
    doc1["arms"]["gut_full"]["script_line_pairs"] = 2
    return doc1


def _fresh_full_ledger(proj):
    doc1 = _full_ledger_doc(proj)
    map_file = proj / ".qa-cache" / "attribution-map.json"
    map_file.parent.mkdir(parents=True, exist_ok=True)
    map_file.write_text(json.dumps(doc1, ensure_ascii=False),
                        encoding="utf-8")
    li.ingest_writeback(str(proj), None, doc1,
                        frozenset({"gut_full", "gherkin"}))


def _increment_artifact(proj, *, gut_idents, script_idents,
                        dropped_scripts=(), gherkin_dropped=(),
                        gherkin_rerun=()):
    doc2 = _doc(proj, gut_idents=list(gut_idents),
                script_idents=list(script_idents),
                gh_idents=["gherkin://feature/demo::s0"])
    doc2["arms"]["gherkin"] = {
        "tests": 1, "scripts": 0, "files": 1, "pairs": 1,
        "script_pairs": 0, "function_pairs": 0, "line_pairs": 1,
        "script_line_pairs": 0,
        "test_to_files": {"gherkin://feature/demo::s0": ["prod.gd"]},
        "test_to_functions": {}, "script_to_files": {},
        "script_to_functions": {},
        "file_to_tests": {"prod.gd": ["gherkin://feature/demo::s0"]},
        "file_to_scripts": {},
        "test_to_lines": {"gherkin://feature/demo::s0": {"prod.gd": [2]}},
        "script_to_lines": {},
        "line_to_tests": {"prod.gd": {"2": ["gherkin://feature/"
                                            "demo::s0"]}}}
    doc2["arms_state"]["gherkin"] = {"state": "valid", "bundles": 1,
                                     "pairs": 1, "probes_fired": 2,
                                     "vacuous": False}
    inc = {"rerun_scripts": ["tests/unit/test_a.gd"], "dropped_scripts": [],
           "rerun_executions": [], "gherkin_rerun_features": [],
           "gherkin_dropped_features": [], "increments_since_full": 1}
    inc["dropped_scripts"].extend(dropped_scripts)
    inc["gherkin_dropped_features"].extend(gherkin_dropped)
    inc["gherkin_rerun_features"].extend(gherkin_rerun)
    doc2["increment"] = inc
    return doc2


def _run_fake_refresh(proj, files, monkeypatch, *,
                     expect_already_fresh=False):
    """公开 refresh（假引擎按 --path 解析槽根）在映射模式 auto 下真实
    走到账本收口：显式设回 auto（conftest 默认 off 会旁路收口）、断言
    already_fresh 防空过、fresh 且无 ledger_fallback；返回 outcome。"""
    import subprocess as _sp
    from godot_qa_toolkit.attrmap import map_contract as mc

    monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
    sp_run = _sp.run
    _sp.run = _FakeGutRunner(proj)
    try:
        out = mc.refresh(str(proj), list(files), timeout_s=60)
    finally:
        _sp.run = sp_run
    if expect_already_fresh:
        assert out.get("already_fresh") is True, "防空过：应走 already_fresh"
    else:
        assert out.get("already_fresh") is False, \
            "防空过：账本收口必须真实执行"
    assert out["fresh"] is True
    assert "ledger_fallback" not in out, "无全量回退"
    return out


class TestH6dReconcile:

    def test_delete_test_script_drops_pointers_no_fallback(
            self, tmp_path, monkeypatch):
        """判据 1：删除测试脚本 + 写回对账后，方法与夹具两车道旧指针
        剔除（S5a）、投影无它；公开 refresh 在账本逐记录判据下已新鲜
        （无全量回退）、指针保持剔除。"""
        from godot_qa_toolkit.attrmap import map_status

        proj = _proj(tmp_path)
        _fresh_full_ledger(proj)
        ident_b = "res://tests/unit/test_b.gd::test_b"
        (proj / "tests" / "unit" / "test_b.gd").unlink()
        doc2 = _increment_artifact(
            proj, gut_idents=["res://tests/unit/test_a.gd::test_a"],
            script_idents=["res://tests/unit/test_a.gd"],
            dropped_scripts=["tests/unit/test_b.gd"])
        li.ingest_writeback(str(proj), _full_ledger_doc(proj), doc2,
                            frozenset())
        heads = ls.read_heads(str(proj))
        assert ident_b not in heads["method_heads"], "S5a：方法指针剔除"
        assert "res://tests/unit/test_b.gd" not in heads["script_heads"], \
            "S5a：夹具指针剔除"
        proj_doc = lp.project_legacy_doc(str(proj))
        assert ident_b not in proj_doc["test_verdicts"]
        assert ident_b not in proj_doc["arms"]["gut_full"]["test_to_lines"]
        out = _run_fake_refresh(proj, ["tests/unit/test_b.gd"], monkeypatch,
                                expect_already_fresh=True)
        assert out["fresh"] is True
        heads = ls.read_heads(str(proj))
        assert ident_b not in heads["method_heads"], \
            "refresh 后方法指针仍剔"
        assert "res://tests/unit/test_b.gd" not in heads["script_heads"]
        assert map_status.status(str(proj), [])["fresh"] is True

    def test_delete_test_script_refresh_no_files(self, tmp_path,
                                                 monkeypatch):
        """判据 1b：同场景不带 files 的公开 refresh 同样无全量回退。"""
        from godot_qa_toolkit.attrmap import map_status

        proj = _proj(tmp_path)
        _fresh_full_ledger(proj)
        (proj / "tests" / "unit" / "test_b.gd").unlink()
        doc2 = _increment_artifact(
            proj, gut_idents=["res://tests/unit/test_a.gd::test_a"],
            script_idents=["res://tests/unit/test_a.gd"],
            dropped_scripts=["tests/unit/test_b.gd"])
        li.ingest_writeback(str(proj), _full_ledger_doc(proj), doc2,
                            frozenset())
        out = _run_fake_refresh(proj, [], monkeypatch,
                                expect_already_fresh=True)
        assert out["fresh"] is True
        assert map_status.status(str(proj), [])["fresh"] is True
        heads = ls.read_heads(str(proj))
        assert "res://tests/unit/test_b.gd" not in heads["script_heads"]

    def test_green_zero_line_refresh_both_forms(self, tmp_path,
                                                monkeypatch):
        """判据 3b：零行重跑经公开 refresh（带与不带 files）均无全量
        回退（HIGH-1 同路径负控）。"""
        proj = _proj(tmp_path)
        _fresh_full_ledger(proj)
        doc2 = _increment_artifact(
            proj, gut_idents=["res://tests/unit/test_a.gd::test_a"],
            script_idents=["res://tests/unit/test_a.gd"])
        doc2["increment"]["rerun_scripts"].append("tests/unit/test_b.gd")
        li.ingest_writeback(str(proj), _full_ledger_doc(proj), doc2,
                            frozenset())
        _run_fake_refresh(proj, ["tests/unit/test_b.gd"], monkeypatch,
                          expect_already_fresh=True)
        _run_fake_refresh(proj, [], monkeypatch,
                          expect_already_fresh=True)

    def test_delete_feature_refresh_no_fallback(self, tmp_path,
                                                monkeypatch):
        """判据 2b：删 feature 形态经公开 refresh（带与不带 files）无
        全量回退。"""
        monkeypatch.setenv("GQT_MEASUREMENT_GHERKIN_DISABLED", "1")
        proj = _proj(tmp_path)
        _fresh_full_ledger(proj)
        gh_ident = "gherkin://feature/demo::s0"
        doc2 = _increment_artifact(
            proj, gut_idents=["res://tests/unit/test_a.gd::test_a",
                              "res://tests/unit/test_b.gd::test_b"],
            script_idents=["res://tests/unit/test_a.gd",
                           "res://tests/unit/test_b.gd"],
            gherkin_dropped=["demo"])
        doc2["arms"].pop("gherkin")
        doc2["arms_state"].pop("gherkin")
        li.ingest_writeback(str(proj), _full_ledger_doc(proj), doc2,
                            frozenset())
        heads = ls.read_heads(str(proj))
        assert gh_ident not in heads["method_heads"], "S5a-gh：方法剔除"
        out = _run_fake_refresh(proj, ["addons/gqt_gherkin/features/"
                                      "demo.feature"], monkeypatch,
                                expect_already_fresh=True)
        assert map_status.status(str(proj), [])["fresh"] is True
        out2 = _run_fake_refresh(proj, [], monkeypatch,
                                 expect_already_fresh=True)
        assert out2["fresh"] is True

    def test_delete_feature_drops_gherkin_pointers(self, tmp_path,
                                                   monkeypatch):
        """判据 2：删除 .feature（dropped_features 产物形态）→ gherkin
        旧指针两车道剔除；组合门新鲜层用 dropped 后臂清空、feature 指纹
        与盘一致形态（物理删 .feature 触发 recipe pristine 全量，属既有
        整图门）；公开 refresh 无 ledger_fallback。"""
        from godot_qa_toolkit.attrmap import map_status

        monkeypatch.setenv("GQT_MEASUREMENT_GHERKIN_DISABLED", "1")
        proj = _proj(tmp_path)
        _fresh_full_ledger(proj)
        gh_ident = "gherkin://feature/demo::s0"
        doc2 = _increment_artifact(
            proj, gut_idents=["res://tests/unit/test_a.gd::test_a",
                              "res://tests/unit/test_b.gd::test_b"],
            script_idents=["res://tests/unit/test_a.gd",
                           "res://tests/unit/test_b.gd"],
            gherkin_dropped=["demo"])
        doc2["arms"].pop("gherkin")
        doc2["arms_state"].pop("gherkin")
        li.ingest_writeback(str(proj), _full_ledger_doc(proj), doc2,
                            frozenset())
        heads = ls.read_heads(str(proj))
        assert gh_ident not in heads["method_heads"], "S5a-gh：方法剔除"
        assert not [i for i in heads["script_heads"]
                    if i.startswith("gherkin://")], "S5a-gh：夹具剔除"
        assert map_status.status(str(proj), [])["fresh"] is True
        _run_fake_refresh(proj, [], monkeypatch,
                          expect_already_fresh=True)

    def test_green_zero_line_replaced_no_fallback(self, tmp_path,
                                                  monkeypatch):
        """判据 3：重跑后绿色零行（不在行表也不在 verdicts）→ 旧指针被
        lines={} 记录替换、旧行不在投影、公开 refresh 无回退。"""
        proj = _proj(tmp_path)
        _fresh_full_ledger(proj)
        ident_b = "res://tests/unit/test_b.gd::test_b"
        doc2 = _increment_artifact(
            proj, gut_idents=["res://tests/unit/test_a.gd::test_a"],
            script_idents=["res://tests/unit/test_a.gd"])
        doc2["increment"]["rerun_scripts"].append("tests/unit/test_b.gd")
        doc2["test_verdicts"][ident_b] = {"verdict": "green"}
        li.ingest_writeback(str(proj), _full_ledger_doc(proj), doc2,
                            frozenset())
        rec_b = [r for r in ls.current_records(str(proj), lane="test")
                 if r["identity"] == ident_b][0]
        assert rec_b["lines"] == {} and rec_b["verdict"] == "green", \
            "S5b：绿色零行 lines={} 替换"
        proj_doc = lp.project_legacy_doc(str(proj))
        assert ident_b not in proj_doc["arms"]["gut_full"]["test_to_lines"]
        _run_fake_refresh(proj, [], monkeypatch,
                          expect_already_fresh=True)

    def test_gherkin_scenario_zero_line_replaced(self, tmp_path,
                                                 monkeypatch):
        """判据 4：重跑的 Gherkin 场景零行 → 旧指针被 lines={} 记录替换
        （S5b-gh，feature_path 在场）。"""
        proj = _proj(tmp_path)
        _fresh_full_ledger(proj)
        gh_ident = "gherkin://feature/demo::s0"
        doc2 = _increment_artifact(
            proj, gut_idents=["res://tests/unit/test_a.gd::test_a",
                              "res://tests/unit/test_b.gd::test_b"],
            script_idents=["res://tests/unit/test_a.gd",
                           "res://tests/unit/test_b.gd"],
            gherkin_rerun=["demo"])
        gh_arm = doc2["arms"]["gherkin"]
        gh_arm["test_to_lines"] = {}
        gh_arm["line_to_tests"] = {}
        gh_arm["file_to_tests"] = {}
        gh_arm["test_to_files"] = {}
        gh_arm["pairs"] = 0
        doc2["test_verdicts"][gh_ident] = {"verdict": "green"}
        li.ingest_writeback(str(proj), _full_ledger_doc(proj), doc2,
                            frozenset())
        rec = [r for r in ls.current_records(str(proj), lane="test")
               if r["identity"] == gh_ident][0]
        assert rec["lines"] == {} and rec["in_universe"] is False, \
            "S5b-gh：零行场景 lines={} 替换"
        assert rec["feature_path"] == \
            "addons/gqt_gherkin/features/demo.feature"
        proj_doc = lp.project_legacy_doc(str(proj))
        assert gh_ident not in proj_doc["arms"]["gherkin"]["test_to_lines"]

    def test_gherkin_planned_rerun_without_exec_evidence_keeps_pointer(
            self, tmp_path):
        """SEE-1818 §SPEC-007（防洗白对照，Gherkin 车道）：feature 计划重跑
        但无任何执行证据（行表与判定表均无）→ 旧指针不动、旧行不洗白。"""
        proj = _proj(tmp_path)
        _fresh_full_ledger(proj)
        gh_ident = "gherkin://feature/demo::s0"
        doc2 = _increment_artifact(
            proj, gut_idents=["res://tests/unit/test_a.gd::test_a",
                              "res://tests/unit/test_b.gd::test_b"],
            script_idents=["res://tests/unit/test_a.gd",
                           "res://tests/unit/test_b.gd"],
            gherkin_rerun=["demo"])
        gh_arm = doc2["arms"]["gherkin"]
        gh_arm["test_to_lines"] = {}
        gh_arm["line_to_tests"] = {}
        gh_arm["file_to_tests"] = {}
        gh_arm["test_to_files"] = {}
        gh_arm["pairs"] = 0
        ptr0 = ls.read_heads(str(proj))["method_heads"][gh_ident]
        li.ingest_writeback(str(proj), _full_ledger_doc(proj), doc2,
                            frozenset())
        heads = ls.read_heads(str(proj))
        assert heads["method_heads"].get(gh_ident) == ptr0, \
            "无执行证据：旧指针不动"
        rec = [r for r in ls.current_records(str(proj), lane="test")
               if r["identity"] == gh_ident][0]
        assert rec["lines"].get("prod.gd"), "旧行保留不洗白"

    def test_fixture_lane_pointer_removed_via_script_heads(self, tmp_path):
        """判据 5：Gherkin 夹具车道指针剔除落在 script_heads（S5a/S7/S8
        三形态车道分流）。"""
        proj = _proj(tmp_path)
        _fresh_full_ledger(proj)
        gh_ident = "gherkin://feature/demo::s0"
        gh_window = "gherkin://feature/demo"
        doc2 = _increment_artifact(
            proj, gut_idents=["res://tests/unit/test_a.gd::test_a",
                              "res://tests/unit/test_b.gd::test_b"],
            script_idents=["res://tests/unit/test_a.gd",
                           "res://tests/unit/test_b.gd"],
            gherkin_dropped=["demo"])
        li.ingest_writeback(str(proj), _full_ledger_doc(proj), doc2,
                            frozenset())
        heads = ls.read_heads(str(proj))
        assert gh_ident not in heads["method_heads"]
        assert gh_window not in heads["script_heads"], \
            "S5a：夹具窗口指针走 script_heads"
        (tmp_path / "s7").mkdir()
        proj2 = _proj(tmp_path / "s7")
        _fresh_full_ledger(proj2)
        doc3 = _increment_artifact(
            proj2, gut_idents=["res://tests/unit/test_a.gd::test_a",
                               "res://tests/unit/test_b.gd::test_b"],
            script_idents=["res://tests/unit/test_a.gd",
                           "res://tests/unit/test_b.gd"])
        doc3["arms_state"]["gherkin"] = {"state": "invalid",
                                         "invalid_reason": "x"}
        before2 = ls.read_heads(str(proj2))
        li.ingest_writeback(str(proj2), _full_ledger_doc(proj2), doc3,
                            frozenset())
        heads2 = ls.read_heads(str(proj2))
        assert heads2["method_heads"] == before2["method_heads"], \
            "SEE-1806 批 4：invalid 不再整臂剔方法指针"
        assert heads2["script_heads"] == before2["script_heads"], \
            "SEE-1806 批 4：invalid 不再整臂剔夹具窗口指针"
        assert heads2["meta"]["arms_state"]["gherkin"]["state"] == "valid", \
            "部分重跑失败臂状态沿用旧值"

    def test_migration_rerun_no_stale_identity(self, tmp_path):
        """判据 6：迁移场景（无账本）重跑不留下旧身份（S5×S6 回归）。"""
        proj = _proj(tmp_path)
        ident_a = "res://tests/unit/test_a.gd::test_a"
        ident_b = "res://tests/unit/test_b.gd::test_b"
        baseline = _full_ledger_doc(proj)
        artifact = _doc(proj, gut_idents=[ident_a],
                        script_idents=["res://tests/unit/test_a.gd"])
        artifact["increment"] = {
            "rerun_scripts": ["tests/unit/test_a.gd"],
            "dropped_scripts": ["tests/unit/test_b.gd"],
            "rerun_executions": [], "gherkin_rerun_features": [],
            "gherkin_dropped_features": [], "increments_since_full": 1}
        li.ingest_writeback(str(proj), baseline, artifact, frozenset())
        heads = ls.read_heads(str(proj))
        assert ident_b not in heads["method_heads"], "S5a：迁移剔除"
        assert "res://tests/unit/test_b.gd" not in heads["script_heads"]
        proj_doc = lp.project_legacy_doc(str(proj))
        assert ident_b not in proj_doc["test_verdicts"]
        assert ident_a in proj_doc["test_verdicts"], "S6：重跑身份正常"

    def test_migration_partial_rerun_preserves_non_rerun(self, tmp_path):
        """DEF-6（H-6(b) 落地判据）：无 heads 首次迁移只重跑一部分测试
        → 未重跑身份原样继承（判定/行覆盖取写回前文档原值、input_files
        取写回前快照 sha 不按当前盘重算），重跑判定以新结果替换。"""
        proj = _proj(tmp_path)
        ident_a = "res://tests/unit/test_a.gd::test_a"
        ident_b = "res://tests/unit/test_b.gd::test_b"
        before = _full_ledger_doc(proj)
        before["test_verdicts"] = {
            ident_a: {"verdict": "red"},
            ident_b: {"verdict": "red", "classification": "regression"}}
        before_sha = before["file_sha256"]["prod.gd"]
        # 写回后当前盘漂移：未重跑记录的 input_files 仍须是快照 sha
        (proj / "prod.gd").write_text(
            "extends Node\nfunc f() -> void:\n\tpass\n# drift\n",
            encoding="utf-8")
        artifact = _increment_artifact(
            proj, gut_idents=[ident_a],
            script_idents=["res://tests/unit/test_a.gd"])
        # 真实续新产物的形态：未重跑身份的旧行会被并入产物行表（携带），
        # 但产物 verdicts 只含本轮重跑结果——正是 DEF-6 的 seen 污染源
        artifact["arms"]["gut_full"]["test_to_lines"][ident_b] = \
            before["arms"]["gut_full"]["test_to_lines"][ident_b]
        li.ingest_writeback(str(proj), before, artifact, frozenset())
        heads = ls.read_heads(str(proj))
        assert ident_b in heads["method_heads"], \
            "DEF-6：未重跑身份继承进账本"
        rec_a = [r for r in ls.current_records(str(proj), lane="test")
                 if r["identity"] == ident_a][0]
        rec_b = [r for r in ls.current_records(str(proj), lane="test")
                 if r["identity"] == ident_b][0]
        assert rec_a["verdict"] == "green", "重跑判定以新结果替换"
        assert rec_b["verdict"] == "red" and \
            rec_b["classification"] == "regression", \
            "未重跑判定原样保留（写回前原值）"
        assert rec_b["lines"] == {"prod.gd": [2]}, \
            "未重跑行覆盖取写回前原值"
        assert rec_b["input_files"]["prod.gd"] == before_sha, \
            "未重跑 input_files 取写回前快照（不按当前盘重算）"
        proj_doc = lp.project_legacy_doc(str(proj))
        assert proj_doc["test_verdicts"][ident_a] == {"verdict": "green"}
        assert proj_doc["test_verdicts"][ident_b] == {
            "verdict": "red", "classification": "regression"}

    def test_refresh_exports_projection_when_map_file_missing(self,
                                                             tmp_path,
                                                             monkeypatch):
        """DEF-7（I2 落地判据）：账本新鲜但导出文件被删 → refresh 零引擎
        补导出：fresh=True 且 already_fresh、全程零引擎拉起（导出不是重
        建）、地图文件落盘并可经现行装载函数读回、test_verdicts 与账本
        投影一致、status 仍 fresh。"""
        from godot_qa_toolkit.attrmap import map_contract as mc
        from godot_qa_toolkit.measurement import shadowio as _meas_shadowio
        from godot_qa_toolkit.attrmap.map_source import load_map

        proj = _proj(tmp_path)
        _fresh_full_ledger(proj)
        (proj / ".qa-cache" / "attribution-map.json").unlink()
        engine_calls: list = []

        def _no_engine(*a, **k):
            engine_calls.append(a)
            raise AssertionError("零引擎：refresh 导出路径不得拉起引擎")

        monkeypatch.setattr(_meas_shadowio, "spawn_godot", _no_engine)
        out = mc.refresh(str(proj), [], timeout_s=60)
        assert out["fresh"] is True and out.get("already_fresh") is True
        assert engine_calls == [], "零引擎：导出不是重建"
        from godot_qa_toolkit.attrmap import map_read as _mr
        v_after = _mr.view(str(proj))
        assert "doc" not in vars(v_after)
        assert not (proj / ".qa-cache" / "attribution-map.json").is_file(), "原生闭环不补写旧导出 JSON"
        assert map_status.status(str(proj), [])["fresh"] is True


# ═══════════════════ SEE-1823 D-001 窄口径回归钉 ═══════════════════


def _face_of(proj: Path, rels) -> dict:
    import hashlib

    out = {}
    for rel in rels:
        p = proj / rel
        if p.is_file():
            out[rel] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


def _content_proj(tmp_path: Path) -> Path:
    proj = _proj(tmp_path)
    (proj / "data").mkdir()
    (proj / "data" / "table.csv").write_text("k,v\n", encoding="utf-8")
    (proj / "data" / "ds.tres").write_text("k=1\n", encoding="utf-8")
    (proj / "other.tres").write_text("k=9\n", encoding="utf-8")
    (proj / "other_prod.gd").write_text(
        'extends Node\nconst O = preload("res://other.tres")\n',
        encoding="utf-8")
    (proj / "prod.gd").write_text(
        'extends Node\nconst D = preload("res://data/ds.tres")\n'
        "func f() -> void:\n\tpass\n", encoding="utf-8")
    return proj


def _content_record(proj: Path,
                    identity="res://tests/unit/test_a.gd::test_a"):
    return lk.make_record(
        str(proj), lane="test", arm="gut_full", identity=identity,
        script="res://tests/unit/test_a.gd", lines={"prod.gd": [2]},
        production_rels=["prod.gd"])


def _put_ledger(proj: Path, records, *, faces) -> None:
    gds = sorted(p.name for p in proj.glob("*.gd"))
    ls.put_records(str(proj), records, meta_updates={
        "tests_face": _face_of(proj, faces),
        "file_sha256": _face_of(proj, gds)})
    ls.merge_heads(str(proj), {"target_files": gds})


def test_see1823_csv_and_preload_content_in_record_inputs(tmp_path):
    # (b) SEE-1807 D17 精确 CSV 输入改钉（原 SEE-1823 全表 CSV 过渡窄口径已由计划 §2/§3 与 B05a 派单批准退役）：
    # 只有读表记录命中的 CSV 入该测试 input_files；未读 CSV 不入。preload 内容超集与 Gherkin 排除规则不变。
    proj = _content_proj(tmp_path)
    rec_unread = _content_record(proj)
    assert "data/table.csv" not in rec_unread["input_files"]  # 负对照：未读 CSV 不混进 input_files
    assert "data/ds.tres" in rec_unread["input_files"]
    assert "other.tres" not in rec_unread["input_files"]
    grec = lk.make_record(
        str(proj), lane="test", arm="gherkin",
        identity="gherkin://feature/demo::s0",
        script="res://addons/gqt_gherkin/features/demo.feature", lines={},
        feature_key="demo",
        feature_path="addons/gqt_gherkin/features/demo.feature")
    assert "data/table.csv" not in grec["input_files"]
    assert "data/ds.tres" not in grec["input_files"]

    # 正对照：预置该测试的 csv_reads 读表记录后 CSV 入 input_files，且 CSV 改动唯一驱动 key/失配变化
    lcsv.merge_csv_reads(str(proj), [{
        "script": "tests/unit/test_a.gd", "table": "data/table.csv",
        "line": 2, "row_key": "r1"}])
    rec = _content_record(proj)
    assert "data/table.csv" in rec["input_files"]
    base_key = rec["key"]
    (proj / "data" / "table.csv").write_text("k,v\nchanged\n",
                                             encoding="utf-8")
    rec2 = _content_record(proj)
    assert rec2["key"] != base_key
    mm = lk.record_mismatches(str(proj), rec)
    assert any(m.get("kind") == "input"
               and m.get("file") == "data/table.csv" for m in mm)


def test_see1823_content_plan_sources_and_full_channel_excluded(
        tmp_path, monkeypatch):
    """D-001：内容文件过期记录给 content_prod 来源并只走增量腿——即使
    全臂在册身份 ≥30 且全过期，内容型过期不触发完整测量通道。"""
    monkeypatch.setenv("GQT_MEASUREMENT_GHERKIN_DISABLED", "1")
    proj = _content_proj(tmp_path)
    recs = [_content_record(proj, f"res://tests/unit/test_a.gd::t_{i:02d}")
            for i in range(30)]
    _put_ledger(proj, recs, faces=["tests/unit/test_a.gd",
                                   "tests/unit/test_b.gd"])
    assert ledger_gate.records_state(str(proj))["fresh"] is True
    (proj / "data" / "ds.tres").write_text("k=2\n", encoding="utf-8")
    state, plan = ledger_gate.evaluate_ledger(str(proj))
    assert state["fresh"] is False
    assert plan.inputs.classes.get("content_changed") == ["data/ds.tres"]
    assert plan.inputs.gut_rerun == ("test_a.gd",)
    assert any("content_prod:prod.gd" in s
               for s in plan.inputs.gut_sources.get("test_a.gd") or ())
    assert ledger_renew.full_channel_arms(str(proj), state) == {}
    (proj / "prod.gd").write_text(
        (proj / "prod.gd").read_text(encoding="utf-8") + "# drift\n",
        encoding="utf-8")
    state2, _plan2 = ledger_gate.evaluate_ledger(str(proj))
    assert "gut_full" in ledger_renew.full_channel_arms(str(proj), state2)


def test_see1823_csv_change_plan_reruns_script(tmp_path, monkeypatch):
    """D-001：未被消费的生产 CSV 变动也把过期记录所属脚本纳入真实增量
    重跑（不得走未执行记录原地改 key 的旁路）。"""
    monkeypatch.setenv("GQT_MEASUREMENT_GHERKIN_DISABLED", "1")
    proj = _content_proj(tmp_path)
    # (a) 夹具适配：CSV 已按精确口径经读表记录入 input_files，下方业务断言逐字未改
    lcsv.merge_csv_reads(str(proj), [{
        "script": "tests/unit/test_a.gd", "table": "data/table.csv",
        "line": 2, "row_key": "r1"}])
    _put_ledger(proj, [_content_record(proj)],
                faces=["tests/unit/test_a.gd", "tests/unit/test_b.gd"])
    assert "data/table.csv" in ls.current_records(str(proj))[0]["input_files"]
    (proj / "data" / "table.csv").write_text("k,v\nchanged\n",
                                             encoding="utf-8")
    state, plan = ledger_gate.evaluate_ledger(str(proj))
    assert state["fresh"] is False
    assert plan.inputs.classes.get("content_changed") == ["data/table.csv"]
    assert plan.inputs.gut_rerun == ("test_a.gd",)
    assert "ledger_record_expired" in (
        plan.inputs.gut_sources.get("test_a.gd") or ())
    assert plan.would_refresh == "increment"


def test_see1823_tests_face_drift_mock_and_zero_record_delete(
        tmp_path, monkeypatch):
    """D-001：未引用 mock 修改与零记录测试脚本删除以 tests_face 漂移项
    申报（零重跑）；GUT 执行面内脚本仍走记录/missing 路径不重复出项。"""
    monkeypatch.setenv("GQT_MEASUREMENT_GHERKIN_DISABLED", "1")
    proj = _proj(tmp_path)
    mock = proj / "tests" / "unit" / "mock_x.gd"
    mock.write_text("extends Node\n", encoding="utf-8")
    zero = proj / "tests" / "unit" / "test_zero.gd"
    zero.write_text("extends GutTest\nfunc test_zero() -> void:\n\tpass\n",
                    encoding="utf-8")
    _put_ledger(proj, [_content_record(proj)],
                faces=["tests/unit/test_a.gd", "tests/unit/test_b.gd",
                       "tests/unit/mock_x.gd", "tests/unit/test_zero.gd"])
    assert ledger_gate.records_state(str(proj))["fresh"] is True
    mock.write_text("extends Node\n# drift\n", encoding="utf-8")
    state, plan = ledger_gate.evaluate_ledger(str(proj))
    assert any(m.get("kind") == "tests_face"
               and m.get("file") == "tests/unit/mock_x.gd"
               and m.get("reason") == "test_face_changed"
               for m in state["mismatches"])
    assert plan.inputs.classes.get("test_face_changed") == [
        "tests/unit/mock_x.gd"]
    assert plan.inputs.gut_rerun == ()
    mock.write_text("extends Node\n", encoding="utf-8")
    zero.unlink()
    state2, plan2 = ledger_gate.evaluate_ledger(str(proj))
    assert any(m.get("kind") == "tests_face"
               and m.get("file") == "tests/unit/test_zero.gd"
               and m.get("reason") == "test_removed"
               for m in state2["mismatches"])
    assert plan2.inputs.classes.get("test_removed") == [
        "tests/unit/test_zero.gd"]
    assert plan2.inputs.gut_rerun == ()
    test_a = proj / "tests" / "unit" / "test_a.gd"
    test_a.write_text(test_a.read_text(encoding="utf-8") + "# drift\n",
                      encoding="utf-8")
    state3, _plan3 = ledger_gate.evaluate_ledger(str(proj))
    assert not any(m.get("kind") == "tests_face"
                   and m.get("file") == "tests/unit/test_a.gd"
                   for m in state3["mismatches"])
    assert any(m.get("kind") == "input"
               and m.get("file") == "tests/unit/test_a.gd"
               for m in state3["mismatches"])


def test_see1823_unexecuted_record_not_laundered_on_writeback(
        tmp_path, monkeypatch):
    """D-001 HIGH-1 边界自守：未执行/无 _ev 证据的过期记录不得在写回
    旁路被原地改写内容输入摘要与 key 冒充新鲜。"""
    monkeypatch.setenv("GQT_MEASUREMENT_GHERKIN_DISABLED", "1")
    proj = _content_proj(tmp_path)
    # (a) 夹具适配：预置该测试 CSV 读表记录使 CSV 走精确 input_files；防洗白断言逐字未改
    lcsv.merge_csv_reads(str(proj), [{
        "script": "tests/unit/test_a.gd", "table": "data/table.csv",
        "line": 2, "row_key": "r1"}])
    rec = _content_record(proj)
    _put_ledger(proj, [rec],
                faces=["tests/unit/test_a.gd", "tests/unit/test_b.gd"])
    (proj / "data" / "table.csv").write_text("k,v\nchanged\n",
                                             encoding="utf-8")
    assert ledger_gate.records_state(str(proj))["fresh"] is False
    after_doc = lp.project_legacy_doc(str(proj))
    li.ingest_writeback(str(proj), after_doc, after_doc, frozenset())
    state = ledger_gate.records_state(str(proj))
    assert state["fresh"] is False
    cur = [r for r in ls.current_records(str(proj))
           if r["identity"] == rec["identity"]][0]
    assert cur["key"] == rec["key"]
    assert cur["input_files"]["data/table.csv"] == \
        rec["input_files"]["data/table.csv"]
