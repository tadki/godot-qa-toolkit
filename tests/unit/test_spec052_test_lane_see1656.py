"""SEE-1656 §SPEC-052（C3-R33a 复核退回项 R-1）：测试车道成员资格。

- 进重跑面的脚本 = **GUT 会当测试执行的脚本**（gutconfig dirs × prefix，
  判据单源 `measurement.classify._classify_in_gut_dir`——与 `discover_scope`
  的测试类同一实现，不另起一份）。未配 gutconfig（dirs 空）→ 沿用既有
  零配置默认判据（`tests/` 树 `test_` 前缀；决策 9 零配置默认行为不变）。
- `tests_face` 里 GUT 不执行的脚本（辅助 / mock / 探针 / CI，`tests/` 树
  全部 `.gd`，`coverlink.current_tests_face` 口径）：盘上修改或新增 =
  仅刷新 `tests_face` 绑定（新类 `test_face_changed`，零重跑、
  `increment.mode=incremental`）；删除 = 按完整路径 `test_removed` 剔除
  （零重跑）。
- 「GUT 面不在 `tests/` 根下」的场景不在真实地图出现（
  `current_tests_face` 只扫 `tests/`，基线里不会有 `qa_tests/…` 键）——
  如实登记不作为真实场景测试；车道判据按 gutconfig 选面实现，若未来
  face 扫描根变化则自动跟随。
- 基线取自真实建图产物（真机段）或其派生的夹具工厂（`map_contract_
  fixtures`，决策 19）。
"""


from __future__ import annotations

import hashlib

MAP_REL = ".qa-cache/attribution-map.json"
MOCK_REL = "tests/unit/mocks/mock_thing.gd"


def _proj_with_mock(tmp_path):
    """夹具项目 + 真实 sha 绑定的 mock（`map_contract_fixtures` 派生工厂，
    决策 19）：mock 在盘、在 `tests_face`、GUT 不执行（前缀不符）。"""
    from tests.unit.map_contract_fixtures import _fresh_doc, _make_project

    proj = _make_project(tmp_path)
    doc = _fresh_doc(proj)
    mock = proj / MOCK_REL
    mock.parent.mkdir(parents=True, exist_ok=True)
    mock.write_text("extends RefCounted\n\n\nfunc stub() -> int:\n\treturn 1\n",
                    encoding="utf-8")
    doc["tests_face"][MOCK_REL] = hashlib.sha256(
        mock.read_bytes()).hexdigest()
    return proj, doc


def _injected_recipe(proj):
    from godot_qa_toolkit.measurement.toolchain import inject_toolchain
    from godot_qa_toolkit.measurement.recipe import build_recipe

    recipe, error = build_recipe(proj)
    assert error is None, error
    return inject_toolchain(proj, dict(recipe))


def _plan_of(proj, doc, changed):
    from godot_qa_toolkit.map_decision import build_increment_plan
    from godot_qa_toolkit.map_plan import FactorReport, decide

    inputs, extra = build_increment_plan(
        proj, _injected_recipe(proj), doc, list(changed), 0)
    return decide(FactorReport(True, tuple(extra)), inputs), inputs


def test_spec052_modified_mock_refreshes_face_without_rerun(tmp_path):
    """修改面内非执行脚本（mock）→ 仅刷新绑定（`test_face_changed`）、
    零重跑；`status` 预言 increment——不进重跑面、续新成功（R-1 主形态；
    `fc5c6e5` 上误入 test_changed → 重跑面 → §SPEC-047 作废，本测为红）。"""
    from tests.unit.map_contract_fixtures import _write_map
    from godot_qa_toolkit.attrmap.map_contract import status

    proj, doc = _proj_with_mock(tmp_path)
    (proj / MOCK_REL).write_text(
        "extends RefCounted\n\n\nfunc stub() -> int:\n\treturn 2\n",
        encoding="utf-8")
    plan, inputs = _plan_of(proj, doc, [MOCK_REL])
    assert inputs.classes.get("test_face_changed") == [MOCK_REL], \
        inputs.classes
    assert inputs.classes.get("test_changed") == [], inputs.classes
    assert inputs.gut_rerun == (), inputs.gut_rerun
    _write_map(proj, doc)
    st = status(str(proj), [])
    assert st.get("fresh") is False and st.get("would_refresh") == \
        "increment", st


