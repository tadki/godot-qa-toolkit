"""SEE-1805 §SPEC-006/007/008：组合读门（R2 六面并集 + R3 真实 refresh
阶梯恢复 + S1 读路径计数）、`line_to_features` 显标过期与签名钉、
`select_tests` R5 四场景与 I-A/I-B 不变量。

共用判据分项：本文件拆 TestSpec006ReadGate / TestSpec007LineToFeatures /
TestSpec008SelectInterface 三类，分项命令按类 node id 核对
N006+N007+N008 == N_read_api_file 且各类 ≥3。只用公开名打桩（E4a）；
R3 全链路经公开执行器桩驱动真实 `refresh` 阶梯；零真 Godot。"""


from __future__ import annotations

import hashlib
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

from tests.unit.attribution_fixtures import (
    install_recipe,
    pristine_recipe_hash,
    report_recipe_hash,
)


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


HELPER_GD = "extends Node\nfunc assist() -> void:\n\tpass\n"
TSCN = '[gd_scene format=3]\n[node name="R" type="Node"]\n'


def _proj(tmp_path: Path, *, helpers: int = 1) -> Path:
    proj = tmp_path / "proj"
    proj.mkdir()
    install_recipe(proj)
    (proj / "prod.gd").write_text("extends Node\nfunc f() -> void:\n\tpass\n",
                                  encoding="utf-8")
    unit = proj / "tests" / "unit"
    unit.mkdir(parents=True, exist_ok=True)
    lines = ["extends GutTest"]
    for i in range(helpers):
        lines.append(f'const H{i} = preload("res://tests/unit/'
                     f'helper_{i}.gd")')
    lines += ["func test_a() -> void:", "\tpass", ""]
    (unit / "test_a.gd").write_text("\n".join(lines), encoding="utf-8")
    for i in range(helpers):
        (unit / f"helper_{i}.gd").write_text(HELPER_GD, encoding="utf-8")
    return proj


def _feature_sha_of(proj: Path) -> dict:
    feats = proj / "addons" / "gqt_gherkin" / "features"
    if not feats.is_dir():
        return {}
    return {p.stem.replace("-", "_"): _sha(p)
            for p in sorted(feats.glob("*.feature"))}


def _tests_face_of(proj: Path) -> dict:
    tests_root = proj / "tests"
    return {str(p.relative_to(proj)): _sha(p)
            for p in sorted(tests_root.rglob("*.gd"))}


def _arm(ident: str, t2l: dict, s2l: dict) -> dict:
    test_to_files = {i: sorted(d) for i, d in t2l.items()}
    script_to_files = {i: sorted(d) for i, d in s2l.items()}
    file_to_tests: dict = {}
    file_to_scripts: dict = {}
    line_to_tests: dict = {}
    for i, d in t2l.items():
        for rel, ls_ in d.items():
            file_to_tests.setdefault(rel, []).append(i)
            for ln in ls_:
                line_to_tests.setdefault(rel, {}).setdefault(
                    str(ln), []).append(i)
    for i, d in s2l.items():
        for rel in d:
            file_to_scripts.setdefault(rel, []).append(i)
    test_to_functions = {i: ["func_f"] for i in t2l}
    return {
        "tests": len(test_to_files), "scripts": len(script_to_files),
        "files": len(file_to_tests),
        "pairs": sum(len(v) for v in test_to_files.values()),
        "script_pairs": sum(len(v) for v in script_to_files.values()),
        "function_pairs": len(test_to_functions),
        "line_pairs": sum(len(l) for d in t2l.values() for l in d.values()),
        "script_line_pairs": sum(len(l) for d in s2l.values()
                                 for l in d.values()),
        "test_to_files": test_to_files,
        "test_to_functions": test_to_functions,
        "script_to_files": script_to_files,
        "script_to_functions": {i: [] for i in s2l},
        "file_to_tests": {k: sorted(v) for k, v in file_to_tests.items()},
        "file_to_scripts": {k: sorted(v) for k, v in file_to_scripts.items()},
        "test_to_lines": t2l, "script_to_lines": s2l,
        "line_to_tests": line_to_tests,
    }


IDENT = "res://tests/unit/test_a.gd::test_a"
SCRIPT = "res://tests/unit/test_a.gd"


