"""SEE-1806 §SPEC-003（本批只含全局子键部分）：公共层配置变化让全部
记录过期。

Godot 版本、同版本不同二进制路径、同路径不同二进制内容、GQT 版本、
插桩代码摘要、Autoload 映射变化均使全部记录过期；非 key 字段零过期作
对照。范围差集部分批 5 追加到本文件。"""

from __future__ import annotations

import importlib.metadata
import json
from pathlib import Path

import pytest

from godot_qa_toolkit import digest
from godot_qa_toolkit.attrmap import ledger_gate
from godot_qa_toolkit.attrmap import ledger_store as ls
from godot_qa_toolkit.gutexec import version_probe
from tests.unit.test_see1794_env_subkeys import _build, _keys, _proj

_VERSION_OUT = "4.6.2-stable.official.stub"


def _stub_bin(path: Path, extra: str = "") -> Path:
    body = ('#!/bin/sh\nif [ "$1" = "--version" ]; then '
            f'echo "{_VERSION_OUT}"; exit 0; fi\n'
            f"{extra}exit 0\n")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    path.chmod(0o755)
    return path


def _all_ids(proj: Path) -> set:
    return set(_keys(proj))


class TestSpec003GlobalConfig:

    @pytest.mark.parametrize("drift", [
        "godot_version", "godot_path", "godot_content", "gqt_version",
        "instrumentation", "autoloads"])
    def test_global_change_expires_all_records(self, tmp_path, monkeypatch,
                                              drift):
        proj = _proj(tmp_path)
        bin_a = bin_b = None
        if drift in ("godot_path", "godot_content"):
            bin_a = _stub_bin(tmp_path / "bin_a" / "godot")
            bin_b = _stub_bin(tmp_path / "bin_b" / "godot")
            monkeypatch.setenv("GQT_GODOT_BIN", str(bin_a))
        _build(proj)
        ids = _all_ids(proj)
        assert ledger_gate.records_state(str(proj))["fresh"] is True
        expect_field = {
            "godot_version": "common.godot.version",
            "godot_path": "common.godot.path",
            "godot_content": "common.godot.sha256",
            "gqt_version": "common.gqt_version",
            "instrumentation": "common.instrumentation_sha256",
            "autoloads": "common.autoloads.EventBus",
        }[drift]
        if drift == "godot_version":
            monkeypatch.setattr(
                version_probe, "godot_version_probe",
                lambda _bin, timeout_s=60: (0, "4.9.0-stable\n", ""))
        elif drift == "godot_path":
            monkeypatch.setenv("GQT_GODOT_BIN", str(bin_b))
        elif drift == "godot_content":
            bin_a.write_text(bin_a.read_text(encoding="utf-8")
                             + "# content v2\n", encoding="utf-8")
            bin_a.chmod(0o755)
        elif drift == "gqt_version":
            real = importlib.metadata.version
            monkeypatch.setattr(
                importlib.metadata, "version",
                lambda name: "9.9.9" if name == "godot-qa-toolkit"
                else real(name))
        elif drift == "instrumentation":
            real = digest.sha256_file

            def _drift_sha(path):
                if Path(path).name == "env_subkey.py" \
                        and "measurement" in Path(path).parts:
                    return "drifted-instrumentation-sha"
                return real(path)

            monkeypatch.setattr(digest, "sha256_file", _drift_sha)
        else:
            pg = (proj / "project.godot").read_text(encoding="utf-8")
            (proj / "project.godot").write_text(
                pg.replace("res://autoload/event_bus.gd",
                           "res://autoload/other_bus.gd"), encoding="utf-8")
        state = ledger_gate.records_state(str(proj))
        assert state["fresh"] is False
        assert {str(s["identity"]) for s in state["stale_records"]} == ids
        fields = {m.get("field") for m in state["mismatches"]
                  if m.get("kind") == "env_subkey"}
        assert expect_field in fields, fields
        if drift == "godot_path":
            assert "common.godot.sha256" not in fields
        if drift == "godot_content":
            assert "common.godot.path" not in fields

    def test_non_key_fields_zero_expiry_contrast(self, tmp_path):
        proj = _proj(tmp_path)
        _build(proj)
        before_heads = ls.read_heads(str(proj))
        before_keys = _keys(proj)
        pg = (proj / "project.godot").read_text(encoding="utf-8")
        pg = pg.replace("viewport_width=640", "viewport_width=1440")
        pg = pg.replace("[autoload]\n", "[autoload]\n; note\n")
        (proj / "project.godot").write_text(pg, encoding="utf-8")
        assert ledger_gate.records_state(str(proj))["fresh"] is True
        assert _keys(proj) == before_keys
        after_heads = ls.read_heads(str(proj))
        for table in ("method_heads", "script_heads"):
            assert after_heads[table] == before_heads[table]


