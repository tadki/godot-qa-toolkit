"""SEE-1645 C3-R19：Leader 复核 C3-R18 半成品（`4d8cb1b`）退回的 P1–P5
产品侧缺陷常驻回归（P6–P8 由产品文案/夹具随本轮修复与结构脚本覆盖）。

- P1：地图已新鲜时 `refresh()` 走锁内复检即返回，不再因函数内后置
  import 让 `map_path` 成为未绑定局部名（UnboundLocalError 裸 traceback）。
- P2：`measure map-update` 不带任何路径参数即可完成一次续新，输出
  `mode`（create/increment/full/fresh）与 `already_fresh`；处理函数从
  `.mutation.*` 正确导入，续新失败出具名 JSON。
- P3：覆盖前置过滤的"已解析路径"装载走契约视图——文件路径不再被当
  项目根裸装载（任何路径都不抛 BaselineSourceError）。
- P4：缺 `feature_sha256` 键（其余因素全部新鲜）→ `would_refresh=full`；
  因素文案不被外层再包一层 `feature_sha256: ` 前缀（前缀判断可达）。
- P5：契约自洽——缺判定表时 `refresh` 自行全量重建（不再抛错不动旧
  图）；已删 feature 的判定残留 → `status` 判不新鲜并预言 full。
- P7：续新管线的 alien 异常（gherkin 增量腿的 GherkinRunError 一族）
  以契约错误类型（MapContractError）出 `refresh`，旧图字节不变。
"""


from __future__ import annotations
from godot_qa_toolkit.attrmap import map_build as amb

import io
import json
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

import pytest

from tests.support.map_entry import (  # SEE-1658 S4 单源
    _bypass_entry_helpers,
    _run_cli,
)
from tests.unit.map_contract_fixtures import (
    _fresh_doc,
    _make_project,
    _write_map,
)


# 消费方传入的生产目标面（mutation/coverage 同形态：只传生产文件；
# 测试文件经 tests_face 对账，不进 files——传了会被增量面当新增文件）
_FILES = ["prod.gd"]


def _native_fresh(tmp_path, monkeypatch):
    from tests.support import ledger_seed as seed

    seed.install_fake_env(monkeypatch)
    monkeypatch.delenv("GQT_MEASUREMENT_GHERKIN_DISABLED", raising=False)
    return seed.seed_gut_ledger(tmp_path, "proj")


def _native_fake_env(tmp_path, monkeypatch, *, features=(), raise_exc=None):
    from godot_qa_toolkit.measurement import ledger_legs
    from tests.support import ledger_seed as seed

    seed.install_fake_env(monkeypatch)
    monkeypatch.delenv("GQT_MEASUREMENT_GHERKIN_DISABLED", raising=False)
    proj = seed.make_project(tmp_path, "proj", features=features)
    fake = seed.FakeLegRunner(lines={"prod.gd": [2]}, raise_exc=raise_exc)
    monkeypatch.setattr(ledger_legs, "LedgerLegRunner", lambda: fake)
    seed.install_no_map_perf_wrap(monkeypatch)
    return proj, fake


# ─────────────────────────────── P1 ───────────────────────────────
def test_refresh_fresh_map_returns_view_without_unbound_error(tmp_path,
                                                             monkeypatch):
    """账本已新鲜：refresh() 短路返回视图（4d8cb1b 上因函数内后置
    import 抛 UnboundLocalError：mutation / measure risk / measure
    map-update 裸 traceback，coverage 报 attribution_map_build_failed）。"""
    from godot_qa_toolkit.attrmap.ledger_store import LEDGER_DIR_REL
    from godot_qa_toolkit.attrmap.map_contract import MapView, refresh

    proj = _native_fresh(tmp_path, monkeypatch)
    outcome = refresh(str(proj), list(_FILES))
    assert outcome.get("fresh") is True
    assert outcome.get("already_fresh") is True
    view = outcome.get("view")
    assert isinstance(view, MapView)
    assert view.map_path == f"{str(proj.resolve())}/{LEDGER_DIR_REL}"


