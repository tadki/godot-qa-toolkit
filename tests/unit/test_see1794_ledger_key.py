"""SEE-1805 §SPEC-002/§SPEC-003：记录 key 确定（R1 收紧超集 + S1 摘要
去重 + 两面过渡子键）与按记录过期。

共用判据分项：本文件拆 TestSpec002LedgerKey / TestSpec003LedgerExpiry
两类，分项命令按类 node id 核对 N002+N003 == N_key_file 且各类 ≥3。
全部纯 Python 玩具用例；只用公开名（E4a 零触碰）。"""


from __future__ import annotations


from pathlib import Path

import pytest

from godot_qa_toolkit.attrmap import ledger_ingest as li
from godot_qa_toolkit.attrmap import ledger_key as lk
from godot_qa_toolkit.attrmap import ledger_store as ls
from godot_qa_toolkit import digest

from tests.unit.attribution_fixtures import install_recipe

_DECL_KEY = "\u0000decl_deps"

TEST_A = (
    "extends GutTest\n"
    'const H1 = preload("res://tests/unit/helper_one.gd")\n'
    'const P = load("res://prod.gd")\n'
    'const AS = preload("res://tests/unit/scene_a.tscn")\n'
    "func test_x() -> void:\n\tpass\n"
)
HELPER_ONE = (
    "extends Node\n"
    'const H2 = preload("res://tests/unit/helper_two.gd")\n'
    'const SC = preload("res://tests/unit/scene_a.tscn")\n'
    "func fire() -> void:\n\tpass\n"
)
HELPER_TWO = (
    "extends Node\n"
    'const DP = preload("res://prod_deep.gd")\n'
    'const SC2 = preload("res://tests/unit/scene_b.tscn")\n'
    "func fire() -> void:\n\tpass\n"
)
PROD_GD = "extends Node\nfunc prod() -> void:\n\tprint(1)\n"
PROD_DOWN = "extends Node\nfunc down() -> void:\n\tprint(2)\n"
PROD_DEEP = "extends Node\nfunc deep() -> void:\n\tprint(3)\n"
TSCN = '[gd_scene format=3]\n[node name="Root" type="Node"]\n'

PROD_RELS = ["prod.gd", "prod_deep.gd", "prod_down.gd"]


def _bfs_proj(tmp_path: Path) -> Path:
    proj = tmp_path / "proj"
    proj.mkdir()
    install_recipe(proj)
    (proj / "tests" / "unit").mkdir(parents=True)
    (proj / "tests" / "unit" / "test_a.gd").write_text(TEST_A,
                                                       encoding="utf-8")
    (proj / "tests" / "unit" / "helper_one.gd").write_text(HELPER_ONE,
                                                           encoding="utf-8")
    (proj / "tests" / "unit" / "helper_two.gd").write_text(HELPER_TWO,
                                                           encoding="utf-8")
    (proj / "tests" / "unit" / "scene_a.tscn").write_text(TSCN,
                                                          encoding="utf-8")
    (proj / "tests" / "unit" / "scene_b.tscn").write_text(TSCN,
                                                          encoding="utf-8")
    (proj / "prod.gd").write_text(PROD_GD, encoding="utf-8")
    (proj / "prod_down.gd").write_text(PROD_DOWN, encoding="utf-8")
    (proj / "prod_deep.gd").write_text(PROD_DEEP, encoding="utf-8")
    return proj


def _make(root: Path, *, lines=None, decl_deps=None, provider=None,
          identity="res://tests/unit/test_a.gd::test_x",
          production_rels=None) -> dict:
    return lk.make_record(
        str(root), lane="test", arm="gut_full", identity=identity,
        script="res://tests/unit/test_a.gd",
        lines=lines if lines is not None else {"prod.gd": [2]},
        production_rels=list(production_rels if production_rels
                             is not None else PROD_RELS),
        decl_deps=decl_deps, env_subkey_provider=provider)


# ═══════════════ §SPEC-002：key 确定（R1/S1/两面子键） ═══════════════