def _fresh_doc(proj: Path, *, helper_lines: bool = False) -> dict:
    t2l = {IDENT: {"prod.gd": [2]}}
    s2l = {SCRIPT: {"prod.gd": [3]}}
    if helper_lines:
        t2l[IDENT]["helper_0.gd"] = [2]
    return {
        "schema_version": "test-attribution/7",
        "report_recipe_hash": report_recipe_hash(proj),
        "recipe_hash_pristine": pristine_recipe_hash(proj),
        "recipe_buildable": True,
        "project_root": str(proj),
        "identity": "res://script::test_name",
        "causal": {"enabled": False},
        "file_sha256": {"prod.gd": _sha(proj / "prod.gd")},
        "target_files": ["prod.gd"],
        "tests_face": _tests_face_of(proj),
        "instrumentable_lines": {"prod.gd": [2, 3]},
        "production_content_sha256": {"prod.gd": _sha(proj / "prod.gd")},
        "feature_sha256": _feature_sha_of(proj),
        "arms": {"gut_full": _arm(IDENT, t2l, s2l)},
        "arms_state": {"gut_full": {"state": "valid", "bundles": 1,
                                    "pairs": 2, "probes_fired": 6,
                                    "vacuous": False}},
        "test_verdicts": {IDENT: {"verdict": "green"}},
        "identity_collisions": [],
        "notes": [],
    }


def _write_map(proj: Path, doc: dict) -> Path:
    map_file = proj / ".qa-cache" / "attribution-map.json"
    map_file.parent.mkdir(parents=True, exist_ok=True)
    map_file.write_text(json.dumps(doc, ensure_ascii=False),
                        encoding="utf-8")
    return map_file


def _build_ledger(proj: Path, doc: dict) -> None:
    _write_map(proj, doc)
    li.ingest_writeback(str(proj), None, doc, frozenset({"gut_full"}))


def _tree_snapshot(root: Path) -> dict:
    out = {}
    for p in sorted(root.rglob("*")):
        if p.is_file():
            st = p.stat()
            out[str(p.relative_to(root))] = (
                st.st_size, st.st_mtime_ns)
    return out


# ═══════════════ §SPEC-006：组合读门 ═══════════════


