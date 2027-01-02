"""SEE-1813 §SPEC-013 harden：注入变异存活收敛补测（R1b/R1d/S1d/R2c/
R2c2/R3d/R3e/R5b/R5e）。全部公开名打桩，夹具复用既有判据模块助手。"""


from __future__ import annotations

import json
from pathlib import Path

import pytest

from godot_qa_toolkit.attrmap import ledger_ingest as li
from godot_qa_toolkit.attrmap import ledger_key as lk
from godot_qa_toolkit.attrmap import ledger_query as lq
from godot_qa_toolkit.attrmap import ledger_store as ls
from godot_qa_toolkit.attrmap import map_contract as mc
from godot_qa_toolkit import digest
from godot_qa_toolkit.map_errors import MapContractError

from tests.unit.test_see1794_ledger_key import (
    PROD_GD,
    TEST_A,
    TSCN,
    _bfs_proj,
    _make,
)
from tests.unit.test_see1794_ledger_read_api import (
    HELPER_GD,
    _build_ledger,
    _fresh_doc,
    _proj,
)


class TestHardenRound1:
    """§SPEC-013 变异战役存活收敛（每条对应一个存活位点）。"""

    def test_r1_gut_test_script_not_collected_as_helper(self, tmp_path):
        """R1：GUT 可执行测试脚本（``gut_test`` 标记）不被 helper BFS
        收集——测试脚本引用的另一测试脚本不入超集（自身记录承载）。"""
        root = _bfs_proj(tmp_path)
        (root / "tests" / "unit" / "test_b.gd").write_text(
            "extends GutTest\nfunc test_b() -> void:\n\tpass\n",
            encoding="utf-8")
        test_a = root / "tests" / "unit" / "test_a.gd"
        test_a.write_text(
            TEST_A + 'const TB = preload("res://tests/unit/test_b.gd")\n',
            encoding="utf-8")
        rec = _make(root)
        assert "tests/unit/test_b.gd" not in rec["input_files"]
        base_key = rec["key"]
        (root / "tests" / "unit" / "test_b.gd").write_text(
            "extends GutTest\nfunc test_b() -> void:\n\tpass\n# drift\n",
            encoding="utf-8")
        assert _make(root)["key"] == base_key, \
            "GUT 测试脚本不入其它记录超集（改动不影响引用方 key）"

    def test_r1_resource_behind_production_not_in_superset(self, tmp_path):
        """SEE-1823 D-001 窄口径豁免：生产代码 preload 的一层资源纳入
        记录输入超集（原 R1「资源不沿生产下钻」字面限制已由 Owner 裁决
        豁免；继续下钻与非 lines 生产引用仍不入超集）。"""
        root = _bfs_proj(tmp_path)
        (root / "scene_prod.tscn").write_text(TSCN, encoding="utf-8")
        (root / "prod.gd").write_text(
            PROD_GD + 'const PR = preload("res://scene_prod.tscn")\n',
            encoding="utf-8")
        rec = _make(root)
        assert "scene_prod.tscn" in rec["input_files"]
        base_key = rec["key"]
        (root / "scene_prod.tscn").write_text(TSCN + "# drift\n",
                                              encoding="utf-8")
        assert _make(root)["key"] != base_key, \
            "生产代码 preload 的一层资源改动 key 变（D-001 窄口径豁免）"

    def test_s1_read_gate_scan_shares_sha_cache(self, tmp_path,
                                                monkeypatch):
        """S1：读门扫描（``collect_ledger_record_mismatches``）唯一局部
        缓存贯穿全部记录——共享输入只查盘摘要一次。"""
        root = _bfs_proj(tmp_path)
        ls.put_records(str(root), [
            _make(root),
            _make(root, identity="res://tests/unit/test_a.gd::test_y"),
        ])
        calls: list[str] = []
        real = digest.sha256_file

        def _counting(path):
            calls.append(str(path))
            return real(path)

        monkeypatch.setattr(digest, "sha256_file", _counting)
        out = lk.collect_ledger_record_mismatches(str(root))
        assert out["fresh"] is True, out["mismatches"]
        per: dict = {}
        for p in calls:
            per[p] = per.get(p, 0) + 1
        assert per and max(per.values()) <= 1, per

    def test_default_env_subkey_provider_carries_three_layers(self, tmp_path):
        """SEE-1806：默认 ``env_subkey_provider`` 经 ``toolchain_face``
        公开薄包装返回三层子键（common + 本臂层）。"""
        from godot_qa_toolkit import toolchain_face

        root = str(Path(_bfs_proj(tmp_path)).resolve())
        env = lk.env_subkey_provider(root, "gut_full", "test")
        assert env == toolchain_face.env_subkeys(root, "gut_full", "test")
        assert set(env) == {"common", "gut_full"}, env
        # D-013（Owner 裁决 D）：公共层不再含工具代码摘要
        assert set(env["common"]) == {"godot", "gqt_version", "autoloads"}
        gherkin = lk.env_subkey_provider(root, "gherkin", "test")
        assert gherkin == toolchain_face.env_subkeys(root, "gherkin", "test")
        assert set(gherkin) == {"common", "gherkin"}, gherkin
        assert gherkin["common"] == env["common"]

    def test_export_legacy_map_stale_records_no_write(self, tmp_path,
                                                      monkeypatch):
        """R3 自守：``export_legacy_map`` 账本记录不新鲜 → 返回 None 且
        绝不写/改 ``attribution-map.json``（哨兵字节不变）。"""
        from godot_qa_toolkit.attrmap import ledger_projection as lp

        monkeypatch.setenv("GQT_MEASUREMENT_GHERKIN_DISABLED", "1")
        proj = _proj(tmp_path)
        doc = _fresh_doc(proj)
        _build_ledger(proj, doc)
        target = proj / ".qa-cache" / "attribution-map.json"
        sentinel = target.read_bytes()
        (proj / "tests" / "unit" / "helper_0.gd").write_text(
            HELPER_GD + "\n# drift\n", encoding="utf-8")
        assert lp.export_legacy_map(str(proj)) is None
        assert target.read_bytes() == sentinel, "非 fresh 导出改写了旧图"
        (proj / "tests" / "unit" / "helper_0.gd").write_text(
            HELPER_GD, encoding="utf-8")
        assert lp.export_legacy_map(str(proj)) == str(target)
        assert target.read_bytes() != sentinel

    def test_r3_full_arms_complete_no_second_full_rebuild(
            self, tmp_path, monkeypatch):
        """SEE-1806：原生账本逐记录判据下，mc.refresh 单次建账即 fresh，
        不走旧 measure_map_doc 兜底、无二次全量兜底重建。"""
        from godot_qa_toolkit.attrmap import ledger_gate, ledger_writeback as lwb
        from godot_qa_toolkit.attrmap import map_generate
        from godot_qa_toolkit.measurement import ledger_legs
        from tests.support import ledger_seed as seed

        monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
        seed.install_fake_env(monkeypatch)
        monkeypatch.delenv("GQT_MEASUREMENT_GHERKIN_DISABLED", raising=False)
        proj = seed.make_project(tmp_path, "proj", features=())
        calls = {"measure": 0}

        def _no_legacy_measure(*a, **kw):
            raise AssertionError("不得回退旧 measure_map_doc 建图")

        real_wb = lwb.ingest_probe_facts

        def _count_wb(*a, **kw):
            calls["measure"] += 1
            return real_wb(*a, **kw)

        fake = seed.FakeLegRunner(lines={"prod.gd": [2]})
        monkeypatch.setattr(ledger_legs, "LedgerLegRunner", lambda: fake)
        monkeypatch.setattr(map_generate, "measure_map_doc", _no_legacy_measure)
        monkeypatch.setattr(lwb, "ingest_probe_facts", _count_wb)
        seed.install_no_map_perf_wrap(monkeypatch)
        out = mc.refresh(str(proj), [], timeout_s=60)
        assert out["fresh"] is True
        assert "ledger_fallback" not in out
        assert calls["measure"] == 1, calls
        assert ledger_gate.records_state(str(proj))["fresh"] is True

    def test_select_tests_excludes_other_file_mismatches(self, tmp_path):
        """R5：``expired_unfilled`` 只收本次变更文件失配的记录——其它
        文件失配不混入（changed_files=[] 时应为空）。"""
        proj = _proj(tmp_path)
        doc = _fresh_doc(proj)
        _build_ledger(proj, doc)
        (proj / "prod.gd").write_text(
            "extends Node\nfunc f() -> void:\n\tprint(3)\n",
            encoding="utf-8")
        out = lq.select_tests(str(proj), changed_files=[])
        assert out["expired_unfilled"] == [], out["expired_unfilled"]

    def test_remove_rel_recomputes_key_record_self_consistent(
            self, tmp_path):
        """R5/M-2：剔除记录内文件后 key 按保留摘要重算——无其它漂移时
        记录仍自洽新鲜，指针指向重算后的新对象。"""
        root = _bfs_proj(tmp_path)
        rec = _make(root)
        ls.put_records(str(root), [rec])
        updated = lk.remove_rel_data_from_records(str(root), "prod.gd")
        assert updated
        for r in updated:
            assert lk.record_mismatches(str(root), r) == []
        heads = ls.read_heads(str(root))
        for r in updated:
            assert heads["method_heads"].get(r["identity"]) == r["key"]

    def test_records_from_arm_gherkin_disk_feature_rels_fallback(
            self, tmp_path):
        """R5/H-2：``records_from_arm`` 未传 ``feature_rels`` 时按盘一次
        反查——Gherkin 记录 ``feature_path``/``script`` 正确。"""
        proj = _proj(tmp_path)
        feat_dir = proj / "addons" / "gqt_gherkin" / "features"
        feat_dir.mkdir(parents=True, exist_ok=True)
        (feat_dir / "demo.feature").write_text(
            "Feature: demo\n  Scenario: s0\n", encoding="utf-8")
        payload = {
            "test_to_lines": {"gherkin://feature/demo::s0":
                              {"prod.gd": [2]}},
            "script_to_lines": {},
            "test_to_functions": {},
            "script_to_functions": {},
        }
        recs = li.records_from_arm(
            str(proj), "gherkin", payload,
            verdicts={"gherkin://feature/demo::s0": {"verdict": "green"}})
        rec = [r for r in recs
               if r["identity"] == "gherkin://feature/demo::s0"][0]
        assert rec["feature_path"] == \
            "addons/gqt_gherkin/features/demo.feature"
        assert rec["script"] == \
            "res://addons/gqt_gherkin/features/demo.feature"

    def test_fake_godot_forensics_follows_exec_root(self, tmp_path):
        """LOW-3：canonical 替身取证按执行根（``--path`` 槽）而非构造根
        （DEF-4 保真度契约）——插桩文本、project.godot、flusher 在场性
        与 sink 落点全部取自 ``--path`` 指向的执行根。"""
        import subprocess as sp

        from tests.support.canonical_report import FakeGodot

        root = tmp_path / "proj"
        slot = tmp_path / "slot"
        (root / "src_game").mkdir(parents=True)
        (root / "project.godot").write_text(
            'config_version=5\nconfig/name="root-proj"\n',
            encoding="utf-8")
        # 构造根保持未插桩原文（无探针标记、无 sink 名、无 flusher）
        (root / "src_game" / "cell.gd").write_text(
            "extends Node\nfunc fire() -> void:\n\tprint(1)\n",
            encoding="utf-8")
        (slot / "src_game").mkdir(parents=True)
        (slot / "tests").mkdir(parents=True)
        (slot / "addons").mkdir(parents=True)
        (slot / "project.godot").write_text(
            'config_version=5\nconfig/name="slot-proj"\n',
            encoding="utf-8")
        (slot / "addons" / "gqt_cov_flusher.gd").write_text(
            "extends Node\n", encoding="utf-8")
        (slot / "src_game" / "cell.gd").write_text(
            "extends Node\n"
            'const SINK = "qa-coverage-hits-11111111-22222222.txt"\n'
            "func fire() -> void:\n"
            "\t__qa_cov_probe_0()\n"
            "\t__qa_cov_probe_1()\n"
            "\t__qa_cov_probe_2()\n",
            encoding="utf-8")
        (slot / "tests" / "test_x.gd").write_text(
            "extends GutTest\nfunc test_x() -> void:\n\tpass\n",
            encoding="utf-8")
        xdg = tmp_path / "xdg"
        fake = FakeGodot(root)
        argv = ["godot", "--path", str(slot), "-s",
                "addons/gut/gut_cmdln.gd", "-gexit"]
        fake.__call__(argv, env={"XDG_DATA_HOME": str(xdg)})
        assert fake.pg_at_gut and "slot-proj" in fake.pg_at_gut[0], \
            "project.godot 取证按执行根"
        assert fake.flusher_at_gut == [True], "flusher 在场性按执行根"
        sinks = sorted((xdg / "godot" / "app_userdata" / "slot-proj")
                       .glob("qa-coverage-hits-*.txt"))
        assert [p.name for p in sinks] == \
            ["qa-coverage-hits-11111111-22222222.txt"], \
            "sink 按执行根插桩文本里的 sink 名落点"
        assert sinks and sinks[0].read_text(encoding="utf-8") == \
            "0\n1\n2\n", "探针点数取自执行根插桩文本"
        assert not list((xdg / "godot" / "app_userdata").glob(
            "root-proj/**")), "构造根不被取证"
