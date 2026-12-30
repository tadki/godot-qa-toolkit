"""SEE-1813 §SPEC-018 / SEE-1806：回放身份对齐——三层环境子键下的账本新鲜。

判别用例：模拟回放环境与录制值不同（版本升级/换环境）：
- 缺口：未对齐时 ``collect_ledger_record_mismatches`` 把记录判
  ``env_subkey`` 失配（``field=common.godot.version``）与 ``key_mismatch``；
- 修复：``realign_ledger_toolchain``（测试支撑，与地图对齐同一哲学，产
  品代码零改动）按当前三层 provider 重写记录 ``env_subkey``/key、heads
  指针与 heads meta 的 ``report_recipe_hash`` → 判新鲜；
- 三条 c3r6 回放用例在模拟漂移下与真实身份下结果一致（不漂移）。
"""

from __future__ import annotations  # gazelle:include_dep //:cat_tests_all_info

import copy
from pathlib import Path

from godot_qa_toolkit import toolchain_face
from godot_qa_toolkit.attrmap import ledger_ingest as li
from godot_qa_toolkit.attrmap import ledger_key as lk
from godot_qa_toolkit.attrmap import ledger_store as ls
from godot_qa_toolkit.measurement import toolchain as _tc

from tests.support import r6_replay_flow as flow
from tests.support import replay_seam as rs
from tests.unit.test_see1794_ledger_projection import _doc, _proj

RECORDED = "r" * 64
CURRENT = "c" * 64
_orig_inject = _tc.inject_toolchain


def _recorded_provider(root, arm, lane):
    env = copy.deepcopy(
        toolchain_face.env_subkeys(str(root), arm, lane))
    env["common"]["godot"]["version"] = RECORDED
    return env


def _simulate_replay_hash(monkeypatch, proj: Path, value: str) -> None:
    """模拟回放环境的工具链身份：现算 report_recipe_hash 恒为 value。

    两处口径一致覆盖：``toolchain_face.current_report_recipe_hash_cached``
    （读门/freshness 消费）与 ``measurement.toolchain.inject_toolchain``
    的 ``recipe_hash``（``map_decision`` 增量资格 hash_ok 消费）——少其一
    会内部不自洽被判 hash_mismatch_fallback。"""
    monkeypatch.setattr(toolchain_face, "current_report_recipe_hash_cached",
                        lambda root, sel: value)

    def _inject(project_root, recipe):
        out = dict(_orig_inject(project_root, recipe))
        out["recipe_hash"] = value
        return out

    monkeypatch.setattr(_tc, "inject_toolchain", _inject)
    rs._current_toolchain_report_hash(proj)  # 清并预热 map_source lru


def _ledger_recorded(tmp_path) -> Path:
    proj = _proj(tmp_path)
    ident = "res://tests/unit/test_a.gd::test_a"
    doc = _doc(proj, gut_idents=[ident])
    doc["report_recipe_hash"] = RECORDED
    li.ingest_writeback(str(proj), None, doc, frozenset({"gut_full"}),
                        env_subkey_provider=_recorded_provider)
    assert len(ls.read_heads(str(proj))["method_heads"]) == 1
    return proj


def test_simulated_drift_marks_ledger_stale_without_realign(tmp_path,
                                                             monkeypatch):
    proj = _ledger_recorded(tmp_path)
    _simulate_replay_hash(monkeypatch, proj, CURRENT)
    mm = lk.collect_ledger_record_mismatches(str(proj))
    assert mm["fresh"] is False, "缺口：漂移未对齐时记录判失配"
    env = [m for m in mm["mismatches"] if m.get("kind") == "env_subkey"]
    assert {m.get("field") for m in env} == {"common.godot.version"}, env
    assert (env[0].get("expected"), env[0].get("actual")) == (
        RECORDED, toolchain_face.env_subkeys(
            str(proj), "gut_full", "test")["common"]["godot"]["version"])
    kinds = {m.get("kind") for m in mm["mismatches"]}
    assert "key_mismatch" in kinds


def test_realign_ledger_toolchain_makes_records_fresh(tmp_path, monkeypatch):
    proj = _ledger_recorded(tmp_path)
    _simulate_replay_hash(monkeypatch, proj, CURRENT)
    assert lk.collect_ledger_record_mismatches(str(proj))["fresh"] is False
    old_key = next(iter(
        ls.read_heads(str(proj))["method_heads"].values()))
    flow.realign_ledger_toolchain(proj)
    mm = lk.collect_ledger_record_mismatches(str(proj))
    assert mm["fresh"] is True, mm["mismatches"][:3]
    heads = ls.read_heads(str(proj))
    assert heads["meta"]["report_recipe_hash"] == CURRENT
    _ident, key = next(iter(heads["method_heads"].items()))
    assert key != old_key
    obj = ls.read_object(str(proj), key)
    assert obj["env_subkey"] == toolchain_face.env_subkeys(
        str(proj), "gut_full", "test")
    assert obj["key"] == key


def _outcome(case: str, manifest: dict, root: Path) -> str:
    try:
        data = flow.run_case_replay(case, manifest, root / f"{case}-proj",
                                    root / f"{case}-home")
        return repr(("ok", data)).replace(str(root), "{ROOT}")
    except Exception as exc:  # noqa: BLE001 — 两侧对照须保留同一形态
        return repr(("err", type(exc).__name__, str(exc))).replace(
            str(root), "{ROOT}")


def test_c3r6_three_replays_do_not_drift_under_simulated_hash(tmp_path,
                                                              monkeypatch):
    """模拟漂移身份下三条 c3r6 回放成功且结果与录制件 ``case_data``
    逐字段相等（原测试断言面；SEE-1813 第 4 次派单改单侧形态——旧
    「真实 vs 漂移」双侧对照在两边同样报错时会假绿）。"""
    for case in ("case_b", "case_d", "case_e"):
        manifest = flow.load_recording_checked(case)
        with monkeypatch.context() as m:
            _simulate_replay_hash(m, tmp_path, CURRENT)
            data = flow.run_case_replay(
                case, manifest, tmp_path / f"{case}-proj",
                tmp_path / f"{case}-home")
        assert data == manifest["case_data"], \
            f"{case}: 漂移身份下回放结果与录制件 case_data 不一致"