# ─────────────────────────────── P2 ───────────────────────────────
def test_map_update_without_path_args_reports_fresh_mode(tmp_path,
                                                         monkeypatch):
    """`measure map-update` 无位置参数、只带 --project-root 即可直接成功，
    输出说明本次是哪一种（mode=fresh + already_fresh）。（4d8cb1b 上
    roots 仍必填 + 处理函数 import 路径错误，入口整体不可用。）"""
    from godot_qa_toolkit.attrmap.ledger_store import LEDGER_DIR_REL

    proj = _native_fresh(tmp_path, monkeypatch)
    _bypass_entry_helpers(monkeypatch, proj)
    rc, out, err = _run_cli(["measure", "map-update",
                             "--project-root", str(proj)])
    assert rc == 0, out or err
    assert "Traceback" not in err
    payload = json.loads(out)
    assert payload.get("ok") is True
    summary = payload.get("summary") or {}
    assert summary.get("mode") == "fresh", summary
    assert summary.get("already_fresh") is True
    assert summary.get("map_path") == f"{str(proj.resolve())}/{LEDGER_DIR_REL}"


def test_map_update_no_map_reports_create_and_named_error(tmp_path,
                                                          monkeypatch):
    """无地图：mode 预言 create；续新失败时出口仍是具名 JSON（零
    traceback）。（4d8cb1b 上处理函数 import 即崩，入口整体不可用。）"""
    proj = _make_project(tmp_path)
    _bypass_entry_helpers(monkeypatch, proj)
    import godot_qa_toolkit.attrmap.map_contract as _mc
    from godot_qa_toolkit.map_errors import MapContractError

    def boom(*_a, **_k):
        raise MapContractError(
            "renewal pipeline failed: (probe) gherkin leg red")

    monkeypatch.setattr(_mc, "refresh", boom)
    rc, out, err = _run_cli(["measure", "map-update",
                             "--project-root", str(proj)])
    assert rc == 1
    assert "Traceback" not in err
    payload = json.loads(out)
    assert payload.get("ok") is False
    summary = payload.get("summary") or {}
    assert "renewal pipeline failed" in summary.get("error", "")
    assert summary.get("mode") == "create"


# ─────────────────────────────── P3 ───────────────────────────────
def test_prefilter_resolved_path_loads_doc_via_contract_view(tmp_path):
    """覆盖前置过滤拿到"已解析路径"时：B07b 账本口径——resolved 路径
    仅作 selection 元数据透传，行事实来源是账本（doc 恒 None）；账本
    在场时不追加 no-attribution-map 原因。"""
    from godot_qa_toolkit.attrmap import ledger_store as ls
    from godot_qa_toolkit import toolchain_face
    from godot_qa_toolkit.digest import sha256_file
    proj = _make_project(tmp_path)
    doc = _fresh_doc(proj)
    map_file = _write_map(proj, doc)
    # 种 fresh 账本（无记录；tests_face 盘扫由 `_make_project` 文件覆盖）
    root_s = str(proj)
    universe = toolchain_face.production_gd_universe(root_s)
    ls.put_records(root_s, [], meta_updates={
        "arms_state": {"gut_full": {"state": "valid", "bundles": 1,
                                    "pairs": 0, "probes_fired": 1,
                                    "vacuous": False}},
        "file_sha256": {rel: sha256_file(proj / rel) for rel in universe
                        if (proj / rel).is_file()},
        "tests_face": {}, "feature_sha256": {}})
    ls.merge_heads(root_s, {"target_files": universe,
                            "instrumentable_lines": {}, "file_identities": {}})
    from godot_qa_toolkit.mutation.prefilter import prefilter_resolve_map

    reasons: list = []
    resolved, loaded = prefilter_resolve_map(root_s, str(map_file),
                                              reasons)
    assert resolved == str(map_file)
    assert loaded is None
    assert reasons == []


# ─────────────────────────────── P4 ───────────────────────────────
def test_missing_feature_sha256_key_predicts_full_when_otherwise_fresh(
        tmp_path, monkeypatch):
    """原生等价：heads.meta.feature_sha256 缺盘上 feature 指纹 →
    `_missing_gherkin` 判缺 gherkin 记录，原生 plan_brief 钉增量补齐；
    因素文案无旧六面 `feature_sha256_missing` 前缀双包。"""
    from godot_qa_toolkit.attrmap import ledger_store as ls
    from godot_qa_toolkit.attrmap.map_contract import status
    from tests.support import ledger_seed as seed

    seed.install_fake_env(monkeypatch)
    monkeypatch.delenv("GQT_MEASUREMENT_GHERKIN_DISABLED", raising=False)
    proj = seed.make_project(tmp_path, "proj", features=("demo",))
    rec = seed.make_rec(str(proj), "res://tests/unit/test_a.gd::test_a",
                        "res://tests/unit/test_a.gd", {"prod.gd": [2]})
    seed.seed_ledger(proj, [rec], meta_extra={"feature_sha256": {}})

    st = status(str(proj), list(_FILES))
    assert st.get("fresh") is False
    assert any(m.get("kind") == "missing_record"
               and m.get("arm") == ls.ARM_GHERKIN
               and m.get("feature_key") == "demo"
               for m in st.get("missing") or []), st.get("missing")
    assert st.get("would_refresh") == "increment", st.get("would_refresh")
    assert st.get("factors") and all(f.startswith("ledger_record:")
                                     for f in st["factors"])
    assert not any("feature_sha256: feature_sha256" in f
                   for f in st["factors"])