def test_spec052_modified_mock_face_sha_lands_in_artifact(tmp_path):
    """端到端（合并侧）：修改 mock 续新后 `tests_face` 绑定前进——地图
    回到新鲜、不再撞 `tests_face` 漂移。"""
    import hashlib

    from godot_qa_toolkit.measurement.increment import \
        _build_increment_artifact

    proj, doc = _proj_with_mock(tmp_path)
    new_text = "extends RefCounted\n\n\nfunc stub() -> int:\n\treturn 3\n"
    (proj / MOCK_REL).write_text(new_text, encoding="utf-8")
    new_sha = hashlib.sha256(new_text.encode("utf-8")).hexdigest()
    merged = {"pairs": 0, "tests": 0, "scripts": 0, "files": 0,  # pin: implementation-behavior: merged 分面车道变更前合并计数初值七项全 0
              "function_pairs": 0, "line_pairs": 0, "script_line_pairs": 0}
    classes = {k: [] for k in (
        "test_changed", "test_new", "test_removed", "test_face_changed",
        "prod_changed", "prod_new", "prod_removed", "content_changed",
        "content_new", "content_removed", "feature_changed", "feature_new",
        "feature_removed", "untracked_removed", "unknown")}
    classes["test_face_changed"] = [MOCK_REL]
    artifact = _build_increment_artifact(
        doc, merged, {"recipe_hash": "h"}, proj, classes, [],
        {"dropped": [], "sources": {}}, 0, 0.0)
    assert artifact["tests_face"].get(MOCK_REL) == new_sha, \
        artifact["tests_face"]


def test_spec052_new_mock_adds_face_binding_only(tmp_path):
    """新增面侧脚本（盘上、不在基线面、GUT 不执行）→ 仅加绑定、零重跑；
    `status` 预言 increment（`fc5c6e5` 上落 prod_new 被宇宙过滤、绑定不
    前进 → 永久 stale，本测为红）。"""
    from tests.unit.map_contract_fixtures import _fresh_doc, _make_project, \
        _write_map
    from godot_qa_toolkit.attrmap.map_contract import status

    proj = _make_project(tmp_path)
    doc = _fresh_doc(proj)
    mock = proj / MOCK_REL
    mock.parent.mkdir(parents=True, exist_ok=True)
    mock.write_text("extends RefCounted\n", encoding="utf-8")
    plan, inputs = _plan_of(proj, doc, [MOCK_REL])
    assert inputs.classes.get("test_face_changed") == [MOCK_REL], \
        inputs.classes
    assert inputs.gut_rerun == (), inputs.gut_rerun
    _write_map(proj, doc)
    st = status(str(proj), [])
    assert st.get("fresh") is False and st.get("would_refresh") == \
        "increment", st


def test_spec052_deleted_mock_purged_by_full_path(tmp_path):
    """删除面内非执行脚本 → 按完整路径 `test_removed` 剔除（零重跑、
    绑定移除）。"""
    proj, doc = _proj_with_mock(tmp_path)
    (proj / MOCK_REL).unlink()
    plan, inputs = _plan_of(proj, doc, [MOCK_REL])
    assert inputs.classes.get("test_removed") == [MOCK_REL], inputs.classes
    assert inputs.gut_rerun == (), inputs.gut_rerun


def test_spec052_modified_gut_test_still_reruns(tmp_path):
    """守卫：GUT 会执行的脚本修改 → 照旧 test_changed 进重跑面（判据
    收紧不得误伤真实测试）。"""
    from tests.unit.map_contract_fixtures import _fresh_doc, _make_project

    proj = _make_project(tmp_path)
    doc = _fresh_doc(proj)
    victim = proj / "tests" / "unit" / "test_a.gd"
    victim.write_text(
        "extends GutTest\n# touched\n", encoding="utf-8")
    plan, inputs = _plan_of(proj, doc, ["tests/unit/test_a.gd"])
    assert inputs.classes.get("test_changed") == ["tests/unit/test_a.gd"], \
        inputs.classes
    assert inputs.gut_rerun == ("test_a.gd",), inputs.gut_rerun






