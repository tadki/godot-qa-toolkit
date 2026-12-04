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
