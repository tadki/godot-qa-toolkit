"""SEE-1702 §SPEC-039/D-003 — refresh 续新前收敛引擎导入态（wiring 钉）。

根因（字节级取证见交付）：csv_translation 源变更后的首次 `--import` 以
Godot 内部错误（4.6.2 实测 `Condition "bucket_table_size == 0"`）中途
失败，`.import` md5 更新与侧车落盘的先后不确定——地图指纹若在其落定
前捕获，落定写入会在 run 期以 production content drift 具名失败
（CI 低频闪红）。判据：refresh 的续新路径必须先收敛导入再续新；
fresh 地图（零写入必要）不付导入收敛；收敛原语错误后有界重试。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from godot_qa_toolkit.mutation import map_contract as mc
from godot_qa_toolkit.mutation import truth_select as ts


def _stub_renewal_surface(monkeypatch, tmp_path: Path, fresh: bool) -> list:
    """把 refresh 的周边（status/load_map/视图/阶梯/新鲜校验）全部钉成
    记录器——本文件只钉 wiring（settle 的次序与次数），不重跑引擎。"""
    calls: list = []
    map_file = tmp_path / "attribution-map.json"
    map_file.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(mc, "_engine_import",
                        lambda root: calls.append("import") or (True, "clean"))
    monkeypatch.setattr(mc, "status",
                        lambda root, files=None: {"fresh": fresh})
    monkeypatch.setattr(mc, "_load_map_doc",
                        lambda root: {"test_verdicts": {}})
    monkeypatch.setattr(mc, "assert_map_fresh", lambda *a, **k: None)
    monkeypatch.setattr(mc, "MapView",
                        lambda root, doc, map_path="":
                        calls.append("view"))
    monkeypatch.setattr(ts, "map_path", lambda p: str(map_file))
    monkeypatch.setattr(ts, "load_map", lambda path: {"test_verdicts": {}})

    def fake_ladder(doc, root, path, files, changed, drift, timeout_s):
        calls.append("ladder")

    monkeypatch.setattr(mc, "_renewal_ladder", fake_ladder)
    return calls


def test_refresh_settles_import_before_renewal(tmp_path, monkeypatch):
    """续新路径：导入收敛必须先于续新阶梯（地图指纹在落定态上捕获）。"""
    calls = _stub_renewal_surface(monkeypatch, tmp_path, fresh=False)
    out = mc.refresh(str(tmp_path), ["src/calc_sign.gd"])
    assert out["fresh"] is True
    assert calls[0] == "import", f"续新前必须先收敛导入：{calls}"
    assert "ladder" in calls, calls


def test_refresh_fresh_map_skips_settle(tmp_path, monkeypatch):
    """fresh 地图（无写必要）不付导入收敛——早退分支零动作。"""
    calls = _stub_renewal_surface(monkeypatch, tmp_path, fresh=True)
    out = mc.refresh(str(tmp_path))
    assert out["fresh"] is True and out.get("already_fresh") is True
    assert "import" not in calls, calls


def test_settle_import_retries_until_clean(monkeypatch, tmp_path):
    """收敛原语：首错后有界重试；生产面指纹两次 import 稳定即停。"""
    calls: list = []
    faces = iter(["F1", "F1", "F1", "F1"])  # 每轮消耗两次（import 前后）

    def flaky(root):
        calls.append(root)
        # 首错（Godot bucket_table_size 形态）；重试即 clean（.import md5
        # 已更新，重试为无写跳过）
        return (len(calls) >= 2, "bucket_table_size == 0")

    monkeypatch.setattr(mc, "_engine_import", flaky)
    monkeypatch.setattr(mc, "_production_face_fingerprint",
                        lambda root: next(faces))
    mc._settle_engine_import(str(tmp_path))
    assert calls == [str(tmp_path), str(tmp_path)], calls  # 首错→重试收敛


def test_settle_reimports_while_face_bytes_unstable(monkeypatch, tmp_path):
    """稳定性判据：import 之后生产面字节仍在变（模拟侧车落定写入晚到）
    ——必须继续 import 直到两次连续稳定；ok 的「跳过写」达成不等于落定
    （v1 缺口，D-003 round-19 实证 1/31）。"""
    imports: list = []
    faces = iter(["OLD", "NEW", "NEW", "NEW"])  # 首 import 后面仍在变

    def importer(root):
        imports.append(root)
        return (True, "clean")

    monkeypatch.setattr(mc, "_engine_import", importer)
    monkeypatch.setattr(mc, "_production_face_fingerprint",
                        lambda root: next(faces))
    mc._settle_engine_import(str(tmp_path))
    assert len(imports) == 2, imports


def test_settle_import_bounded_when_import_never_converges(monkeypatch):
    """导入始终失败：有界重试后放行（不掩盖、不无限重试）——真实漂移
    仍由 assert_map_fresh 具名，导入失败与 prewarm 同档降级。"""
    calls: list = []
    monkeypatch.setattr(mc, "_engine_import",
                        lambda root: calls.append(1) or (False, "boom"))
    monkeypatch.setattr(mc, "_production_face_fingerprint",
                        lambda root: tuple("F"))
    mc._settle_engine_import("/tmp/whatever")
    assert len(calls) == mc._SETTLE_IMPORT_TRIES, calls
