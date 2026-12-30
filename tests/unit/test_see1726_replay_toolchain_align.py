"""SEE-1726 CI 修复守门 — 回放模板嵌入 map 的工具链身份对齐。

判据：`realign_template_map_toolchain` 把物化 map 的
``report_recipe_hash`` 重算为**当前进程工具链身份**（含已安装 gqt 包
元数据版本）；否则安装版本（pyproject bump）与录制时版本漂移会让
回放中的 map 判 stale → 走录制未覆盖的全量重建腿 → ReplayMismatch /
coverage 臂超时（PR #124 CI run 49465441723 的 Python 3.11/3.12 三红）。

非目标：不改变产品新鲜判定语义（`_report_hash_drift_reason` 等行为
由其自有单测钉住）；录制件仓内字节零改动（快照/指纹自检仍按存面）。"""


from __future__ import annotations

import json  # gazelle:include_dep //tests/support:r6_replay_flow

from tests.support import replay_seam as rs


def _map_doc() -> dict:
    return {
        "schema_version": "test-attribution/7",
        "report_recipe_hash": "0" * 64,
        "project_root": "{ROOT}",
        "tests_face": {},
        "arms": {},
    }


def _write_template(tmp_path) -> dict:
    snapshot = {".qa-cache/attribution-map.json": json.dumps(_map_doc()),
                "project.godot": "config_version=5\n"}
    rs.materialize_template(tmp_path, snapshot)
    return snapshot


def test_realign_maps_hash_to_current_toolchain(tmp_path, monkeypatch):
    from godot_qa_toolkit.attrmap.map_source import _current_report_recipe_hash_cached

    _write_template(tmp_path)
    calls = []

    def fake_hash(root):
        calls.append(root)
        return "a" * 64

    monkeypatch.setattr(rs, "_current_toolchain_report_hash", fake_hash)
    rs.realign_template_map_toolchain(tmp_path)
    doc = json.loads(
        (tmp_path / ".qa-cache" / "attribution-map.json").read_text(
            encoding="utf-8"))
    assert doc["report_recipe_hash"] == "a" * 64
    assert calls == [tmp_path]  # 恰一次、指向物化根


def test_realign_keeps_hash_when_computation_unavailable(tmp_path):
    _write_template(tmp_path)
    rs.realign_template_map_toolchain(tmp_path)
    doc = json.loads(
        (tmp_path / ".qa-cache" / "attribution-map.json").read_text(
            encoding="utf-8"))
    # 计算不可得（无 recipe 面）→ 保持存面字节，不伪造
    assert doc["report_recipe_hash"] == "0" * 64


def test_realign_without_map_is_noop(tmp_path):
    (tmp_path / "project.godot").write_text("config_version=5\n",
                                            encoding="utf-8")
    rs.realign_template_map_toolchain(tmp_path)  # 不抛、不建文件
    assert list(tmp_path.iterdir()) == [tmp_path / "project.godot"]


def test_run_case_replay_realigns_inside_env_window(tmp_path, monkeypatch):
    """对齐必须发生在回放环境窗口内（版本 stub 已生效）——物化期重算会
    吃到 CaseEnv 之外的引擎身份（conftest stub），与体内产品自算不一致
    （CI 根因形态的回归钉）。"""
    import importlib

    flow_mod = importlib.import_module("tests.support.r6_replay_flow")
    order = []
    monkeypatch.setattr(rs, "realign_template_map_toolchain",
                        lambda root: order.append("realign"))
    monkeypatch.setattr(rs, "replay_seams",
                        lambda *a, **k: _NullCtx("seams"))
    monkeypatch.setattr(flow_mod, "RegisteredGlobalsEnv",
                        lambda *a, **k: _NullCtx("globals"))
    monkeypatch.setattr(flow_mod, "CaseEnv",
                        lambda *a, **k: _NullCtx("case"))
    monkeypatch.setattr(flow_mod, "retarget_map_root", lambda p: None)
    monkeypatch.setattr(flow_mod, "_version_stub", lambda *a, **k: "stub")
    monkeypatch.setitem(flow_mod.STEPS, "case_b",
                        lambda proj, run_cli: order.append("steps"))
    from godot_qa_toolkit.gutexec import engine as _engine
    monkeypatch.setattr(_engine, "_BINARY_KIND_CACHE", "linux",
                        raising=False)
    manifest = {"template_snapshot": {"project.godot": "x\n"},
                "provenance": {"godot_version": "4.6.2", "binary_kind":
                               "linux"},
                "entries": []}
    flow_mod.run_case_replay("case_b", manifest, tmp_path / "proj",
                             tmp_path / "home")
    assert order == ["realign", "steps"]  # 对齐先于场景步（env 窗口内）


def test_template_fingerprint_ignores_toolchain_identity():
    """SEE-1751 同型钉：嵌入 map 的 ``report_recipe_hash`` 含运行机工具链
    身份（已安装 gqt 包版本 bump 即漂移）——模板语义指纹不钉该一字段，
    否则每次版本 bump 后真机重录比对必红（录制快照零改动、
    产品新鲜判定仍由回放体内现算对账）。其余语义字段漂移仍须咬合。"""
    base = {".qa-cache/attribution-map.json": json.dumps(_map_doc()),
            "project.godot": "config_version=5\n"}
    bumped_doc = _map_doc()
    bumped_doc["report_recipe_hash"] = "f" * 64
    bumped = {**base,
              ".qa-cache/attribution-map.json": json.dumps(bumped_doc)}
    assert rs.template_fingerprint(base, "{ROOT}", "{HOME}") \
        == rs.template_fingerprint(bumped, "{ROOT}", "{HOME}")
    drifted_doc = _map_doc()
    drifted_doc["arms"] = {"gut_full": {"line_to_tests": {"1": ["x"]}}}
    drifted = {**base,
               ".qa-cache/attribution-map.json": json.dumps(drifted_doc)}
    assert rs.template_fingerprint(base, "{ROOT}", "{HOME}") \
        != rs.template_fingerprint(drifted, "{ROOT}", "{HOME}")


class _NullCtx:
    def __init__(self, tag):
        self.tag = tag

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False
