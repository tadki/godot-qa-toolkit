"""SEE-1805 §SPEC-006/007/008：组合读门（R2 六面并集 + R3 真实 refresh
阶梯恢复 + S1 读路径计数）、`line_to_features` 显标过期与签名钉、
`select_tests` R5 四场景与 I-A/I-B 不变量。

共用判据分项：TestSpec006ReadGate 在本文件；TestSpec007LineToFeatures
与 TestSpec008SelectInterface 拆至 test_see1794_ledger_query_api.py
（L3 ≤800）。分项命令按类 node id 核对
N006+N007+N008 == N_read_api_file+N_query_api_file 且各类 ≥3。
只用公开名打桩（E4a）；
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


def _as_res(s):
    s = str(s)
    if not s.startswith("res://"):
        s = "res://" + s
    return s


def _install_fake_legs(monkeypatch, lines_by_rel, fail_with=None):
    """注入原生闭环共享假腿：走真实 ledger_cycle 写回链，不触碰旧图导出。"""
    from godot_qa_toolkit.measurement.ledger_legs import LedgerLegRunner

    calls = {"inst": 0, "uninst": 0, "gh": 0}

    def _fg(scripts_res, measured):
        t2l, vds = {}, {}
        for s in scripts_res:
            sr = _as_res(s)
            ident = sr + "::test_a"
            t2l[ident] = {k: list(v) for k, v in lines_by_rel.items()}
            vds[ident] = {"verdict": "green", "classification": None}
        return {
            "probe_measured": measured, "test_to_lines": t2l,
            "script_to_lines": {}, "test_to_functions": {},
            "script_to_functions": {}, "verdicts": vds,
            "ran_idents": list(vds),
            "executed_scripts": [_as_res(s) for s in scripts_res],
            "not_run": [], "timed_out": [], "csv_log_paths": [],
            "csv_completed_scripts": [], "csv_missing_paths": [],
            "parallelism": 1,
            "leg_evidence": {"bundles": 1, "probes_fired": 3, "vacuous": False},
        }

    def _inst(self, root, inst_rels, scripts, timeout_s, **kw):
        calls["inst"] += 1
        if fail_with is not None:
            raise fail_with
        return _fg(scripts, True)

    def _uninst(self, root, scripts, timeout_s, **kw):
        calls["uninst"] += 1
        if fail_with is not None:
            raise fail_with
        return _fg(scripts, False)

    def _gh(self, root, features, inst_rels, timeout_s, **kw):
        return {"test_to_lines": {}, "verdicts": {}, "feature_keys": [], "not_run": [], "timed_out": [], "csv_log_paths": []}

    monkeypatch.setattr(LedgerLegRunner, "measure_gut_instrumented", _inst)
    monkeypatch.setattr(LedgerLegRunner, "measure_gut_uninstrumented", _uninst)
    monkeypatch.setattr(LedgerLegRunner, "measure_gherkin", _gh)
    return calls


class TestSpec006ReadGate:

    def test_helper_change_view_refuses_named_mismatch_no_truncation(
            self, tmp_path, monkeypatch):
        """① 改 helper 后 view() 抛 MapContractError：消息与 mismatches
        具名、改 10+ 文件不截断、status 具名、只读零写盘。"""
        monkeypatch.setenv("GQT_MEASUREMENT_GHERKIN_DISABLED", "1")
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
        assert st["reason"] == "ledger_full_renewal"
        assert st["would_refresh"] == "full"
        assert st["stale_records"], "stale_records 新键在场"
        assert _tree_snapshot(proj / ".qa-cache") == before, "只读零写盘"

    def test_r2_six_face_cases_passthrough_not_hardcoded(self, tmp_path,
                                                         monkeypatch):
        """② SEE-1806 账本读门：非 key 改动零过期；改 key 子键逐叶子点
        路径失配；M 缺记录判缺；无记录触达的生产新增不因整图六面过期；
        清理后恢复 fresh。"""
        import copy

        from godot_qa_toolkit import toolchain_face

        monkeypatch.setenv("GQT_MEASUREMENT_GHERKIN_DISABLED", "1")
        proj = _proj(tmp_path)
        doc = _fresh_doc(proj)
        _build_ledger(proj, doc)
        orig_cfg = (proj / ".gutconfig.json").read_text(encoding="utf-8")

        # (a) 非 key 字段（说明文案 note）零过期；改 prefix 才过期且
        # 失配列 gut_full.gutconfig.prefix 点路径
        cfg = proj / ".gutconfig.json"
        cfg.write_text(json.dumps({
            "dirs": ["res://tests/"], "include_subdirs": True,
            "prefix": "test_", "note": "drift"}), encoding="utf-8")
        st = map_status.status(str(proj), [])
        assert st["fresh"] is True and st["factors"] == []
        assert st["reason"] is None and st["would_refresh"] is None
        cfg.write_text(json.dumps({
            "dirs": ["res://tests/"], "include_subdirs": True,
            "prefix": "test2_"}), encoding="utf-8")
        st = map_status.status(str(proj), [])
        assert st["fresh"] is False and st["would_refresh"] == "full"
        assert st["reason"] == "ledger_full_renewal"
        env_mm = [m for m in st["mismatches"]
                  if m.get("kind") == "env_subkey"]
        assert any(m.get("field") == "gut_full.gutconfig.prefix"
                   for m in env_mm), env_mm
        cfg.write_text(orig_cfg, encoding="utf-8")

        # (b) 工具链子键变（公开桩工具链面）→ 账本记录逐叶子失配
        real_env = toolchain_face.env_subkeys

        def _drifted(root, arm, lane):
            env = copy.deepcopy(real_env(root, arm, lane))
            env["common"]["godot"]["version"] = "drifted-toolchain-face"
            return env

        monkeypatch.setattr(toolchain_face, "env_subkeys", _drifted)
        st = map_status.status(str(proj), [])
        assert st["fresh"] is False
        assert st["would_refresh"] == "full"
        assert st["reason"] == "ledger_full_renewal"
        assert any("common.godot.version" in f for f in st["factors"])

        monkeypatch.setattr(toolchain_face, "env_subkeys", real_env)

        # (c) 新增测试脚本未入账（M 缺记录）→ increment
        (proj / "tests" / "unit" / "test_new.gd").write_text(
            "extends GutTest\n", encoding="utf-8")
        st = map_status.status(str(proj), [])
        assert st["fresh"] is False and st["would_refresh"] == "increment"
        assert any(m.get("kind") == "missing_record"
                   for m in st["mismatches"])
        (proj / "tests" / "unit" / "test_new.gd").unlink()

        # (d) 零覆盖新增生产 .gd：T 类 added 使账本不新鲜且 factors 具名；
        # refresh 只插新文件一次，差集补记录后新鲜、既有记录 key/指针不变
        from godot_qa_toolkit.attrmap import map_generate
        from godot_qa_toolkit.attrmap import ledger_entry as le

        (proj / "prod2.gd").write_text("extends Node\nfunc g() -> void:\n\tpass\n", encoding="utf-8")
        st_pre = map_status.status(str(proj), [])
        assert st_pre["fresh"] is False and st_pre["would_refresh"] == "increment", st_pre
        assert any(m.get("kind") == "target_diff" and m.get("file") == "prod2.gd" for m in st_pre["mismatches"])

        lmap = {"prod.gd": [2], "prod2.gd": [2]}
        calls = _install_fake_legs(monkeypatch, lmap)
        out = mc.refresh(str(proj), None, timeout_s=60, shard_width=1, gherkin_shards=1)
        assert out["fresh"] is True, out
        assert calls["inst"] + calls["uninst"] >= 1, calls
        assert map_status.status(str(proj), [])["fresh"] is True
        heads_after = ls.read_heads(str(proj))
        assert "prod2.gd" in heads_after["target_files"], heads_after["target_files"]
        ltf = le.line_to_features(str(proj), "prod2.gd", 2)
        assert ltf["tests"], ltf
        v_after = map_read.view(str(proj))
        assert isinstance(v_after, map_view.MapView) and "doc" not in vars(v_after)

        (proj / "prod2.gd").unlink()
        st_del = map_status.status(str(proj), [])
        assert st_del["fresh"] is False, st_del
        (proj / "prod2.gd").write_text("extends Node\nfunc g() -> void:\n\tpass\n", encoding="utf-8")
        st_back = map_status.status(str(proj), [])
        assert st_back["fresh"] is True and st_back["factors"] == [], st_back

    def test_r3_real_refresh_ladder_no_full_fallback_named_failure(
            self, tmp_path, monkeypatch):
        """③（B08-3a 原生闭环改钉）：原生 `mc.refresh` 建账本 fresh → 改输入文件
        view 具名拒 → 续新腿失败转 MapContractError 且不污染既有账本记录、
        不导出旧图（无旧阶梯隐式全量兜底）。"""
        from godot_qa_toolkit.attrmap import ledger_entry as le
        monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
        monkeypatch.setenv("GQT_MEASUREMENT_GHERKIN_DISABLED", "1")
        proj = _proj(tmp_path)
        lmap = {"prod.gd": [2]}
        calls = _install_fake_legs(monkeypatch, lmap)
        out = mc.refresh(str(proj), None, timeout_s=60, shard_width=1, gherkin_shards=1)
        assert out["fresh"] is True, out
        assert "ledger_fallback" not in out
        assert ls.read_heads(str(proj)) is not None
        v0 = map_read.view(str(proj))
        assert isinstance(v0, map_view.MapView) and "doc" not in vars(v0)

        (proj / "prod.gd").write_text("extends Node\nfunc f() -> void:\n\treturn 77\n", encoding="utf-8")
        with pytest.raises(MapContractError) as e_view:
            map_read.view(str(proj))
        assert e_view.value.mismatches, "view 拒绝携带账本失配明细"

        root = str(proj)
        before_records = le.record_query(root).get("records") or []
        fail_calls = _install_fake_legs(monkeypatch, lmap, fail_with=RuntimeError("injected native leg failure"))
        with pytest.raises(MapContractError) as ei:
            mc.refresh(str(proj), None, timeout_s=60, shard_width=1, gherkin_shards=1)
        assert "renewal pipeline failed" in str(ei.value), ei.value
        assert "injected native leg failure" in str(ei.value), ei.value
        assert fail_calls["inst"] + fail_calls["uninst"] >= 1, fail_calls
        assert le.record_query(root).get("records") == before_records, "失败续新不得改写账本记录"
        assert not (proj / ".qa-cache" / "attribution-map.json").is_file(), "原生闭环不导出旧 JSON"

    def test_r3_still_stale_named_failure_no_export_no_fallback(
            self, tmp_path, monkeypatch):
        """④（B08-3a 原生闭环改钉）：输入漂移后原生 `mc.refresh` 腿失败 → 具名
        MapContractError、不导出旧图、账本记录不被破坏、不调用旧全量建图兜底。"""
        from godot_qa_toolkit.attrmap import ledger_entry as le, map_generate

        monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
        monkeypatch.setenv("GQT_MEASUREMENT_GHERKIN_DISABLED", "1")
        proj = _proj(tmp_path)
        _build_ledger(proj, _fresh_doc(proj, helper_lines=True))
        assert map_status.status(str(proj), [])["fresh"] is True

        def _no_legacy_measure(*a, **k):
            raise AssertionError("原生 mc.refresh 不得调用旧 measure_map_doc 全量兜底")

        monkeypatch.setattr(map_generate, "measure_map_doc", _no_legacy_measure)
        (proj / "tests" / "unit" / "helper_0.gd").write_text(
            HELPER_GD + "# drift on helper", encoding="utf-8")
        map_file = proj / ".qa-cache" / "attribution-map.json"
        before_map = map_file.read_bytes()
        root = str(proj)
        before_records = le.record_query(root).get("records") or []
        fcalls = _install_fake_legs(
            monkeypatch, {"prod.gd": [2]},
            fail_with=RuntimeError("injected leg failure 4"))
        with pytest.raises(MapContractError) as ei:
            mc.refresh(str(proj), None, timeout_s=60, shard_width=1, gherkin_shards=1)
        assert "renewal pipeline failed" in str(ei.value), ei.value
        assert "injected leg failure 4" in str(ei.value), ei.value
        assert fcalls["inst"] + fcalls["uninst"] >= 1, fcalls
        assert map_file.read_bytes() == before_map, "失败续新不得改写既有旧文件字节"
        assert le.record_query(root).get("records") == before_records
        from godot_qa_toolkit.attrmap import map_source
        events = [e for e in map_source.ledger()["events"]
                  if e.get("action") == "ledger_full_fallback"]
        assert not events, events

    def test_s1_read_path_sha_counting(self, tmp_path, monkeypatch):
        """⑤ S1 读路径（B08-3a 账本单源改钉）：原生按记录算 input_files 摘要——
        每文件哈希次数精确等于各车道记录指针数（零额外重复哈希、零漏扫）。"""
        from godot_qa_toolkit import digest

        monkeypatch.setenv("GQT_MEASUREMENT_GHERKIN_DISABLED", "1")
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
        heads_s = ls.read_heads(str(proj))
        n_recs = len(heads_s["method_heads"]) + len(heads_s["script_heads"])
        assert n_recs >= 1 and per, (n_recs, per)
        assert all(v == n_recs for v in per.values()), (n_recs, per)
        for i in range(3):
            assert any(name.endswith(f"helper_{i}.gd") for name in per), per
