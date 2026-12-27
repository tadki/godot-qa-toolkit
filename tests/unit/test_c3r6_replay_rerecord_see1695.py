"""SEE-1695 §SPEC-007/008：c3r6 录制回放的重录比对与录制件判红规则。

真机重录比对组（marker）：三个被改写用例在真机重走同一场景——模板流程
共享一次（R4：与被替换原三条的共享模板形态同构），逐 case 录制后按
semantic_digest 与仓内录制件对照——引擎栈版本漂移（过期）与语义漂移
（篡改/行为变化）都具名失败。

快车道判红组：用例件篡改、模板快照篡改（R3：从快照全文重算）、过期
provenance 三个判红规则各注入一次违规，全部具名失败。
"""


from __future__ import annotations

import copy

import pytest

from tests.support import r6_replay_flow as flow
from tests.support import replay_seam as rs
from tests.support.real_godot import (
    RealProjectTemplate,
    engine_subprocess_env,
    require_real_godot,
)


# ────────────────────────── 快车道判红组 ──────────────────────────

def test_replay_tampered_case_manifest_rejected():
    """判红规则①（用例件篡改）：录制件内容被改而摘要未同步 → 自检必须
    具名拒绝（不进入回放）。注入：改动一条 entry 的输出字节。"""
    tampered = copy.deepcopy(flow.load_recording_checked("case_b"))
    tampered["entries"][0]["out"] = \
        tampered["entries"][0]["out"] + "\n-- injected line --"
    with pytest.raises(RuntimeError, match="semantic_digest mismatch"):
        rs.verify_manifest(tampered, "case_tampered")


def test_replay_tampered_template_snapshot_rejected():
    """判红规则②（模板快照篡改，R3）：自检从 template_snapshot 全文重算
    内容摘要与语义指纹——改快照任一文件（不碰任何指纹字段）必须具名
    拒绝。注入：改快照中一个文件的内容。"""
    template = copy.deepcopy(flow.load_template_checked())
    target_rel = sorted(template["template_snapshot"])[0]
    template["template_snapshot"][target_rel] += "\n-- injected --\n"
    with pytest.raises(RuntimeError,
                       match="snapshot_content_sha256 mismatch"):
        rs.verify_template_state(template, "shared-template")


def test_replay_template_fingerprint_only_tamper_rejected():
    """判红规则②b（指纹分支独立咬合，M5 hardener）：改快照内容**并同步
    内容摘要**（内部自洽）时，语义指纹仍必须具名拒绝——只钉内容分支
    会漏掉「改内容+改摘要、指纹未动」的自洽篡改形态。选点必须取参与
    指纹的键（.godot 与 resume 台账、prewarm 证明被指纹跳过面豁免）。"""
    template = copy.deepcopy(flow.load_template_checked())
    skip_prefixes = (".godot/", ".qa-cache/gqt-mutation-resume-v2/")
    skip_files = (".qa-cache/gqt-prewarm/proof.json",)
    target_rel = next(
        r for r in sorted(template["template_snapshot"])
        if not r.startswith(skip_prefixes) and r not in skip_files)
    template["template_snapshot"][target_rel] += "\n-- injected --\n"
    template["snapshot_content_sha256"] = rs.snapshot_content_digest(
        template["template_snapshot"])
    with pytest.raises(RuntimeError,
                       match="template_fingerprint mismatch"):
        rs.verify_template_state(template, "shared-template")


def test_replay_expired_provenance_named_by_comparison():
    """判红规则③（过期）：录制件 provenance 的引擎栈版本与重录不一致 →
    compare_recordings 必须具名点出漂移字段。注入：把存储侧 godot 版本
    改成旧版本并同步摘要（内部自洽但已过期）。"""
    stored = copy.deepcopy(flow.load_recording_checked("case_b"))
    stored["provenance"]["godot_version"] = "0.0.0-stable.expired"
    stored["semantic_digest"] = rs.semantic_digest(stored)
    fresh = copy.deepcopy(flow.load_recording_checked("case_b"))
    with pytest.raises(AssertionError) as ei:
        flow.compare_recordings(stored, fresh)
    msg = str(ei.value)
    assert "godot_version" in msg, msg
    assert "0.0.0-stable.expired" in msg, msg