# ─────────────────────────────── P5 ───────────────────────────────
def test_refresh_rebuilds_when_verdict_table_missing(tmp_path, monkeypatch):
    """原生等价：判定表/记录缺失（账本 0 条记录而盘上有测试）→
    refresh 经原生具名腿补测写回，恢复账本新鲜，不空转不抛错。"""
    from godot_qa_toolkit.attrmap import ledger_gate
    from godot_qa_toolkit.attrmap.map_contract import refresh, status
    from tests.support import ledger_seed as seed

    proj, fake = _native_fake_env(tmp_path, monkeypatch, features=())
    rec = seed.make_rec(str(proj), "res://tests/unit/test_a.gd::test_a",
                        "res://tests/unit/test_a.gd", {"prod.gd": [2]})
    seed.seed_ledger(proj, [rec])
    (proj / "prod.gd").write_text(
        seed.node_src(extra="# drifted\n"), encoding="utf-8")
    st0 = status(str(proj), list(_FILES))
    assert st0.get("fresh") is False
    assert st0.get("mismatches")
    assert st0.get("would_refresh") == "full", st0.get("would_refresh")

    outcome = refresh(str(proj), list(_FILES))
    assert outcome.get("fresh") is True
    assert fake.calls["inst"] or fake.calls["uninst"]
    assert ledger_gate.records_state(str(proj))["fresh"] is True
    scripts = sorted({str(s) for c in fake.calls["inst"]
                      for s in c["script_names"]}
                     | {str(s) for c in fake.calls["uninst"]
                        for s in c["script_rels"]})
    assert any(s.endswith("test_a.gd") for s in scripts), scripts


def test_dropped_feature_residue_judged_stale_and_full(tmp_path, monkeypatch):
    """原生等价：已删 feature 的账本残留 → status 判不新鲜且不新鲜时
    map_read.view 抛 MapContractError（4d8cb1b 上视图构造失败被吞、
    仍判 fresh），后续 refresh 自愈恢复新鲜。"""
    from godot_qa_toolkit.attrmap import ledger_gate, map_read
    from godot_qa_toolkit.attrmap.map_contract import refresh, status
    from godot_qa_toolkit.map_errors import MapContractError

    proj, _fake = _native_fake_env(tmp_path, monkeypatch, features=("demo",))
    out0 = refresh(str(proj), list(_FILES))
    assert ledger_gate.records_state(str(proj))["fresh"] is True
    assert out0.get("fresh") is True
    (proj / "addons/gqt_gherkin/features/demo.feature").unlink()

    st = status(str(proj), list(_FILES))
    assert st.get("fresh") is False
    assert any("gherkin" in str(s.get("identity", ""))
               for s in st.get("stale_records") or []) or \
        any("gherkin" in str(m.get("identity", ""))
            for m in st.get("mismatches") or []), st.get("mismatches")
    assert st.get("factors") and all(f.startswith("ledger_record:")
                                     for f in st["factors"])
    assert st.get("would_refresh") == "increment", st.get("would_refresh")
    with pytest.raises(MapContractError):
        map_read.view(str(proj))
    out2 = refresh(str(proj), list(_FILES))
    assert out2.get("fresh") is True


