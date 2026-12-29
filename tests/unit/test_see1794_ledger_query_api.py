"""SEE-1805 §SPEC-007/008：`line_to_features` 显标过期与签名钉、
`select_tests` R5 四场景与 I-A/I-B 不变量（自 test_see1794_ledger_read_api.py
拆出，L3 ≤800 收敛）。

只用公开名打桩（E4a）；零真 Godot。
"""

from __future__ import annotations

import inspect
import json
from pathlib import Path

import pytest

from godot_qa_toolkit.attrmap import ledger_ingest as li
from godot_qa_toolkit.attrmap import ledger_key as lk
from godot_qa_toolkit.attrmap import ledger_query as lq
from godot_qa_toolkit.attrmap import ledger_store as ls
from godot_qa_toolkit.attrmap import map_contract as mc
from godot_qa_toolkit.attrmap import map_read
from godot_qa_toolkit.attrmap import map_status
from godot_qa_toolkit.attrmap import map_view
from godot_qa_toolkit.map_errors import MapContractError

from tests.unit.test_see1794_ledger_read_api import (
    HELPER_GD, IDENT, SCRIPT, _build_ledger, _fresh_doc, _proj, _sha,
    _tests_face_of, _write_map,
)

# ═══════════════ §SPEC-007：line_to_features ═══════════════