# ───────────────── §SPEC-028（M5 hardener）具名明细钉 ─────────────────
# 每条钉对应一个变异点：比对分支被删/被改时对应注入必须仍然具名红。


def test_replay_semantic_drift_named_by_comparison():
    """语义漂移具名：内部自洽（摘要已同步）但条目内容与仓内件不同 →
    compare_recordings 必须因 semantic_digest 漂移具名红。注入：改一条
    entry 的 sig 并重算摘要（自洽篡改）。"""
    stored = copy.deepcopy(flow.load_recording_checked("case_b"))
    stored["entries"][0]["sig"] = {"root": "{ROOT}", "tests_glob": "drifted"}
    stored["semantic_digest"] = rs.semantic_digest(stored)
    fresh = copy.deepcopy(flow.load_recording_checked("case_b"))
    with pytest.raises(AssertionError) as ei:
        flow.compare_recordings(stored, fresh)
    msg = str(ei.value)
    assert "semantic_digest drift" in msg, msg
    assert "first differing entry" in msg, msg


def test_replay_base_counts_drift_named_in_detail():
    """base_counts 漂移进具名明细：摘要字段被同步（自洽）后 base_counts
    仍必须被无条件比对点名——不然判定红仍会发生（摘要是载荷父集），
    但差异面退化为纯摘要哈希、不可判读。注入：改 base_counts + 同步
    摘要，断言报错同时含 semantic_digest 与 base_counts 两个具名面。"""
    stored = copy.deepcopy(flow.load_recording_checked("case_b"))
    stored["base_counts"] = {"mutants": 999, "killed": 998, "survived": 1,
                             "suspect": 0}
    stored["semantic_digest"] = rs.semantic_digest(stored)
    fresh = copy.deepcopy(flow.load_recording_checked("case_b"))
    with pytest.raises(AssertionError) as ei:
        flow.compare_recordings(stored, fresh)
    msg = str(ei.value)
    assert "semantic_digest drift" in msg, msg
    assert "base_counts drift" in msg, msg


def test_replay_template_fingerprint_drift_named_in_detail():
    """模板指纹漂移进具名明细：摘要字段被同步（自洽）后逐文件指纹仍必须
    被无条件比对点名到具体文件。注入：改 template_fingerprint 的一个
    相对路径项 + 同步摘要。"""
    stored = copy.deepcopy(flow.load_recording_checked("case_b"))
    fp = dict(stored["template_fingerprint"])
    first = sorted(fp)[0]
    fp[first] = "0" * 64
    stored["template_fingerprint"] = fp
    stored["semantic_digest"] = rs.semantic_digest(stored)
    fresh = copy.deepcopy(flow.load_recording_checked("case_b"))
    with pytest.raises(AssertionError) as ei:
        flow.compare_recordings(stored, fresh)
    msg = str(ei.value)
    assert "template_fingerprint drift in" in msg, msg
    assert first in msg, msg


def test_replay_missing_gut_provenance_named_by_comparison():
    """判红规则④（缺来源，M5 hardener）：gut_version 缺失形态（'?'）与
    重录的真实版本不一致 → 比对必须具名点出 gut_version。注入：把存储
    侧 gut_version 改为 capture_provenance 的缺版本占位 '?'（provenance
    不在摘要载荷内，无需同步）。"""
    stored = copy.deepcopy(flow.load_recording_checked("case_b"))
    stored["provenance"]["gut_version"] = "?"
    fresh = copy.deepcopy(flow.load_recording_checked("case_b"))
    with pytest.raises(AssertionError) as ei:
        flow.compare_recordings(stored, fresh)
    msg = str(ei.value)
    assert "provenance.gut_version" in msg, msg
    assert "'?'" in msg, msg