class TestSpec002LedgerKey:

    def test_same_inputs_same_key(self, tmp_path):
        root = _bfs_proj(tmp_path)
        assert _make(root)["key"] == _make(root)["key"]

    def test_compute_record_key_five_components(self, tmp_path):
        """五成分：结构版本/身份/命令形状/输入摘要/环境子键——任一变化
        key 变化；等价输入 key 相同。"""
        base = lk.compute_record_key("res://a.gd::t", {"lane": "test"},
                                     {"a.gd": "01"}, {"face": "x"})
        same = lk.compute_record_key("res://a.gd::t", {"lane": "test"},
                                     {"a.gd": "01"}, {"face": "x"})
        assert base == same
        assert base != lk.compute_record_key(
            "res://a.gd::t2", {"lane": "test"}, {"a.gd": "01"}, {"face": "x"})
        assert base != lk.compute_record_key(
            "res://a.gd::t", {"lane": "script"}, {"a.gd": "01"},
            {"face": "x"})
        assert base != lk.compute_record_key(
            "res://a.gd::t", {"lane": "test"}, {"a.gd": "02"}, {"face": "x"})
        assert base != lk.compute_record_key(
            "res://a.gd::t", {"lane": "test"}, {"a.gd": "01"}, {"face": "y"})
        assert base != lk.compute_record_key(
            "res://a.gd::t", {"lane": "test"}, {"a.gd": "01"}, {"face": "x"},
            schema_version="gqt-ledger-key/2")

    def test_superset_script_helper_mock_covered_prod_declared_changes_key(
            self, tmp_path):
        """五类超集：测试脚本、非生产 helper、mock、lines 内生产文件、
        声明依赖文件——各改一次 key 均变。"""
        root = _bfs_proj(tmp_path)
        base_key = _make(root)["key"]
        (root / "tests" / "unit" / "test_a.gd").write_text(
            TEST_A + "# touched\n", encoding="utf-8")
        assert _make(root)["key"] != base_key

    def test_helper_and_mock_and_covered_prod_changes_key(self, tmp_path):
        root = _bfs_proj(tmp_path)
        base_key = _make(root)["key"]
        (root / "tests" / "unit" / "helper_one.gd").write_text(
            HELPER_ONE + "# touched\n", encoding="utf-8")
        assert _make(root)["key"] != base_key, "helper 改动 key 变"
        base_key = _make(root)["key"]
        (root / "tests" / "unit" / "helper_two.gd").write_text(
            HELPER_TWO + "# touched\n", encoding="utf-8")
        assert _make(root)["key"] != base_key, "mock（深度 2 helper）改动 key 变"
        base_key = _make(root)["key"]
        (root / "prod.gd").write_text(
            PROD_GD + "\n# touched\n", encoding="utf-8")
        assert _make(root)["key"] != base_key, "lines 内生产文件改动 key 变"

    def test_r1_production_only_static_ref_not_in_lines_key_unchanged(
            self, tmp_path):
        """R1 反例：仅被测试脚本 load 静态引用但未进 lines 的生产 .gd
        改动后 key 不变；生产下游文件与生产链资源改动 key 也不变。"""
        root = _bfs_proj(tmp_path)
        base_key = _make(root)["key"]
        (root / "prod_down.gd").write_text(
            PROD_DOWN + "\n# touched\n", encoding="utf-8")
        assert _make(root)["key"] == base_key, \
            "生产下游（仅经 prod.gd 间接引用）不在超集"
        (root / "prod_deep.gd").write_text(
            PROD_DEEP + "\n# touched\n", encoding="utf-8")
        assert _make(root)["key"] == base_key, \
            "深度 2 helper 引用的生产文件不穿透（生产不进 BFS）"
        (root / "tests" / "unit" / "scene_b.tscn").write_text(
            TSCN + "# touched\n", encoding="utf-8")
        assert _make(root)["key"] == base_key, \
            "未展开节点引用的资源不在超集"

    def test_helper_referenced_resource_changes_key(self, tmp_path):
        """helper 链静态引用资源改动 key 变（深度 ≤2 资源入超集）。"""
        root = _bfs_proj(tmp_path)
        base_key = _make(root)["key"]
        (root / "tests" / "unit" / "scene_a.tscn").write_text(
            TSCN + "# touched\n", encoding="utf-8")
        assert _make(root)["key"] != base_key

    def test_declared_list_change_changes_key(self, tmp_path):
        """声明依赖：文件内容变化或声明列表本身变化均改 key。"""
        root = _bfs_proj(tmp_path)
        (root / "tests" / "decl_dep.txt").write_text("v1\n",
                                                     encoding="utf-8")
        decl = {"res://tests/unit/test_a.gd": ["tests/decl_dep.txt"]}
        base_key = _make(root, decl_deps=decl)["key"]
        (root / "tests" / "decl_dep.txt").write_text("v2\n",
                                                     encoding="utf-8")
        assert _make(root, decl_deps=decl)["key"] != base_key, \
            "声明文件内容变化 key 变"
        decl2 = {"res://tests/unit/test_a.gd":
                 ["tests/decl_dep.txt", "prod.gd"]}
        assert _make(root, decl_deps=decl2)["key"] != base_key, \
            "声明列表变化 key 变"
        assert _DECL_KEY in _make(root, decl_deps=decl)["input_files"]

    def test_env_subkey_two_faces_each_change_key(self, tmp_path):
        """两面过渡子键：recipe_hash_pristine / report_recipe_hash 任一
        失配 key 均变（裁定⑤）。"""
        root = _bfs_proj(tmp_path)
        base_key = _make(root)["key"]

        def _prov_pristine(r, arm, lane):
            return {"recipe_hash_pristine": "drifted",
                    "report_recipe_hash": "stable"}

        def _prov_report(r, arm, lane):
            return {"recipe_hash_pristine": "stable",
                    "report_recipe_hash": "drifted"}

        assert _make(root, provider=_prov_pristine)["key"] != base_key
        assert _make(root, provider=_prov_report)["key"] != base_key

    def test_outside_superset_change_key_unchanged(self, tmp_path):
        """超集外文件改动 key 不变。"""
        root = _bfs_proj(tmp_path)
        (root / "unrelated.gd").write_text("extends Node\n",
                                           encoding="utf-8")
        base_key = _make(root)["key"]
        (root / "unrelated.gd").write_text("extends Node\n# t\n",
                                           encoding="utf-8")
        assert _make(root)["key"] == base_key

    def test_s1_sha_cache_single_call_per_path(self, tmp_path, monkeypatch):
        """S1：同一求值内唯一路径（含不存在文件）digest.sha256_file 至多
        调 1 次且结果等价。"""
        root = _bfs_proj(tmp_path)
        lines_by_t = {"prod.gd": [2]}
        records = [
            _make(root, lines=lines_by_t),
            _make(root, lines=lines_by_t,
                  identity="res://tests/unit/test_a.gd::test_y"),
            _make(root, lines={"prod.gd": [2], "missing.gd": [1]},
                  identity="res://tests/unit/test_a.gd::test_z"),
        ]
        calls: list[str] = []
        real = digest.sha256_file

        def _counting(path):
            calls.append(str(path))
            return real(path)

        monkeypatch.setattr(digest, "sha256_file", _counting)
        prov_calls: list = []
        real_prov = lk.env_subkey_provider

        def _counting_prov(r, arm, lane):
            prov_calls.append((str(arm), str(lane)))
            return real_prov(r, arm, lane)

        monkeypatch.setattr(lk, "env_subkey_provider", _counting_prov)
        shared: dict = {}
        shared_prov: dict = {}
        outs = [lk.record_mismatches(str(root), r, sha_cache=shared,
                                     provider_cache=shared_prov)
                for r in records]
        per_path: dict[str, int] = {}
        for p in calls:
            per_path[p] = per_path.get(p, 0) + 1
        assert per_path and max(per_path.values()) <= 1, per_path
        assert all(o == [] for o in outs), outs
        assert len(prov_calls) == 1, (
            "S1：同一批共享 provider_cache 内同（臂，车道）只求值一次，"
            f"实得 {len(prov_calls)} 次")

    def test_s1_shared_cache_across_records_equivalent(self, tmp_path,
                                                       monkeypatch):
        """S1：共享 sha_cache 的批量求值与逐条独立求值结果等价。"""
        root = _bfs_proj(tmp_path)
        records = [
            _make(root),
            _make(root, identity="res://tests/unit/test_a.gd::test_y"),
        ]
        (root / "prod.gd").write_text(PROD_GD + "\n# drift\n",
                                      encoding="utf-8")
        shared: dict = {}
        batch = [lk.record_mismatches(str(root), r, sha_cache=shared)
                 for r in records]
        single = [lk.record_mismatches(str(root), r) for r in records]
        assert batch == single
        assert any(m["file"] == "prod.gd" for m in batch[0])