class TestSpec007LineToFeatures:

    def _gproj(self, tmp_path: Path) -> Path:
        proj = _proj(tmp_path)
        doc = _fresh_doc(proj)
        _write_map(proj, doc)
        li.ingest_writeback(str(proj), None, doc,
                            frozenset({"gut_full"}))
        gh_ident = "gherkin://feature/demo::s0"
        gh = lk.make_record(
            str(proj), lane="test", arm="gherkin", identity=gh_ident,
            script="res://addons/gqt_gherkin/features/demo.feature",
            lines={"prod.gd": [2]}, production_rels=["prod.gd"],
            feature_key="demo",
            feature_path="addons/gqt_gherkin/features/demo.feature")
        ls.put_records(str(proj), [gh])
        return proj

    def test_line_to_features_fresh_and_expired_marks(self, tmp_path):
        """按行返回测试与 feature；改 .feature 后**主列表保留全部命中**
        （H-4/D11「保留同时显式标出」）且 expired_features/gherkin_stale
        与失配明细精确。"""
        proj = self._gproj(tmp_path)
        out = lq.line_to_features(str(proj), "prod.gd", 2)
        assert out["tests"] == ["gherkin://feature/demo::s0", IDENT], \
            out["tests"]
        assert out["features"] == ["demo"]
        assert out["stale"] is False and out["gherkin_stale"] is False
        assert out["expired_tests"] == [] and \
            out["expired_features"] == []
        feat = (proj / "addons" / "gqt_gherkin" / "features"
                / "demo.feature")
        feat.write_text(feat.read_text(encoding="utf-8") + "# drift\n",
                        encoding="utf-8")
        out2 = lq.line_to_features(str(proj), "prod.gd", 2)
        assert out2["tests"] == ["gherkin://feature/demo::s0", IDENT], \
            "H-4：过期项保留在主列表"
        assert out2["features"] == ["demo"], "H-4：feature 主列表保留"
        assert out2["gherkin_stale"] is True and out2["stale"] is True
        assert out2["expired_tests"] == ["gherkin://feature/demo::s0"]
        assert out2["expired_features"] == ["demo"]
        assert any(m.get("file") == "addons/gqt_gherkin/features/"
                   "demo.feature" for m in out2["details"])

    def test_line_to_features_script_windows_lane(self, tmp_path):
        """夹具窗口单列：script_windows / expired_script_windows 与方法
        行事实分开报；过期窗口保留主列表（H-4）。"""
        proj = self._gproj(tmp_path)
        out = lq.line_to_features(str(proj), "prod.gd", 3)
        assert out["script_windows"] == [SCRIPT]
        assert out["expired_script_windows"] == []
        (proj / "tests" / "unit" / "test_a.gd").write_text(
            "extends GutTest\nfunc test_a() -> void:\n\tpass\n# d\n",
            encoding="utf-8")
        out2 = lq.line_to_features(str(proj), "prod.gd", 3)
        assert out2["script_windows"] == [SCRIPT], "H-4：主列表保留"
        assert out2["expired_script_windows"] == [SCRIPT]
        assert out2["stale"] is True

    def test_line_to_features_no_ledger_map_missing_no_legacy_read(
            self, tmp_path):
        """B02（D18 去旧图回退，P2）：无 heads 不读旧图，返回空集 + stale=True
        + details.kind=map_missing；预置账本后按账本行返回（正/负对照）。"""
        proj = _proj(tmp_path)
        doc = _fresh_doc(proj)
        _write_map(proj, doc)
        out = lq.line_to_features(str(proj), "prod.gd", 2)
        assert out["tests"] == [] and out["features"] == []
        assert out["script_windows"] == [] and out["expired_tests"] == []
        assert out["stale"] is True and out["gherkin_stale"] is False
        assert out["details"] == [{"identity": None, "kind": "map_missing",
                                   "file": None, "reason": "map_missing"}]
        doc2 = _fresh_doc(proj)
        doc2["arms"]["gut_full"]["test_to_lines"][IDENT]["prod.gd"] = [2, 7]
        _write_map(proj, doc2)
        assert lq.line_to_features(str(proj), "prod.gd", 2) == out, \
            "无账本时改写旧图内容不影响查询结果（不回读旧图）"
        li.ingest_writeback(str(proj), None, doc, frozenset({"gut_full"}))
        fresh_out = lq.line_to_features(str(proj), "prod.gd", 2)
        assert fresh_out["tests"] == [IDENT] and fresh_out["stale"] is False

    def test_view_line_to_features_delegate_and_signatures_pinned(
            self, tmp_path):
        """MapView.line_to_features 委托可用；view/status/refresh/
        MapView.__init__ 与旧 4 方法签名零变。"""
        proj = self._gproj(tmp_path)
        v = map_read.view(str(proj))
        out = v.line_to_features("prod.gd", 2)
        assert out["features"] == ["demo"]
        assert out["tests"] == ["gherkin://feature/demo::s0", IDENT]
        # 签名钉：旧入口与旧 4 方法签名零变（参数名与次序逐一比对）
        def _params(fn):
            return list(inspect.signature(fn).parameters)

        assert _params(map_read.view) == ["project_root"]
        assert _params(map_status.status) == ["project_root", "files"]
        assert _params(mc.refresh) == ["project_root", "files",
                                       "timeout_s", "renew_budget_s",
                                       "shard_width", "gherkin_shards"]
        assert _params(map_view.MapView.__init__) == \
            ["self", "project_root", "doc", "map_path"]
        assert _params(map_view.MapView.tests_for) == ["self", "rel"]
        assert _params(map_view.MapView.executable_reds) == ["self"]
        assert _params(map_view.MapView.gherkin_gate) == ["self", "rel"]
        assert _params(map_view.MapView.projection_inputs) == \
            ["self", "rel"]
        assert inspect.signature(map_read.view).return_annotation \
            == "MapView"

    # ─────────── 返修必补测试（H-2/M-3，公开名） ───────────

    def test_gherkin_incremental_writeback_feature_path(self, tmp_path):
        """H-2：Gherkin 子集增量（full_arms={"gut_full"} + rerun demo）
        不抛 MapContractError，重写记录 feature_path 正确。"""
        proj = self._gproj(tmp_path)
        doc = _fresh_doc(proj)
        doc["arms"]["gherkin"] = {
            "tests": 1, "scripts": 0, "files": 1, "pairs": 1,
            "script_pairs": 0, "function_pairs": 0, "line_pairs": 1,
            "script_line_pairs": 0,
            "test_to_files": {"gherkin://feature/demo::s0": ["prod.gd"]},
            "test_to_functions": {}, "script_to_files": {},
            "script_to_functions": {},
            "file_to_tests": {"prod.gd": ["gherkin://feature/demo::s0"]},
            "file_to_scripts": {},
            "test_to_lines": {"gherkin://feature/demo::s0":
                              {"prod.gd": [2]}},
            "script_to_lines": {}, "line_to_tests": {"prod.gd":
                                                     {"2":
                                                      ["gherkin://feature/"
                                                       "demo::s0"]}}}
        doc["arms_state"]["gherkin"] = {"state": "valid", "bundles": 1,
                                        "pairs": 1, "probes_fired": 2,
                                        "vacuous": False}
        doc["increment"] = {"gherkin_rerun_features": ["demo"],
                            "gherkin_dropped_features": [],
                            "rerun_scripts": [], "dropped_scripts": [],
                            "rerun_executions": [],
                            "increments_since_full": 1}
        li.ingest_writeback(str(proj), doc, doc,
                            frozenset({"gut_full"}))
        rec = [r for r in ls.current_records(str(proj), lane="test")
               if r["identity"] == "gherkin://feature/demo::s0"][0]
        assert rec["feature_path"] == \
            "addons/gqt_gherkin/features/demo.feature"
        assert rec["feature_key"] == "demo"

    def test_gherkin_invalid_state_keeps_old_pointers(self, tmp_path):
        """SEE-1806 批 4：gherkin state=invalid（部分重跑失败）→ 该臂
        跳过：旧指针保留、臂状态沿用旧值（无旧值则移除），不整臂剔。"""
        proj = self._gproj(tmp_path)
        assert "gherkin://feature/demo::s0" in \
            ls.read_heads(str(proj))["method_heads"]
        doc = _fresh_doc(proj)
        doc["arms_state"]["gherkin"] = {"state": "invalid",
                                        "invalid_reason": "x"}
        li.ingest_writeback(str(proj), doc, doc,
                            frozenset({"gut_full"}))
        heads = ls.read_heads(str(proj))
        assert "gherkin://feature/demo::s0" in heads["method_heads"]
        assert (heads.get("meta") or {}).get(
            "arms_state", {}).get("gherkin") is None

    def test_line_to_features_arg_normalization(self, tmp_path):
        """M-3：rel 归一（res://、仓内绝对路径）；仓外绝对路径与非法
        line（0/负数/布尔/非整数）具名 ValueError。"""
        proj = self._gproj(tmp_path)
        a = lq.line_to_features(str(proj), "res://prod.gd", 2)
        b = lq.line_to_features(str(proj), str(proj / "prod.gd"), 2)
        c = lq.line_to_features(str(proj), "prod.gd", 2)
        assert a["tests"] == b["tests"] == c["tests"]
        with pytest.raises(ValueError):
            lq.line_to_features(str(proj), str(tmp_path / "outside.gd"), 2)
        for bad in (0, -1, True, "2", 2.0):
            with pytest.raises(ValueError):
                lq.line_to_features(str(proj), "prod.gd", bad)