# ─────────────────────────────── P7 ───────────────────────────────
def test_refresh_wraps_alien_increment_leg_failure(tmp_path, monkeypatch):
    """续新管线失败（alien 异常一族）→ 以契约错误类型出 refresh
    （4d8cb1b 上 GherkinRunError 一族原样上抛 → mutation / map-update
    裸 traceback），且旧图字节不变。"""
    from godot_qa_toolkit.attrmap.map_contract import (
        MapContractError, refresh, status,
    )
    from tests.support import ledger_seed as seed

    proj, fake = _native_fake_env(tmp_path, monkeypatch, features=())
    out0 = refresh(str(proj), list(_FILES))
    assert out0.get("fresh") is True
    fake.raise_exc = RuntimeError(
        "gherkin increment leg failed: preflight red (probe)")
    (proj / "prod.gd").write_text(
        seed.node_src(extra="# drifted\n"), encoding="utf-8")
    assert status(str(proj), list(_FILES))["fresh"] is False
    map_file = proj / ".qa-cache" / "attribution-map.json"
    map_file.parent.mkdir(parents=True, exist_ok=True)
    map_file.write_bytes(b'{"legacy_map": "byte_sentinel"}\n')
    before = map_file.read_bytes()

    with pytest.raises(MapContractError) as ei:
        refresh(str(proj), list(_FILES))
    assert "gherkin" in str(ei.value)
    assert map_file.read_bytes() == before, "旧图字节不变"
    assert "renewal pipeline failed" in str(ei.value)


# ────────────────────────── D1（C3-R21 判定处置）──────────────────────
def test_status_names_report_recipe_hash_drift(tmp_path, monkeypatch):
    """C3-R21 D1 原生等价：env_subkey 的工具链版本漂移（如 GQT_GODOT_BIN
    变更）→ 全部 GUT 记录 stale、plan_brief 预言 full；版本恢复即回 fresh，
    双向咬合证明判据由环境子键版本驱动。"""
    from godot_qa_toolkit import toolchain_face
    from godot_qa_toolkit.attrmap.map_contract import status
    from tests.support import ledger_seed as seed

    seed.install_fake_env(monkeypatch)
    monkeypatch.delenv("GQT_MEASUREMENT_GHERKIN_DISABLED", raising=False)
    proj = seed.seed_gut_ledger(tmp_path, "proj")

    def _new_env_subkeys(root, arm, lane):
        base = seed.fake_env_subkeys(root, arm, lane)
        return {**base, "common": {**base["common"],
                "godot": {**base["common"]["godot"], "version": "4.5"}}}

    monkeypatch.setattr(toolchain_face, "env_subkeys", _new_env_subkeys)
    st = status(str(proj), list(_FILES))
    assert st.get("fresh") is False
    assert st.get("would_refresh") == "full", st.get("would_refresh")
    assert st.get("factors") and all(f.startswith("ledger_record:")
                                     for f in st["factors"])
    monkeypatch.setattr(toolchain_face, "env_subkeys", seed.fake_env_subkeys)
    assert status(str(proj), list(_FILES)).get("fresh") is True


# ──────────────────────────── F1（C3-R20）────────────────────────────
def test_refresh_planned_full_with_content_routes_through_named_leg(
        tmp_path, monkeypatch):
    """C3-R20 F1 原生等价：env_subkey 版本漂移致预言 full 且内容面有漂移 →
    refresh 经原生具名插桩腿写回，不绕过已退役旧 ensure_map 兜底重建。"""
    from godot_qa_toolkit import toolchain_face
    from godot_qa_toolkit.attrmap import ledger_gate, map_generate
    from godot_qa_toolkit.attrmap.map_contract import refresh, status
    from tests.support import ledger_seed as seed

    proj, fake = _native_fake_env(tmp_path, monkeypatch, features=())
    assert refresh(str(proj), list(_FILES)).get("fresh") is True
    (proj / "prod.gd").write_text("extends Node\n# drifted\n",
                                  encoding="utf-8")

    def _new_env_subkeys(root, arm, lane):
        base = seed.fake_env_subkeys(root, arm, lane)
        return {**base, "common": {**base["common"],
                "godot": {**base["common"]["godot"], "version": "4.5"}}}

    monkeypatch.setattr(toolchain_face, "env_subkeys", _new_env_subkeys)
    st = status(str(proj), list(_FILES))
    assert st.get("would_refresh") == "full", st

    rebuild_calls: list = []

    def fake_rebuild(*a, **kw):
        rebuild_calls.append(1)
        raise AssertionError("不得直调旧建图兜底")

    monkeypatch.setattr(map_generate, "measure_map_doc", fake_rebuild)
    monkeypatch.setattr(amb, "ensure_map", fake_rebuild)

    outcome = refresh(str(proj), list(_FILES))
    assert outcome.get("fresh") is True
    assert fake.calls["inst"]
    assert not rebuild_calls, "内容面可续新时不得绕过具名回退直接重建"
    assert ledger_gate.records_state(str(proj))["fresh"] is True
    assert outcome.get("executor")