class TestSpec006ReadGate:

    def test_helper_change_view_refuses_named_mismatch_no_truncation(
            self, tmp_path):
        """① 改 helper 后 view() 抛 MapContractError：消息与 mismatches
        具名、改 10+ 文件不截断、status 具名、只读零写盘。"""
        proj = _proj(tmp_path, helpers=12)
        _build_ledger(proj, _fresh_doc(proj))
        assert map_read.view(str(proj)) is not None
        helpers = [proj / "tests" / "unit" / f"helper_{i}.gd"
                   for i in range(12)]
        for h in helpers:
            h.write_text(HELPER_GD + "\n# drift\n", encoding="utf-8")
        before = _tree_snapshot(proj / ".qa-cache")
        with pytest.raises(MapContractError) as ei:
            map_read.view(str(proj))
        assert ei.value.mismatches, "mismatches 新键在场"
        named = {m.get("file") for m in ei.value.mismatches
                 if m.get("file")}
        for h in helpers:
            assert str(h.relative_to(proj)) in named, h
        assert "helper_0.gd" in str(ei.value)
        st = map_status.status(str(proj), [])
        assert st["fresh"] is False
        assert st["reason"] == "ledger_records_stale"
        assert st["would_refresh"] == "increment"
        assert st["stale_records"], "stale_records 新键在场"
        assert _tree_snapshot(proj / ".qa-cache") == before, "只读零写盘"

    def test_r2_six_face_cases_passthrough_not_hardcoded(self, tmp_path,
                                                         monkeypatch):
        """② R2 逐项六面用例：pristine 变、工具链面变、新增测试脚本、
        零覆盖生产 .gd 改——均判不新鲜且 would_refresh/reason 透传
        plan（full 与 increment 如实区分），I1 成立。"""
        from godot_qa_toolkit import toolchain_face
        from godot_qa_toolkit.attrmap.map_fresh import assert_map_fresh

        proj = _proj(tmp_path)
        doc = _fresh_doc(proj)
        _build_ledger(proj, doc)

        # (a) recipe pristine 变（磁盘树面）→ full
        cfg = proj / ".gutconfig.json"
        cfg.write_text(json.dumps({
            "dirs": ["res://tests/"], "include_subdirs": True,
            "prefix": "test_", "note": "drift"}), encoding="utf-8")
        st = map_status.status(str(proj), [])
        assert st["fresh"] is False and st["would_refresh"] == "full"
        assert st["reason"], "plan 驱动的 reason 透传（不为 None/空）"
        with pytest.raises(Exception):
            assert_map_fresh(str(proj), doc, [])
        cfg.write_text(json.dumps({
            "dirs": ["res://tests/"], "include_subdirs": True,
            "prefix": "test_"}), encoding="utf-8")

        # (b) 工具链 report_recipe_hash 变（公开桩）→ full
        real = toolchain_face.current_report_recipe_hash
        monkeypatch.setattr(toolchain_face, "current_report_recipe_hash",
                            lambda root: "drifted-toolchain-face")
        st = map_status.status(str(proj), [])
        assert st["fresh"] is False and st["would_refresh"] == "full"
        assert any(f.startswith("report_recipe_hash:")
                   for f in st["factors"])
        monkeypatch.setattr(toolchain_face, "current_report_recipe_hash",
                            real)

        # (c) 新增测试脚本未入账 → increment
        (proj / "tests" / "unit" / "test_new.gd").write_text(
            "extends GutTest\n", encoding="utf-8")
        st = map_status.status(str(proj), [])
        assert st["fresh"] is False and st["would_refresh"] == "increment"

        # (d) 零覆盖生产 .gd 变（lines 不含它的另一文件）→ 不新鲜且因素
        # 具名；would_refresh 如实透传 plan（新增生产文件按校准策略可为
        # full——不硬编码 increment 即通过）
        (proj / "prod2.gd").write_text("extends Node\nfunc g() -> void:\n"
                                       "\tpass\n", encoding="utf-8")
        st = map_status.status(str(proj), [])
        assert st["fresh"] is False
        assert st["would_refresh"] in ("increment", "full")
        assert any(f.startswith("content:") for f in st["factors"])
        # plan.reason 非空且记录新鲜——mutant 硬编码 ledger_records_stale
        # 或丢透传都会在此变 None
        assert st["reason"] == "new_prod_file_fallback"

        # (e) 无变更时恢复 fresh（plan 净 + 记录净）
        (proj / "prod2.gd").unlink()
        (proj / "tests" / "unit" / "test_new.gd").unlink()
        st = map_status.status(str(proj), [])
        assert st["fresh"] is True and st["factors"] == []
        assert st["reason"] is None and st["would_refresh"] is None
        assert isinstance(st["view"], map_view.MapView)

    def test_r3_real_refresh_ladder_full_fallback_recovers(
            self, tmp_path, monkeypatch):
        """③ R3 真实 refresh 阶梯：桩建基线 → refresh 建账本 → 改 helper
        view 拒 → 桩增量「只刷 tests_face 零重跑」→ 真实 refresh 触发一次
        全量回退 → 成功且 outcome/台账/meta 有原因码披露、view 恢复。"""
        from godot_qa_toolkit.attrmap import map_generate
        from godot_qa_toolkit.measurement import increment as incr_mod

        # R3 全链路走真实 ensure_map/增量装填——测试面默认 off（conftest）
        # 在本用例显式开回 auto
        monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
        proj = _proj(tmp_path)
        doc_fresh = _fresh_doc(proj, helper_lines=True)
        calls = {"measure": 0, "incr": 0}

        def _stub_measure(root, targets, recipe, *, attribution_out,
                          timeout_s=None, **kw):
            calls["measure"] += 1
            doc = doc_fresh if calls["measure"] == 1 else _fresh_doc(
                proj, helper_lines=True)
            Path(attribution_out).write_text(
                json.dumps(doc, ensure_ascii=False), encoding="utf-8")
            return {"mode": "full"}

        def _stub_increment(project_root, targets, recipe, baseline_path,
                            changed_files, out_path, timeout_s=None,
                            plan=None, shard_width=6, gherkin_shards=4,
                            **kw):
            calls["incr"] += 1
            base = json.loads(Path(baseline_path).read_text(
                encoding="utf-8"))
            base["tests_face"] = _tests_face_of(proj)
            base["increment"] = {
                "mode": "incremental", "reason": None,
                "changed_files": {"test_face_changed":
                                  ["tests/unit/helper_0.gd"]},
                "rerun_scripts": [], "dropped_scripts": [],
                "rerun_sources": {}, "gherkin_rerun_features": [],
                "gherkin_dropped_features": [],
                "increments_since_full": 1, "event_counts_stale": True,
                "arm_exec_s": 0.0, "gherkin_leg_exec_s": 0.0,
                "rerun_executions": []}
            Path(out_path).write_text(json.dumps(base, ensure_ascii=False),
                                      encoding="utf-8")
            return {"mode": "incremental"}

        monkeypatch.setattr(map_generate, "measure_map_doc", _stub_measure)
        monkeypatch.setattr(incr_mod, "run_attribution_increment",
                            _stub_increment)
        out = mc.refresh(str(proj), [], timeout_s=60)
        assert out["fresh"] is True
        assert "ledger_fallback" not in out
        assert ls.read_heads(str(proj)) is not None
        assert isinstance(map_read.view(str(proj)), map_view.MapView)

        # 改 helper → view() 拒（账本记录失配具名）
        (proj / "tests" / "unit" / "helper_0.gd").write_text(
            HELPER_GD + "\n# drift\n", encoding="utf-8")
        with pytest.raises(MapContractError):
            map_read.view(str(proj))

        # 桩增量：只刷 tests_face 零重跑 → 六面净但账本记录仍失配
        # → 真实 refresh 触发一次全量回退并恢复
        out2 = mc.refresh(str(proj), [], timeout_s=60)
        assert calls["incr"] == 1, calls
        assert calls["measure"] == 2, calls
        assert out2["fresh"] is True
        fb = out2.get("ledger_fallback")
        assert fb and fb["applied"] is True
        assert fb["reason"] == ls.LEDGER_FALLBACK_REASON
        assert fb["unfilled_records"], "首轮未补记录清单在场"
        from godot_qa_toolkit.attrmap import map_source

        ledger = map_source.ledger()
        events = [e for e in ledger["events"]
                  if e.get("action") == "ledger_full_fallback"]
        assert events and events[-1]["ok"] is True
        heads = ls.read_heads(str(proj))
        assert heads["meta"]["ledger_fallback"]["reason"] == \
            ls.LEDGER_FALLBACK_REASON
        v = map_read.view(str(proj))
        assert isinstance(v, map_view.MapView)

    def test_r3_fallback_still_stale_named_failure_no_export(
            self, tmp_path, monkeypatch):
        """④ 回退后仍不 fresh → 具名 MapContractError、不导出非 fresh
        投影（回退产物在盘但账本投影不覆盖它）。"""
        from godot_qa_toolkit.attrmap import map_generate
        from godot_qa_toolkit.measurement import increment as incr_mod

        monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
        proj = _proj(tmp_path)
        doc_fresh = _fresh_doc(proj, helper_lines=True)
        calls = {"measure": 0}

        def _stub_measure(root, targets, recipe, *, attribution_out,
                          timeout_s=None, **kw):
            calls["measure"] += 1
            doc = doc_fresh if calls["measure"] == 1 else \
                _fresh_doc(proj, helper_lines=True) | {"feature_sha256":
                                                       {}}
            # 第 2 次（全量回退）产物缺 feature 指纹 → 六面校验通过
            # （assert_map_fresh 不含 feature 面）但组合门 plan 判
            # feature 因素 → 回退后仍不 fresh
            Path(attribution_out).write_text(
                json.dumps(doc, ensure_ascii=False), encoding="utf-8")
            return {"mode": "full"}

        def _stub_increment(project_root, targets, recipe, baseline_path,
                            changed_files, out_path, timeout_s=None,
                            plan=None, shard_width=6, gherkin_shards=4,
                            **kw):
            base = json.loads(Path(baseline_path).read_text(
                encoding="utf-8"))
            base["tests_face"] = _tests_face_of(proj)
            base["increment"] = {
                "mode": "incremental", "reason": None,
                "changed_files": {"test_face_changed":
                                  ["tests/unit/helper_0.gd"]},
                "rerun_scripts": [], "dropped_scripts": [],
                "rerun_sources": {}, "gherkin_rerun_features": [],
                "gherkin_dropped_features": [],
                "increments_since_full": 1, "event_counts_stale": True,
                "arm_exec_s": 0.0, "gherkin_leg_exec_s": 0.0,
                "rerun_executions": []}
            Path(out_path).write_text(json.dumps(base, ensure_ascii=False),
                                      encoding="utf-8")
            return {"mode": "incremental"}

        monkeypatch.setattr(map_generate, "measure_map_doc", _stub_measure)
        monkeypatch.setattr(incr_mod, "run_attribution_increment",
                            _stub_increment)
        out = mc.refresh(str(proj), [], timeout_s=60)
        assert out["fresh"] is True
        # helper 漂移 → 组合门判 stale（tests_face + 记录失配）→ 增量腿
        # 只刷 tests_face → 记录仍失配 → 一次全量回退 → 回退产物缺
        # feature 指纹 → 仍不 fresh → 具名失败
        (proj / "tests" / "unit" / "helper_0.gd").write_text(
            HELPER_GD + "\n# drift\n", encoding="utf-8")
        map_file = proj / ".qa-cache" / "attribution-map.json"
        with pytest.raises(MapContractError) as ei:
            mc.refresh(str(proj), [], timeout_s=60)
        assert "refresh still stale after ledger full fallback" in \
            str(ei.value)
        assert calls["measure"] == 2, calls
        on_disk = json.loads(map_file.read_text(encoding="utf-8"))
        assert on_disk.get("feature_sha256") == {}, \
            "非 fresh 账本投影不得覆盖回退产物（盘上仍是回退产物）"
        from godot_qa_toolkit.attrmap import map_source

        events = [e for e in map_source.ledger()["events"]
                  if e.get("action") == "ledger_full_fallback"]
        assert events and events[-1]["ok"] is False, events

    def test_s1_read_path_sha_counting(self, tmp_path, monkeypatch):
        """⑤ S1 读路径：一次 status 求值内唯一文件 digest.sha256_file 至多
        调 1 次。"""
        from godot_qa_toolkit import digest

        proj = _proj(tmp_path, helpers=3)
        _build_ledger(proj, _fresh_doc(proj))
        calls: list[str] = []
        real = digest.sha256_file

        def _counting(path):
            calls.append(str(path))
            return real(path)

        monkeypatch.setattr(digest, "sha256_file", _counting)
        st = map_status.status(str(proj), [])
        assert st["fresh"] is True
        per: dict = {}
        for c in calls:
            per[c] = per.get(c, 0) + 1
        assert per and max(per.values()) <= 1, per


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

    def test_line_to_features_no_ledger_fallback_legacy_gate(
            self, tmp_path, monkeypatch):
        """无账本回退现行门：磁盘图六面净 → 正常返回；图失配 → 整体
        stale 且保留数据。"""
        proj = _proj(tmp_path)
        doc = _fresh_doc(proj)
        _write_map(proj, doc)
        out = lq.line_to_features(str(proj), "prod.gd", 2)
        assert out["tests"] == [IDENT]
        assert out["stale"] is False
        (proj / "prod.gd").write_text(
            "extends Node\nfunc f() -> void:\n\tprint(9)\n",
            encoding="utf-8")
        out2 = lq.line_to_features(str(proj), "prod.gd", 2)
        assert out2["stale"] is True
        assert out2["tests"] == [IDENT], "失配时保留数据不拒查"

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

    def test_gherkin_invalid_state_prunes_old_pointers(self, tmp_path):
        """H-2：gherkin state=invalid（臂可不在 after_arms 出场）→ 旧
        Gherkin 指针整臂剔除，不残留。"""
        proj = self._gproj(tmp_path)
        assert "gherkin://feature/demo::s0" in \
            ls.read_heads(str(proj))["method_heads"]
        doc = _fresh_doc(proj)
        doc["arms_state"]["gherkin"] = {"state": "invalid",
                                        "invalid_reason": "x"}
        li.ingest_writeback(str(proj), doc, doc,
                            frozenset({"gut_full"}))
        heads = ls.read_heads(str(proj))
        assert "gherkin://feature/demo::s0" not in heads["method_heads"]
        assert not [i for i in heads["script_heads"]
                    if i.startswith("gherkin://")]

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