# ═══════════════ §SPEC-008：select_tests ═══════════════


class TestSpec008SelectInterface:

    def _sproj(self, tmp_path: Path) -> Path:
        """test_a（有记录、覆盖 prod.gd、引 helper）、test_b（声明依赖）、
        test_c（仅静态引用 prod.gd）。"""
        proj = _proj(tmp_path)
        (proj / "tests" / "unit" / "test_b.gd").write_text(
            "extends GutTest\nfunc test_b() -> void:\n\tpass\n",
            encoding="utf-8")
        (proj / "tests" / "unit" / "test_c.gd").write_text(
            'extends GutTest\nconst P = load("res://prod.gd")\n'
            "func test_c() -> void:\n\tpass\n", encoding="utf-8")
        (proj / "tests" / "declared_dep.txt").write_text("seed\n",
                                                         encoding="utf-8")
        doc = _fresh_doc(proj)
        _build_ledger(proj, doc)
        ls.save_decl_deps(str(proj), {
            "res://tests/unit/test_b.gd": ["tests/declared_dep.txt"]})
        return proj

    def test_three_sources_union_only_grows(self, tmp_path):
        """① 三轨来源与并集只增不减：record/declared/static 各自命中且
        关闭开关只减不增。"""
        proj = self._sproj(tmp_path)
        (proj / "prod.gd").write_text(
            "extends Node\nfunc f() -> void:\n\tprint(2)\n",
            encoding="utf-8")
        (proj / "tests" / "declared_dep.txt").write_text("drift\n",
                                                         encoding="utf-8")
        out = lq.select_tests(str(proj), changed_files=["prod.gd",
                                                        "tests/declared_dep.txt"])
        assert set(out) == {"scripts", "expired_unfilled", "sources"}
        assert set(out["sources"]) == set(out["scripts"])
        assert all(out["sources"][s] for s in out["sources"])
        assert "res://tests/unit/test_a.gd" in out["scripts"]
        assert out["sources"]["res://tests/unit/test_a.gd"] == ["record"]
        assert "res://tests/unit/test_c.gd" in out["scripts"]
        assert out["sources"]["res://tests/unit/test_c.gd"] == ["static"]
        assert "res://tests/unit/test_b.gd" in out["scripts"]
        assert "declared" in out["sources"]["res://tests/unit/test_b.gd"]
        smaller = lq.select_tests(str(proj), include_declared=False,
                                  include_static=False)
        assert set(smaller["scripts"]) <= set(out["scripts"]), "只增不减"

    def test_r5_test_script_change_and_new_script(self, tmp_path):
        """② R5：测试脚本改动入 scripts 且记录入 expired_unfilled；新增
        测试脚本入 scripts（无记录不进 expired_unfilled）。"""
        proj = self._sproj(tmp_path)
        (proj / "tests" / "unit" / "test_a.gd").write_text(
            "extends GutTest\nfunc test_a() -> void:\n\tpass\n# d\n",
            encoding="utf-8")
        out = lq.select_tests(str(proj))
        assert "res://tests/unit/test_a.gd" in out["scripts"]
        idents = {i for i in out["expired_unfilled"]
                  if i.startswith("res://tests/unit/test_a.gd")}
        assert idents, "改动脚本的过期记录在 expired_unfilled"
        assert "record" in out["sources"]["res://tests/unit/test_a.gd"]
        (proj / "tests" / "unit" / "test_new.gd").write_text(
            "extends GutTest\nfunc test_new() -> void:\n\tpass\n",
            encoding="utf-8")
        out2 = lq.select_tests(str(proj),
                               changed_files=["tests/unit/test_new.gd"])
        assert "res://tests/unit/test_new.gd" in out2["scripts"]
        assert not any(i.startswith("res://tests/unit/test_new.gd")
                       for i in out2["expired_unfilled"])

    def test_r5_feature_change_and_helper_asset(self, tmp_path):
        """② R5：.feature 改动（res:// 入 scripts、Gherkin 记录入
        expired_unfilled）；helper 链引用资源改（测试入 scripts 且记录
        入 expired_unfilled）。"""
        proj = self._sproj(tmp_path)
        gh_ident = "gherkin://feature/demo::s0"
        gh = lk.make_record(
            str(proj), lane="test", arm="gherkin", identity=gh_ident,
            script="res://addons/gqt_gherkin/features/demo.feature",
            lines={"prod.gd": [2]}, production_rels=["prod.gd"],
            feature_key="demo",
            feature_path="addons/gqt_gherkin/features/demo.feature")
        ls.put_records(str(proj), [gh])
        feat = (proj / "addons" / "gqt_gherkin" / "features"
                / "demo.feature")
        feat.write_text(feat.read_text(encoding="utf-8") + "# d\n",
                        encoding="utf-8")
        out = lq.select_tests(str(proj))
        assert "res://addons/gqt_gherkin/features/demo.feature" in \
            out["scripts"]
        assert gh_ident in out["expired_unfilled"]

        # helper 链资源改动
        helper = proj / "tests" / "unit" / "helper_0.gd"
        helper.write_text(HELPER_GD + "\n# d\n", encoding="utf-8")
        out2 = lq.select_tests(str(proj))
        assert "res://tests/unit/test_a.gd" in out2["scripts"]
        assert any(i.startswith("res://tests/unit/test_a.gd::")
                   for i in out2["expired_unfilled"])

    def test_r5_invariants_ia_ib(self, tmp_path):
        """③ I-A：expired_unfilled 每条记录的脚本都在 scripts；I-B：因
        本次变更文件失配的记录集 == expired_unfilled。"""
        proj = self._sproj(tmp_path)
        (proj / "tests" / "unit" / "helper_0.gd").write_text(
            HELPER_GD + "\n# drift\n", encoding="utf-8")
        changed = {"tests/unit/helper_0.gd"}
        out = lq.select_tests(str(proj),
                              changed_files=sorted(changed))
        scripts = set(out["scripts"])
        for ident in out["expired_unfilled"]:
            sc = ident.partition("::")[0]
            if sc.startswith("gherkin://"):
                continue
            assert sc in scripts, (ident, scripts)
        # I-B：逐条独立核因变更失配的记录
        recs = ls.current_records(str(proj))
        expect = set()
        for r in recs:
            mm = lk.record_mismatches(str(proj), r)
            if any(m.get("file") in changed for m in mm):
                expect.add(r["identity"])
        assert set(out["expired_unfilled"]) == expect, (
            out["expired_unfilled"], expect)

    def test_writeback_convergence_clears_expired(self, tmp_path):
        """④ 写回补跑后同参再查 expired_unfilled 清对应项。"""
        proj = self._sproj(tmp_path)
        (proj / "tests" / "unit" / "helper_0.gd").write_text(
            HELPER_GD + "\n# drift\n", encoding="utf-8")
        changed = ["tests/unit/helper_0.gd"]
        out = lq.select_tests(str(proj), changed_files=changed)
        assert out["expired_unfilled"]
        renewed = lk.make_record(
            str(proj), lane="test", arm="gut_full", identity=IDENT,
            script=SCRIPT, lines={"prod.gd": [2]},
            production_rels=["prod.gd"])
        window = lk.make_record(
            str(proj), lane="script", arm="gut_full", identity=SCRIPT,
            script=SCRIPT, lines={"prod.gd": [3]},
            production_rels=["prod.gd"])
        ls.put_records(str(proj), [renewed, window])
        out2 = lq.select_tests(str(proj), changed_files=changed)
        assert not any(i.startswith("res://tests/unit/test_a.gd")
                       for i in out2["expired_unfilled"])

    def test_s1_select_shared_sha_cache(self, tmp_path, monkeypatch):
        """⑤ S1：一次 select_tests 求值内唯一文件 sha 至多 1 次。"""
        from godot_qa_toolkit import digest

        proj = self._sproj(tmp_path)
        (proj / "tests" / "unit" / "helper_0.gd").write_text(
            HELPER_GD + "\n# drift\n", encoding="utf-8")
        calls: list[str] = []
        real = digest.sha256_file

        def _counting(path):
            calls.append(str(path))
            return real(path)

        monkeypatch.setattr(digest, "sha256_file", _counting)
        lq.select_tests(str(proj))
        per: dict = {}
        for c in calls:
            per[c] = per.get(c, 0) + 1
        assert per and max(per.values()) <= 1, per

    # ─────────── 返修必补测试（H-3，公开名） ───────────

    def test_select_tests_no_ledger_static_track(self, tmp_path):
        """H-3：无账本项目 select_tests(changed_files=…) 不 NameError，
        三键正常且静态消费者入选。"""
        proj = _proj(tmp_path)
        (proj / "tests" / "unit" / "test_c.gd").write_text(
            'extends GutTest\nconst P = load("res://prod.gd")\n'
            "func test_c() -> void:\n\tpass\n", encoding="utf-8")
        assert ls.read_heads(str(proj)) is None
        out = lq.select_tests(str(proj), changed_files=["prod.gd"])
        assert set(out) == {"scripts", "expired_unfilled", "sources"}
        assert "res://tests/unit/test_c.gd" in out["scripts"]
        assert out["sources"]["res://tests/unit/test_c.gd"] == ["static"]
        assert out["expired_unfilled"] == []