def test_replay_case_template_binding_rejected(monkeypatch):
    """case↔template 指纹绑定（M5 hardener）：用例件指纹与共享模板件
    不一致（各自被改动或跨版本携带）时加载必须具名拒绝——自检各自通过
    （摘要已同步）也拦。注入：monkeypatch 录制件读取，返回指纹改写并
    同步摘要的用例件。"""
    tampered = copy.deepcopy(flow.load_recording_checked("case_b"))
    fp = dict(tampered["template_fingerprint"])
    first = sorted(fp)[0]
    fp[first] = "1" * 64
    tampered["template_fingerprint"] = fp
    tampered["semantic_digest"] = rs.semantic_digest(tampered)
    monkeypatch.setattr(rs, "load_recording",
                        lambda _d: tampered, raising=True)
    with pytest.raises(RuntimeError, match="does not bind"):
        flow.load_recording_checked("case_b")


# ────────────────────────── 真机重录比对组 ──────────────────────────

@pytest.fixture(scope="module")
def rerecord_state(tmp_path_factory):
    """共享模板态（R4）：模板流程（拷 GUT + 引擎导入 + 串行基线
    mutation）整个模块只走一次，三条重录用例在其克隆上各自录制——与被
    替换原三条共用模块级模板的形态同构。

    G5（SEE-1695 §SPEC-017 CI order 门实证）：夹具 setup 内的 cli.main
    会写登记的产品模块全局（runner._BASELINE_RED_MAP 等）——基线在
    cli 前捕获并随 state 下发，逐用例在协议窗结束前还原到**该基线**
    （探针 before/after 口径按用例闭合）。"""
    godot = require_real_godot()
    workspace = tmp_path_factory.mktemp("rerecord-tpl")
    from tests.support.r6_replay_flow import _registered_globals_raw

    globals_baseline = _registered_globals_raw()
    env = engine_subprocess_env(
        extra={"PYTHONPATH": str(flow.TESTS_DIR.parent / "src"),
               "GQT_GODOT_BIN": godot},
        home_root=workspace / "tpl-home")
    proj, base, snapshot = flow.build_serial_template_files(
        workspace, godot, env)
    # 只读模板工厂（S3 白名单契约）：冻结发生在消费夹具内——模板只读、
    # 每用例真拷贝克隆。
    tpl = RealProjectTemplate(proj, godot)
    state = {"workspace": workspace, "godot": godot, "proj": proj,
             "base": base, "snapshot": snapshot, "tpl": tpl,
             "globals_baseline": globals_baseline}
    yield state
    tpl.release()


@pytest.mark.real_godot
@pytest.mark.parametrize("case", ["case_b", "case_d", "case_e"])
def test_c3r6_replay_rerecord_matches_stored(case, rerecord_state):
    """§SPEC-008 重录比对：在共享模板的克隆上真机重走同一场景，语义
    摘要与仓内录制件逐项对照——引擎栈版本漂移、行为漂移、条目漂移都
    具名失败。G5：用例协议窗结束前把登记全局还原到**夹具 cli 前基线**
    （探针 after 快照在 teardown 取，body 内还原即闭窗口）。"""
    import importlib

    from tests.ci.isolation_probe import GLOBALS_REGISTRY

    manifest = flow.record_case_on_template(
        case, rerecord_state["workspace"], rerecord_state["godot"],
        rerecord_state["proj"], rerecord_state["snapshot"],
        rerecord_state["base"], rerecord_state["tpl"],
        generated_by=(f"pytest {__name__}::"
                      "test_c3r6_replay_rerecord_matches_stored"),
        globals_baseline=rerecord_state["globals_baseline"])
    manifest = flow.finalize_manifest(manifest)
    baseline = rerecord_state["globals_baseline"]
    for (mod_name, attr), value in baseline.items():
        setattr(importlib.import_module(mod_name), attr, value)
    stored = flow.load_recording_checked(case)
    flow.compare_recordings(stored, manifest)