class TestSpec003ScopeDiff:
    """§SPEC-003 差集判据（批 5）：桩产物按真实引擎形态构造
    （``target_files`` 只含本次目标、行表只含目标文件、无 ``increment``
    键），夹具含一条真正无关的测试记录（test_b.gd），无关记录 key 与
    指针在新增/移出后均不变。"""

    def _stub_measure(self, calls: dict, targets_only: list,
                      measured_lines: "list | None" = None,
                      also_touch: "tuple[str, ...]" = ()):
        """真实形态桩：产物只含本次目标文件的事实与簿记（无 increment）。
        行表：目标文件 2/3 行（可改 measured_lines）；test_a 触达、
        test_b 不触达（无关记录）；``also_touch`` 追加触达身份
        （组合用例：test_b 也在 ③ 被并入）。"""
        hit = measured_lines or [2, 3]

        def _stub(root, targets, recipe, *, attribution_out,
                  timeout_s=None, **kw):
            calls["measure"] = calls.get("measure", 0) + 1
            names = [Path(str(t)).as_posix().rsplit("/", 1)[-1]
                     for t in targets]
            calls.setdefault("targets", []).append(sorted(names))
            assert sorted(names) == sorted(targets_only), (names, targets_only)
            a_ident = "res://tests/unit/test_a.gd::test_a"
            lines = {rel: list(hit) for rel in targets_only}
            t2l = {a_ident: dict(lines)}
            t2f = {a_ident: [f"{rel}::h" for rel in targets_only]}
            for extra in also_touch:
                t2l[extra] = dict(lines)
                t2f[extra] = [f"{rel}::h" for rel in targets_only]
            doc = {
                "schema_version": "test-attribution/7",
                "arms": {
                    "gut_full": {
                        "test_to_lines": t2l,
                        "script_to_lines": {},
                        "test_to_functions": t2f,
                        "script_to_functions": {}},
                    "gherkin": {
                        "feature_to_lines": {}, "script_to_lines": {},
                        "feature_to_functions": {},
                        "script_to_functions": {}}},
                "arms_state": {"gut_full": {"state": "valid"},
                               "gherkin": {"state": "disabled"}},
                "target_files": list(targets_only),
                "file_sha256": {rel: digest.sha256_file(Path(root) / rel)
                                for rel in targets_only
                                if (Path(root) / rel).is_file()},
                "production_content_sha256": {
                    rel: digest.sha256_file(Path(root) / rel)
                    for rel in targets_only
                    if (Path(root) / rel).is_file()},
                "instrumentable_lines": {
                    rel: [1, 2, 3, 4] for rel in targets_only},
            }
            Path(attribution_out).write_text(
                json.dumps(doc, ensure_ascii=False), encoding="utf-8")
            return {"mode": "full"}
        return _stub

    def _stub_measure_gherkin_active(self, calls: dict, targets_only: list):
        """同 _stub_measure 但 gherkin 臂 valid（供臂闸用例翻转）。"""
        base = self._stub_measure(calls, targets_only)

        def _stub(root, targets, recipe, *, attribution_out,
                  timeout_s=None, **kw):
            out = base(root, targets, recipe,
                       attribution_out=attribution_out,
                       timeout_s=timeout_s, **kw)
            doc = json.loads(Path(attribution_out).read_text(
                encoding="utf-8"))
            doc["arms_state"]["gherkin"] = {"state": "valid"}
            Path(attribution_out).write_text(
                json.dumps(doc, ensure_ascii=False), encoding="utf-8")
            return out
        return _stub

    def _add_unrelated_test(self, proj: Path) -> None:
        """夹具里真正无关的第二条测试记录（不触达任何生产目标）。
        与 test_a 一次建图（整臂重建按身份剪枝，须同批写入）。"""
        tb = proj / "tests" / "unit" / "test_b.gd"
        tb.write_text(
            "extends GutTest\nfunc test_b() -> void:\n\tpass\n",
            encoding="utf-8")
        from godot_qa_toolkit.attrmap import ledger_ingest as li
        from tests.unit.test_see1794_ledger_projection import _doc

        doc = _doc(
            proj,
            gut_idents=["res://tests/unit/test_a.gd::test_a",
                        "res://tests/unit/test_b.gd::test_b"],
            script_idents=["res://tests/unit/test_a.gd",
                           "res://tests/unit/test_b.gd"],
            gh_idents=["gherkin://feature/demo::s0"])
        li.ingest_writeback(str(proj), None, doc,
                            frozenset({"gut_full", "gherkin"}))

    def _include(self, proj: Path, value: str) -> None:
        scope = json.loads((proj / ".gqt-scope.json").read_text(
            encoding="utf-8"))
        scope["production"]["include"].append(
            {"kind": "file", "value": value})
        (proj / ".gqt-scope.json").write_text(
            json.dumps(scope), encoding="utf-8")

    def _drop_include(self, proj: Path, value: str) -> None:
        scope = json.loads((proj / ".gqt-scope.json").read_text(
            encoding="utf-8"))
        scope["production"]["include"] = [
            e for e in scope["production"]["include"]
            if e.get("value") != value]
        (proj / ".gqt-scope.json").write_text(
            json.dumps(scope), encoding="utf-8")

    def _new_prod(self, proj: Path, name: str) -> None:
        (proj / name).write_text(
            "extends Node\nfunc f() -> void:\n\tpass\n",
            encoding="utf-8")

    UNRELATED = "res://tests/unit/test_b.gd::test_b"

    def test_scope_removed_zero_engine_cleans_records(
            self, tmp_path, monkeypatch):
        from godot_qa_toolkit.attrmap import map_contract as mc
        from godot_qa_toolkit.attrmap import map_generate
        from godot_qa_toolkit.measurement import increment as incr_mod

        monkeypatch.setenv("GQT_MEASUREMENT_GHERKIN_DISABLED", "1")
        proj = _proj(tmp_path)
        self._add_unrelated_test(proj)
        self._new_prod(proj, "prod2.gd")
        self._include(proj, "prod2.gd")
        calls: dict = {}
        monkeypatch.setattr(map_generate, "measure_map_doc",
                            self._stub_measure(calls, ["prod2.gd"]))
        out = mc.refresh(str(proj), [], timeout_s=60)
        assert out["fresh"] is True
        assert calls["measure"] == 1
        keys_before = _keys(proj)
        assert self.UNRELATED in keys_before, "无关记录已建"
        # 移出前：触达记录确含 prod2 的行/输入/函数事实
        A_IDENT = "res://tests/unit/test_a.gd::test_a"
        recs_before = {r["identity"]: r
                       for r in ls.current_records(str(proj))}
        arec_b = recs_before[A_IDENT]
        assert arec_b["lines"].get("prod2.gd") == [2, 3]
        assert "prod2.gd" in (arec_b.get("input_files") or {})
        assert "prod2.gd::h" in (arec_b.get("functions") or [])
        # 移出 prod2：零引擎清记录，无关记录 key/指针不变
        self._drop_include(proj, "prod2.gd")

        def _no(*a, **k):
            raise AssertionError("移出不得拉起测量/全量")

        monkeypatch.setattr(map_generate, "measure_map_doc", _no)

        def _no_incr(*a, **k):
            raise AssertionError("移出不得拉起增量")

        monkeypatch.setattr(incr_mod, "run_attribution_increment", _no_incr)
        from godot_qa_toolkit.attrmap import map_status

        st = map_status.status(str(proj), [])
        assert st["fresh"] is False
        assert any(m.get("kind") == "target_diff"
                   and m.get("file") == "prod2.gd"
                   for m in st["mismatches"]), st["mismatches"]
        out2 = mc.refresh(str(proj), [], timeout_s=60)
        assert out2["fresh"] is True
        assert calls["measure"] == 1, "移出轮零引擎"
        heads = ls.read_heads(str(proj))
        assert "prod2.gd" not in heads["target_files"]
        assert "prod2.gd" not in heads["instrumentable_lines"]
        assert "prod2.gd" not in heads["meta"]["file_sha256"]
        assert "prod2.gd" not in heads["meta"]["production_content_sha256"]
        assert _keys(proj)[self.UNRELATED] == keys_before[self.UNRELATED], \
            "无关记录 key 不变"
        # 移出后：触达记录三面摘除且 key 前进
        recs_after = {r["identity"]: r
                      for r in ls.current_records(str(proj))}
        arec_a = recs_after[A_IDENT]
        assert arec_a["lines"].get("prod2.gd") is None, "行面摘除"
        assert "prod2.gd" not in (arec_a.get("input_files") or {}), \
            "输入面摘除"
        assert "prod2.gd::h" not in (arec_a.get("functions") or []), \
            "函数面摘除"
        assert arec_a["key"] != keys_before[A_IDENT], "key 前进"
        # 导出图行表/函数表不再含 prod2
        exported = json.loads(
            (proj / ".qa-cache" / "attribution-map.json").read_text(
                encoding="utf-8"))
        assert "prod2.gd" not in exported["file_sha256"]
        gut = exported["arms"]["gut_full"]
        assert "prod2.gd" not in gut["test_to_lines"].get(A_IDENT, {}), \
            "导出行表摘除"
        assert "prod2.gd::h" not in gut.get("test_to_functions", {}).get(
            A_IDENT, []), "导出函数表摘除"

    def test_scope_added_measures_only_new_file(
            self, tmp_path, monkeypatch):
        from godot_qa_toolkit.attrmap import map_contract as mc
        from godot_qa_toolkit.attrmap import map_generate
        from godot_qa_toolkit.measurement import increment as incr_mod

        monkeypatch.setenv("GQT_MEASUREMENT_GHERKIN_DISABLED", "1")
        proj = _proj(tmp_path)
        self._add_unrelated_test(proj)
        keys_before = _keys(proj)
        assert self.UNRELATED in keys_before
        self._new_prod(proj, "prod3.gd")
        self._include(proj, "prod3.gd")
        calls: dict = {}
        monkeypatch.setattr(map_generate, "measure_map_doc",
                            self._stub_measure(calls, ["prod3.gd"]))

        def _no_incr(*a, **k):
            raise AssertionError("纯 T added 不得走增量腿")

        monkeypatch.setattr(incr_mod, "run_attribution_increment", _no_incr)
        out = mc.refresh(str(proj), [], timeout_s=60)
        assert out["fresh"] is True
        assert calls["measure"] == 1
        assert calls["targets"] == [["prod3.gd"]], calls["targets"]
        heads = ls.read_heads(str(proj))
        assert "prod3.gd" in heads["target_files"]
        assert "prod.gd" in heads["target_files"], "既有目标保留"
        assert "prod3.gd" in heads["instrumentable_lines"]
        assert "prod3.gd" in heads["meta"]["file_sha256"]
        # 无关记录 key 与指针均不变（未触达新文件，H2 修后不得加 input）
        assert _keys(proj)[self.UNRELATED] == keys_before[self.UNRELATED], \
            "无关记录 key 不变"
        from godot_qa_toolkit.attrmap import ledger_store as ls2

        recs = {r["identity"]: r for r in ls2.current_records(str(proj))}
        urec = recs[self.UNRELATED]
        assert "prod3.gd" not in (urec.get("input_files") or {}), \
            "未触达记录不得新增 input_files"
        assert urec.get("lines", {}).get("prod3.gd") is None
        # 函数事实：无关记录 functions 不含新文件函数
        urec_functions = urec.get("functions") or []
        assert all(not f.startswith("prod3.gd") for f in urec_functions), \
            "无关记录 functions 不含新文件函数"
        # 触达记录并入行事实与函数事实（M3）
        arec = recs["res://tests/unit/test_a.gd::test_a"]
        assert arec["lines"].get("prod3.gd") == [2, 3]
        assert "prod3.gd" in (arec.get("input_files") or {})
        assert "prod3.gd::h" in (arec.get("functions") or []), \
            "触达记录 functions 并入目标文件函数"

    def test_scope_reason_change_zero_expiry_and_tests_exclude_arm_only(
            self, tmp_path, monkeypatch):
        from godot_qa_toolkit.attrmap import map_contract as mc

        monkeypatch.setenv("GQT_MEASUREMENT_GHERKIN_DISABLED", "1")
        proj = _proj(tmp_path)
        _build(proj)
        before_heads = ls.read_heads(str(proj))
        before_keys = _keys(proj)
        scope = json.loads((proj / ".gqt-scope.json").read_text(
            encoding="utf-8"))
        scope["tests"]["exclude"][0]["reason"] = "changed reason text"
        (proj / ".gqt-scope.json").write_text(json.dumps(scope),
                                              encoding="utf-8")
        assert ledger_gate.records_state(str(proj))["fresh"] is True
        assert _keys(proj) == before_keys
        assert ls.read_heads(str(proj))["target_files"] == \
            before_heads["target_files"]
        scope["tests"]["exclude"].append(
            {"kind": "dir", "value": "tests/other", "reason": "x"})
        (proj / ".gqt-scope.json").write_text(json.dumps(scope),
                                              encoding="utf-8")
        st = ledger_gate.records_state(str(proj))
        assert any(m.get("kind") == "env_subkey"
                   for m in st["mismatches"]), st["mismatches"]
        assert not any(m.get("kind") == "target_diff"
                       for m in st["mismatches"])
        assert st["targets"] == {"added": [], "removed": [], "recheck": []}

    def test_scope_and_expiry_combo_records_processed_once(
            self, tmp_path, monkeypatch):
        from godot_qa_toolkit.attrmap import ledger_ingest as li
        from godot_qa_toolkit.attrmap import map_contract as mc
        from godot_qa_toolkit.attrmap import map_generate

        monkeypatch.setenv("GQT_MEASUREMENT_GHERKIN_DISABLED", "1")
        proj = _proj(tmp_path)
        self._add_unrelated_test(proj)
        self._new_prod(proj, "prod4.gd")
        self._include(proj, "prod4.gd")
        tb = proj / "tests" / "unit" / "test_a.gd"
        tb.write_text(tb.read_text(encoding="utf-8") + "# drift\n",
                      encoding="utf-8")
        calls: dict = {}
        monkeypatch.setattr(
            map_generate, "measure_map_doc",
            self._stub_measure(
                calls, ["prod4.gd"],
                also_touch=("res://tests/unit/test_b.gd::test_b",)))

        def _stub_incr(project_root, targets, recipe, baseline_path,
                       changed_files, out_path, *, plan=None, **kw):
            calls["incr"] = calls.get("incr", 0) + 1
            base = json.loads(Path(baseline_path).read_text(
                encoding="utf-8"))
            base["increment"] = {
                "mode": "incremental", "reason": None, "changed_files": {},
                "rerun_scripts": ["test_a.gd"], "dropped_scripts": [],
                "rerun_sources": {}, "gherkin_rerun_features": [],
                "gherkin_dropped_features": [],
                "increments_since_full": 1,
                "event_counts_stale": True, "arm_exec_s": 0.0,
                "gherkin_leg_exec_s": 0.0, "rerun_executions": []}
            Path(out_path).write_text(json.dumps(base, ensure_ascii=False),
                                      encoding="utf-8")
            return {"mode": "incremental"}

        from godot_qa_toolkit.measurement import increment as incr_mod

        monkeypatch.setattr(incr_mod, "run_attribution_increment",
                            _stub_incr)
        wrote_keys: dict = {}
        real_write = ls.write_object

        def _counting_write(root, obj):
            ident = str(obj.get("identity"))
            wrote_keys[ident] = wrote_keys.get(ident, 0) + 1
            return real_write(root, obj)

        monkeypatch.setattr(ls, "write_object", _counting_write)
        out = mc.refresh(str(proj), [], timeout_s=60)
        assert out["fresh"] is True
        assert calls["measure"] == 1 and calls["incr"] == 1
        assert out["scope_diff"]["added"] == ["prod4.gd"]
        # ④ 实际走的通道不被 scope_diff 披露盖掉（LOW 修）
        assert out["executor"]["channel"] == "incremental", \
            out["executor"]
        # 逐记录只处理一次（按对象写次数，不是按调用次数）
        for ident, n in wrote_keys.items():
            assert n == 1, (ident, n)
        # ③ 并入的 test_b：写 1 次（仅 ③；不在 E0，④ 不再写），行/函数
        # 事实已持久化
        B_IDENT = "res://tests/unit/test_b.gd::test_b"
        assert wrote_keys.get(B_IDENT) == 1, wrote_keys
        recs = {r["identity"]: r for r in ls.current_records(str(proj))}
        brec = recs[B_IDENT]
        assert brec["lines"].get("prod4.gd") == [2, 3], "③ 并入持久化"
        assert "prod4.gd::h" in (brec.get("functions") or [])
        # E0 的 test_a：只在 ④ 写 1 次；裁定 F——③ 不并 E0 记录，其记录
        # 无 prod4 行事实（覆盖只能经增量腿重跑进入）
        A_IDENT = "res://tests/unit/test_a.gd::test_a"
        assert wrote_keys.get(A_IDENT) == 1, wrote_keys
        arec = recs[A_IDENT]
        assert arec["lines"].get("prod4.gd") is None, \
            "裁定 F：E0 记录不在 ③ 并入，处理一次"
        # 停用 Gherkin 臂记录零写
        assert all(not i.startswith("gherkin://") for i in wrote_keys), \
            wrote_keys

    def test_scope_recheck_merges_lines_and_keeps_unrelated(
            self, tmp_path, monkeypatch):
        """recheck 正例：登记后文件真实漂移且无记录失配（文件不在任何
        记录 input 里）→ recheck 补测；量到的行并入命中记录（input
        新增 → key 前进），无关记录不变。"""
        from godot_qa_toolkit.attrmap import map_contract as mc
        from godot_qa_toolkit.attrmap import map_generate
        from godot_qa_toolkit.measurement import increment as incr_mod

        monkeypatch.setenv("GQT_MEASUREMENT_GHERKIN_DISABLED", "1")
        proj = _proj(tmp_path)
        self._add_unrelated_test(proj)
        self._new_prod(proj, "prod2.gd")
        self._include(proj, "prod2.gd")
        # 第 1 轮 added：无身份触达 prod2（零行事实并入），仅登记簿记
        calls: dict = {}

        def _phase(root, targets, recipe, *, attribution_out,
                   timeout_s=None, **kw):
            names = [Path(str(t)).as_posix().rsplit("/", 1)[-1]
                     for t in targets]
            assert names == ["prod2.gd"], names
            calls["measure"] = calls.get("measure", 0) + 1
            touched = calls["measure"] >= 2  # 第 2 轮 recheck 才触达
            lines = {"prod2.gd": [2, 3]} if touched else {}
            a_ident = "res://tests/unit/test_a.gd::test_a"
            doc = {
                "schema_version": "test-attribution/7",
                "arms": {
                    "gut_full": {
                        "test_to_lines": {a_ident: dict(lines)}
                        if touched else {},
                        "script_to_lines": {},
                        "test_to_functions": {a_ident: ["prod2.gd::h"]}
                        if touched else {},
                        "script_to_functions": {}},
                    "gherkin": {"feature_to_lines": {},
                                "script_to_lines": {},
                                "feature_to_functions": {},
                                "script_to_functions": {}}},
                "arms_state": {"gut_full": {"state": "valid"},
                               "gherkin": {"state": "disabled"}},
                "target_files": ["prod2.gd"],
                "file_sha256": {"prod2.gd": digest.sha256_file(
                    Path(root) / "prod2.gd")},
                "production_content_sha256": {"prod2.gd": digest.sha256_file(
                    Path(root) / "prod2.gd")},
                "instrumentable_lines": {"prod2.gd": [1, 2, 3, 4]},
            }
            Path(attribution_out).write_text(
                json.dumps(doc, ensure_ascii=False), encoding="utf-8")
            return {"mode": "full"}

        monkeypatch.setattr(map_generate, "measure_map_doc", _phase)
        out = mc.refresh(str(proj), [], timeout_s=60)
        assert out["fresh"] is True
        assert calls["measure"] == 1
        keys_mid = _keys(proj)
        heads_mid = ls.read_heads(str(proj))
        assert "prod2.gd" in heads_mid["target_files"], "登记完成"
        # 真实漂移：prod2.gd 盘上内容变化；无记录以它为 input → 零记录失配
        p2 = proj / "prod2.gd"
        p2.write_text(p2.read_text(encoding="utf-8") + "\n# drift\n",
                      encoding="utf-8")
        st = ledger_gate.records_state(str(proj))
        assert st["targets"]["recheck"] == ["prod2.gd"], st["targets"]
        assert st["fresh"] is False
        assert st["stale_records"] == [], \
            "recheck 判定零记录失配（文件不在任何记录 input 里）"
        assert {m.get("kind") for m in st["mismatches"]} == \
            {"target_diff"}, st["mismatches"]

        def _no_incr(*a, **k):
            raise AssertionError("纯 recheck 不得走增量腿")

        monkeypatch.setattr(incr_mod, "run_attribution_increment", _no_incr)
        out2 = mc.refresh(str(proj), [], timeout_s=60)
        assert out2["fresh"] is True
        assert calls["measure"] == 2, "recheck 补测一次"
        recs = {r["identity"]: r
                for r in ls.current_records(str(proj))}
        arec = recs["res://tests/unit/test_a.gd::test_a"]
        assert arec["lines"].get("prod2.gd") == [2, 3], \
            "recheck 行事实并入"
        assert "prod2.gd" in (arec.get("input_files") or {}), \
            "recheck 后 input 前进"
        assert "prod2.gd::h" in (arec.get("functions") or []), \
            "recheck 函数事实并入（M3）"
        assert arec["key"] != keys_mid[arec["identity"]], \
            "并入后 key 前进（input 集变化）"
        assert _keys(proj)[self.UNRELATED] == keys_mid[self.UNRELATED], \
            "无关记录 key 不变"
        urec = recs[self.UNRELATED]
        assert all(not f.startswith("prod2.gd")
                   for f in (urec.get("functions") or [])), \
            "无关记录 functions 不变"
        heads2 = ls.read_heads(str(proj))
        assert "prod2.gd" in heads2["target_files"], "recheck 不清目标登记"
        assert "prod2.gd" in heads2["instrumentable_lines"]

    def test_scope_recheck_negative_record_mismatch_wins(
            self, tmp_path, monkeypatch):
        """recheck 反例：有记录覆盖的文件内容变化走记录失配（input
        mismatch），不进 recheck。"""
        from godot_qa_toolkit.attrmap import map_generate

        monkeypatch.setenv("GQT_MEASUREMENT_GHERKIN_DISABLED", "1")
        proj = _proj(tmp_path)
        _build(proj)
        pg = proj / "prod.gd"
        pg.write_text(
            "extends Node\nfunc f() -> void:\n\tprint(1)\n\tprint(2)\n",
            encoding="utf-8")
        st = ledger_gate.records_state(str(proj))
        assert st["fresh"] is False
        kinds = {m.get("kind") for m in st["mismatches"]}
        assert any(k in ("input", "content") for k in kinds), st["mismatches"]
        assert st["targets"]["recheck"] == [], st["targets"]
        assert not any(m.get("detail") == "recheck"
                       for m in st["mismatches"])

    def test_scope_invalid_arm_product_named_failure_no_merge(
            self, tmp_path, monkeypatch):
        """臂 invalid 的差集产物具名失败；不并事实、不动簿记。"""
        from godot_qa_toolkit.attrmap import map_contract as mc
        from godot_qa_toolkit.attrmap import map_generate
        from godot_qa_toolkit.map_errors import MapContractError

        monkeypatch.setenv("GQT_MEASUREMENT_GHERKIN_DISABLED", "1")
        proj = _proj(tmp_path)
        _build(proj)
        keys_before = _keys(proj)
        heads_before = ls.read_heads(str(proj))
        self._new_prod(proj, "prod5.gd")
        self._include(proj, "prod5.gd")
        calls: dict = {}
        stub = self._stub_measure(calls, ["prod5.gd"])

        def _invalid(root, targets, recipe, *, attribution_out,
                     timeout_s=None, **kw):
            out = stub(root, targets, recipe,
                       attribution_out=attribution_out,
                       timeout_s=timeout_s, **kw)
            doc = json.loads(Path(attribution_out).read_text(
                encoding="utf-8"))
            doc["arms_state"]["gut_full"] = {
                "state": "invalid", "invalid_reason": "engine boom"}
            Path(attribution_out).write_text(
                json.dumps(doc, ensure_ascii=False), encoding="utf-8")
            return out

        monkeypatch.setattr(map_generate, "measure_map_doc", _invalid)
        with pytest.raises(MapContractError) as ei:
            mc.refresh(str(proj), [], timeout_s=60)
        assert "arm not valid" in str(ei.value), str(ei.value)
        assert _keys(proj) == keys_before, "失败不写记录"
        heads_after = ls.read_heads(str(proj))
        assert heads_after["target_files"] == heads_before["target_files"], \
            "失败不动簿记"
        assert "prod5.gd" not in heads_after["meta"]["file_sha256"]

    def test_scope_invalid_gherkin_active_arm_named_failure(
            self, tmp_path, monkeypatch):
        """Gherkin 未停用时臂闸同样校验该臂：gherkin invalid → 具名
        失败，不并事实、不动簿记（覆盖 _stub_measure_gherkin_active）。"""
        from godot_qa_toolkit.attrmap import map_contract as mc
        from godot_qa_toolkit.attrmap import map_generate
        from godot_qa_toolkit.map_errors import MapContractError

        monkeypatch.delenv("GQT_MEASUREMENT_GHERKIN_DISABLED",
                           raising=False)
        proj = _proj(tmp_path)
        _build(proj)
        keys_before = _keys(proj)
        heads_before = ls.read_heads(str(proj))
        self._new_prod(proj, "prod7.gd")
        self._include(proj, "prod7.gd")
        calls: dict = {}
        stub = self._stub_measure_gherkin_active(calls, ["prod7.gd"])

        def _invalid_gh(root, targets, recipe, *, attribution_out,
                        timeout_s=None, **kw):
            out = stub(root, targets, recipe,
                       attribution_out=attribution_out,
                       timeout_s=timeout_s, **kw)
            doc = json.loads(Path(attribution_out).read_text(
                encoding="utf-8"))
            doc["arms_state"]["gherkin"] = {
                "state": "invalid", "invalid_reason": "gh leg boom"}
            Path(attribution_out).write_text(
                json.dumps(doc, ensure_ascii=False), encoding="utf-8")
            return out

        monkeypatch.setattr(map_generate, "measure_map_doc", _invalid_gh)
        with pytest.raises(MapContractError) as ei:
            mc.refresh(str(proj), [], timeout_s=60)
        assert "gherkin='invalid'" in str(ei.value), str(ei.value)
        assert _keys(proj) == keys_before, "失败不写记录"
        heads_after = ls.read_heads(str(proj))
        assert heads_after["target_files"] == heads_before["target_files"], \
            "失败不动簿记"
        assert "prod7.gd" not in heads_after["meta"]["file_sha256"]

    def test_pure_scope_round_bookkeeping_complete_and_rerun_zero(
            self, tmp_path, monkeypatch):
        """纯差集轮后 heads 簿记完整：target_files/instrumentable_lines/
        meta.file_sha256 完整；calibration 与 meta.increment 不变；
        紧接 refresh+status 零引擎且 fresh。"""
        from godot_qa_toolkit.attrmap import map_contract as mc
        from godot_qa_toolkit.attrmap import map_generate

        monkeypatch.setenv("GQT_MEASUREMENT_GHERKIN_DISABLED", "1")
        proj = _proj(tmp_path)
        _build(proj)
        # 预置非默认 calibration 与 meta.increment（纯差集轮不得清改）
        ls.merge_heads(str(proj), {
            "calibration": {"increments_since_full": 3,
                            "last_full_wall_ts": 1234.5},
            "meta": {"increment": {"mode": "incremental",
                                   "changed_files": {"a.gd": "x"}}}})
        before = ls.read_heads(str(proj))
        calib_before = before["calibration"]
        incr_before = before["meta"]["increment"]
        self._new_prod(proj, "prod6.gd")
        self._include(proj, "prod6.gd")
        calls: dict = {}
        monkeypatch.setattr(map_generate, "measure_map_doc",
                            self._stub_measure(calls, ["prod6.gd"]))
        out = mc.refresh(str(proj), [], timeout_s=60)
        assert out["fresh"] is True
        heads = ls.read_heads(str(proj))
        assert "prod.gd" in heads["target_files"], "旧目标不丢"
        assert "prod6.gd" in heads["target_files"]
        assert "prod.gd" in heads["instrumentable_lines"], "旧插桩行不丢"
        assert "prod6.gd" in heads["instrumentable_lines"]
        assert "prod.gd" in heads["meta"]["file_sha256"], "旧摘要不丢"
        assert "prod6.gd" in heads["meta"]["file_sha256"]
        assert heads["calibration"] == calib_before, \
            "calibration 逐值不变（不得截断清零）"
        assert heads["meta"]["increment"] == incr_before, \
            "meta.increment 不变"
        # 紧接第二次 refresh + status：零引擎且 fresh
        calls2: dict = {}

        def _no(*a, **k):
            calls2["engine"] = calls2.get("engine", 0) + 1
            raise AssertionError("第二轮不得拉起引擎")

        monkeypatch.setattr(map_generate, "measure_map_doc", _no)
        from godot_qa_toolkit.measurement import increment as incr_mod

        monkeypatch.setattr(incr_mod, "run_attribution_increment", _no)
        from godot_qa_toolkit.attrmap import map_status

        st = map_status.status(str(proj), [])
        assert st["fresh"] is True, st["mismatches"]
        out2 = mc.refresh(str(proj), [], timeout_s=60)
        assert out2["fresh"] is True
        assert out2.get("already_fresh") is True
        assert calls2.get("engine", 0) == 0

    def test_scope_removed_excludes_deleted_files(self, tmp_path,
                                                  monkeypatch):
        """§SPEC-007 M14 钉（裁定 C）：``removed`` 只含盘上还在的生产
        ``.gd``——已删登记文件（c_deleted.gd）不得混入；移出但仍在盘的
        b_scope.gd 必须在（对照项，防空集合恒真）；新入 universe 的
        a_new.gd 进 added。过滤条件改 ``if True`` 时 c_deleted 混入即红。"""
        from godot_qa_toolkit.attrmap import ledger_scope

        proj = tmp_path / "proj"
        (proj / "scripts").mkdir(parents=True)
        (proj / "scripts" / "b_scope.gd").write_text(
            "extends Node\n", encoding="utf-8")
        monkeypatch.setattr(ledger_scope, "production_universe",
                            lambda root: ["scripts/a_new.gd"])
        heads = {"target_files": ["scripts/b_scope.gd",
                                  "scripts/c_deleted.gd"]}
        got = ledger_scope.compute_targets(str(proj), heads, {})
        assert got["removed"] == ["scripts/b_scope.gd"], got
        assert got["added"] == ["scripts/a_new.gd"], got