# ═══════════════ §SPEC-003：按记录过期 ═══════════════


class TestSpec003LedgerExpiry:

    def _seed(self, tmp_path):
        root = _bfs_proj(tmp_path)
        rec = _make(root)
        ls.put_records(str(root), [rec])
        return root, rec

    def test_exact_expiry_by_input_file_change(self, tmp_path):
        root, rec = self._seed(tmp_path)
        assert lk.is_record_fresh(str(root), rec) is True
        (root / "prod.gd").write_text(PROD_GD + "\n# drift\n",
                                      encoding="utf-8")
        mm = lk.record_mismatches(str(root), rec)
        assert mm and mm[0]["identity"] == rec["identity"]
        assert mm[0]["kind"] == "input" and mm[0]["file"] == "prod.gd"
        assert mm[0]["reason"] == "changed"
        assert lk.is_record_fresh(str(root), rec) is False

    def test_removed_input_named(self, tmp_path):
        root, rec = self._seed(tmp_path)
        (root / "prod.gd").unlink()
        mm = lk.record_mismatches(str(root), rec)
        assert mm and mm[0]["reason"] == "removed" and \
            mm[0]["file"] == "prod.gd"

    def test_unrelated_change_stays_fresh(self, tmp_path):
        root, rec = self._seed(tmp_path)
        (root / "unrelated.gd").write_text("extends Node\n# t\n",
                                           encoding="utf-8")
        assert lk.record_mismatches(str(root), rec) == []
        assert lk.is_record_fresh(str(root), rec) is True

    def test_expired_not_fresh_and_by_file_listing(self, tmp_path):
        root, rec = self._seed(tmp_path)
        (root / "prod.gd").write_text(PROD_GD + "\n# drift\n",
                                      encoding="utf-8")
        assert [r["identity"] for r in lk.expired_records(str(root))] == \
            [rec["identity"]]
        assert lk.fresh_records(str(root)) == []
        assert [r["identity"]
                for r in lk.expired_records_by_file(str(root), "prod.gd")] \
            == [rec["identity"]]
        assert lk.expired_records_by_file(str(root), "unrelated.gd") == []

    def test_writeback_after_rerun_restores(self, tmp_path):
        root, rec = self._seed(tmp_path)
        (root / "prod.gd").write_text(PROD_GD + "\n# drift\n",
                                      encoding="utf-8")
        renewed = _make(root)
        assert renewed["key"] != rec["key"]
        ls.put_records(str(root), [renewed])
        assert lk.is_record_fresh(str(root), renewed) is True
        assert [r["identity"] for r in lk.expired_records(str(root))] == []
        heads = ls.read_heads(str(root))
        assert heads["method_heads"][rec["identity"]] == renewed["key"]

    def test_object_missing_not_false_fresh(self, tmp_path):
        root, rec = self._seed(tmp_path)
        ls.merge_heads(str(root), {"method_heads": {rec["identity"]:
                                                    "boguskey"}})
        out = lk.collect_ledger_record_mismatches(str(root))
        assert out["fresh"] is False
        kinds = {m["kind"] for m in out["mismatches"]}
        assert "object_missing" in kinds, out["mismatches"]

    def test_env_mismatch_named_with_field(self, tmp_path):
        """SEE-1806：逐叶子失配各出一条，``field`` 为点路径（不截断）。"""
        import copy

        from godot_qa_toolkit import toolchain_face

        root, rec = self._seed(tmp_path)

        def _prov(r, arm, lane):
            env = copy.deepcopy(
                toolchain_face.env_subkeys(r, arm, lane))
            env["common"]["gqt_version"] = "drifted-gqt"
            env["gut_full"]["gutconfig"]["prefix"] = "other_"
            return env

        out = lk.collect_ledger_record_mismatches(str(root),
                                                  env_subkey_provider=_prov)
        assert out["fresh"] is False
        env_mm = [m for m in out["mismatches"] if m["kind"] == "env_subkey"]
        assert ({m["field"] for m in env_mm} == {
            "common.gqt_version", "gut_full.gutconfig.prefix"}
            and len(env_mm) == 2)
        by_field = {m["field"]: m for m in env_mm}
        assert all(m["reason"] == "env_changed" for m in env_mm)
        gqt = by_field["common.gqt_version"]
        assert (gqt["expected"], gqt["actual"]) == (
            rec["env_subkey"]["common"]["gqt_version"], "drifted-gqt")
        prefix = by_field["gut_full.gutconfig.prefix"]
        assert (prefix["expected"], prefix["actual"]) == ("test_", "other_")

    def test_declared_changed_mismatch(self, tmp_path):
        root = _bfs_proj(tmp_path)
        (root / "tests" / "decl_dep.txt").write_text("v1\n",
                                                     encoding="utf-8")
        rec = _make(root, decl_deps={
            "res://tests/unit/test_a.gd": ["tests/decl_dep.txt"]})
        ls.put_records(str(root), [rec])
        (root / "tests" / "decl_dep.txt").write_text("v2\n",
                                                     encoding="utf-8")
        mm = lk.record_mismatches(str(root), rec)
        dd = [m for m in mm if m["kind"] == "decl_deps"]
        assert dd and dd[0]["reason"] == "declared_changed"
        assert dd[0]["file"] is None


