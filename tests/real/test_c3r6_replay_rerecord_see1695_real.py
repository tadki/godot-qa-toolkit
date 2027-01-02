"""真机车道：由 tests/unit/test_c3r6_replay_rerecord_see1695.py 搬入的真机用例。"""

from __future__ import annotations  # gazelle:include_dep //:cat_tests_all_info,//:cat_src_all_info

import pytest

from tests.support import r6_replay_flow as flow
from tests.support.real_godot import (
    RealProjectTemplate,
    engine_subprocess_env,
    require_real_godot,
)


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