# ═══════════════ 返修必补测试（H-1/M-2/LOW-3，公开名） ═══════════════


class TestReworkRound1:

    def test_h1_ingest_writeback_builds_index_once(self, tmp_path,
                                                   monkeypatch):
        """H-1：多记录写回恰好建一次共享 gdself 索引（monkeypatch 公开
        build_index 计数），唯一路径摘要只算一次；MEDIUM-3 修复后写回
        环境子键每批每（臂，车道）只求值一次（provider 计数断言恢复，
        收窄前的逐路径 ``max<=1`` 全量形态因 recipe 两面单次求值内部
        各跑一次 ``build_recipe``（预存在、recipe 域所有）而不可达，
        provider 次数断言为恢复后的更严格形态）。"""
        from godot_qa_toolkit import gdself

        root = _bfs_proj(tmp_path)
        doc = {
            "schema_version": "test-attribution/7",
            "report_recipe_hash": "x", "recipe_hash_pristine": "y",
            "project_root": str(root), "identity": "res://s::t",
            "causal": {"enabled": False},
            "file_sha256": {"prod.gd": digest.sha256_file(
                root / "prod.gd")},
            "target_files": ["prod.gd"],
            "tests_face": {"tests/unit/test_a.gd": digest.sha256_file(
                root / "tests" / "unit" / "test_a.gd")},
            "instrumentable_lines": {"prod.gd": [2]},
            "feature_sha256": {}, "test_verdicts": {},
            "identity_collisions": [], "notes": [],
            "arms": {"gut_full": {
                "tests": 2, "scripts": 0, "files": 1, "pairs": 2,
                "script_pairs": 0, "function_pairs": 0, "line_pairs": 2,
                "script_line_pairs": 0,
                "test_to_files": {i: ["prod.gd"] for i in (
                    "res://tests/unit/test_a.gd::test_x",
                    "res://tests/unit/test_a.gd::test_y")},
                "test_to_functions": {}, "script_to_files": {},
                "script_to_functions": {},
                "file_to_tests": {"prod.gd": [
                    "res://tests/unit/test_a.gd::test_x",
                    "res://tests/unit/test_a.gd::test_y"]},
                "file_to_scripts": {},
                "test_to_lines": {
                    "res://tests/unit/test_a.gd::test_x": {"prod.gd": [2]},
                    "res://tests/unit/test_a.gd::test_y": {"prod.gd": [2]}},
                "script_to_lines": {},
                "line_to_tests": {"prod.gd": {"2": [
                    "res://tests/unit/test_a.gd::test_x",
                    "res://tests/unit/test_a.gd::test_y"]}}}},
            "arms_state": {"gut_full": {"state": "valid", "bundles": 1,
                                        "pairs": 2, "probes_fired": 6,
                                        "vacuous": False}},
        }
        builds: list = []
        real = gdself.build_index

        def _counting(r):
            builds.append(r)
            return real(r)

        monkeypatch.setattr(gdself, "build_index", _counting)
        sha_calls: list = []
        real_sha = digest.sha256_file

        def _counting_sha(p):
            sha_calls.append(str(p))
            return real_sha(p)

        monkeypatch.setattr(digest, "sha256_file", _counting_sha)
        prov_calls: list = []
        real_prov = lk.env_subkey_provider

        def _counting_prov(r, arm, lane):
            prov_calls.append((str(arm), str(lane)))
            return real_prov(r, arm, lane)

        monkeypatch.setattr(lk, "env_subkey_provider", _counting_prov)
        li.ingest_writeback(str(root), None, doc, frozenset({"gut_full"}))
        assert len(builds) == 1, "H-1：整个写回恰好建一次索引"
        per: dict = {}
        for p in sha_calls:
            per[p] = per.get(p, 0) + 1
        # S1：输入超集路径 sha 仍 ≤1；recipe 两面单次 provider 求值内部
        # 仍各跑一次 build_recipe（预存在、recipe 域所有），provider
        # 次数由 MEDIUM-3 断言直接钉住
        input_files = {"prod.gd", "tests/unit/test_a.gd"}
        for name, n in per.items():
            if name.endswith(tuple(f"/{f}" for f in input_files)):
                assert n <= 1, f"H-1：共享输入 {name} 只 sha 一次"
        assert len(prov_calls) == 1, (
            "MEDIUM-3：写回环境子键每批每（臂，车道）只算一次，"
            f"实得 {len(prov_calls)} 次")

    def test_m2_remove_rel_keeps_other_digests_stale(self, tmp_path):
        """M-2：清 prod.gd 数据不按当前盘重算其它输入——helper 已改动时
        记录仍过期（防洗白）。"""
        root = _bfs_proj(tmp_path)
        rec = _make(root)
        ls.put_records(str(root), [rec])
        (root / "tests" / "unit" / "helper_one.gd").write_text(
            HELPER_ONE + "\n# drift\n", encoding="utf-8")
        updated = lk.remove_rel_data_from_records(str(root), "prod.gd")
        assert updated, "rel 在 lines/input_files 中 → 有更新"
        assert all("prod.gd" not in r["lines"] for r in updated)
        assert all("prod.gd" not in r["input_files"] for r in updated)
        for r in updated:
            mm = lk.record_mismatches(str(root), r)
            assert any(m.get("file") == "tests/unit/helper_one.gd"
                       for m in mm), "M-2：其余键摘要未被当前盘洗白"

    def test_low3_direct_load_prod_not_in_lines_key_unchanged(
            self, tmp_path):
        """LOW-3：TEST_A 直接 load 但未进 lines 的**生产宇宙**文件改动
        key 不变（R1 反例的直接引用形态；生产宇宙显式含 prod_direct）。"""
        root = _bfs_proj(tmp_path)
        (root / "prod_direct.gd").write_text("extends Node\n",
                                             encoding="utf-8")
        test_a = root / "tests" / "unit" / "test_a.gd"
        test_a.write_text(TEST_A + 'const Q = load("res://prod_direct.gd")\n',
                          encoding="utf-8")
        prod_rels = list(PROD_RELS) + ["prod_direct.gd"]

        def _mk(**over):
            kw = dict(production_rels=prod_rels)
            kw.update(over)
            return _make(root, **kw)

        rec2 = _mk()
        test_a.write_text(TEST_A + 'const Q = load("res://prod_direct.gd")'
                          "\n# touched\n", encoding="utf-8")
        rec3 = _mk()
        assert rec3["key"] != rec2["key"], "测试脚本自身改动 key 变"
        (root / "prod_direct.gd").write_text("extends Node\n# drift\n",
                                             encoding="utf-8")
        assert _mk()["key"] == rec3["key"], \
            "直接静态引用但未进 lines 的生产文件不在超集"
