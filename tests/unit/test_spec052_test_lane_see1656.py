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
import json
from pathlib import Path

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
    from godot_qa_toolkit.measurement.increment import _inject_toolchain
    from godot_qa_toolkit.measurement.recipe import build_recipe

    recipe, error = build_recipe(proj)
    assert error is None, error
    return _inject_toolchain(proj, dict(recipe))


def _plan_of(proj, doc, changed):
    from godot_qa_toolkit.measurement.increment import build_increment_plan
    from godot_qa_toolkit.mutation.map_plan import FactorReport, decide

    inputs, extra = build_increment_plan(
        proj, _injected_recipe(proj), doc, list(changed), 0)
    return decide(FactorReport(True, tuple(extra)), inputs), inputs


def test_spec052_modified_mock_refreshes_face_without_rerun(tmp_path):
    """修改面内非执行脚本（mock）→ 仅刷新绑定（`test_face_changed`）、
    零重跑；`status` 预言 increment——不进重跑面、续新成功（R-1 主形态；
    `fc5c6e5` 上误入 test_changed → 重跑面 → §SPEC-047 作废，本测为红）。"""
    from tests.unit.map_contract_fixtures import _write_map
    from godot_qa_toolkit.mutation.map_contract import status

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
    merged = {"pairs": 0, "tests": 0, "scripts": 0, "files": 0,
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
    from godot_qa_toolkit.mutation.map_contract import status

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


def _real_project(tmp_path: Path):
    """真实 Godot 项目（含 addons/gut、mock）——真机段用（决策 19：
    基线取自真实建图产物）。"""
    import shutil
    import sys
    from pathlib import Path

    root = tmp_path / "r1-proj"
    root.mkdir()
    gut_src = None
    for cand in ("/mnt/d/GodotProjects/king-of-likes/addons/gut",
                 str(Path.home() / "tools" / "KingOfLikes-Godot" / "addons"
                     / "gut")):
        p = Path(cand) if cand else None
        if p is not None and (p / "gut_cmdln.gd").is_file():
            gut_src = p
            break
    if gut_src is None:
        import pytest

        pytest.skip("real GUT addon unavailable")
    shutil.copytree(gut_src, root / "addons" / "gut")
    sys.path.insert(0, str(Path(__file__).parent))
    from attribution_fixtures import install_recipe
    from gherkin_fixtures import ensure_addon_metadata

    install_recipe(root)
    ensure_addon_metadata(root)
    (root / "project.godot").write_text(
        'config_version=5\n\n[application]\nconfig/name="r1-fixture"\n',
        encoding="utf-8")
    (root / "prod.gd").write_text(
        "extends RefCounted\n\n\nfunc value() -> int:\n\treturn 1\n",
        encoding="utf-8")
    (root / "tests" / "unit").mkdir(parents=True, exist_ok=True)
    (root / "tests" / "unit" / "test_prod.gd").write_text(
        'extends GutTest\n\nconst P = preload("res://prod.gd")\n\n\n'
        "func test_value():\n\tassert_eq(P.new().value(), 1)\n",
        encoding="utf-8")
    (root / "tests" / "unit" / "mocks").mkdir(parents=True, exist_ok=True)
    (root / "tests" / "unit" / "mocks" / "mock_thing.gd").write_text(
        "extends RefCounted\n\n\nfunc stub() -> int:\n\treturn 1\n",
        encoding="utf-8")
    return root


def _real_godot_bin() -> "str | None":
    import os
    import shutil
    import subprocess as _sp

    cand = os.environ.get("GQT_GODOT_BIN") or shutil.which("godot")
    if not cand or not Path(cand).is_file():
        return None
    try:
        r = _sp.run([str(cand), "--version"], capture_output=True,
                    text=True, timeout=60)
    except (OSError, _sp.TimeoutExpired):
        return None
    if "stub" in (r.stdout or ""):
        return None
    return str(cand)


def test_spec052_modified_mock_end_to_end_real_godot(tmp_path, monkeypatch):
    """真机端到端（真实建图产物，决策 19）：建图（face 含 mock）→ 修改
    mock → 续新成功、`increment.mode=incremental`、重跑面不含 mock、绑定
    前进；删除 mock → 绑定按完整路径剔除、地图新鲜。`fc5c6e5` 上修改
    mock 的续新被 §SPEC-047 作废（本测为红）。"""
    import subprocess as sp

    real_godot = _real_godot_bin()
    if real_godot is None:
        import pytest

        pytest.skip("real godot binary unavailable")
    monkeypatch.setenv("GQT_GODOT_BIN", real_godot)
    monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
    monkeypatch.setenv("GQT_AUTO_IMPORT", "1")
    proj = _real_project(tmp_path)
    sp.run([real_godot, "--headless", "--import", "--path", str(proj)],
           capture_output=True, timeout=550)
    from godot_qa_toolkit.mutation.map_contract import refresh

    out = refresh(str(proj), ["prod.gd"], timeout_s=500)
    assert out.get("fresh") is True, out
    map_file = proj / MAP_REL
    mock_rel = "tests/unit/mocks/mock_thing.gd"

    (proj / mock_rel).write_text(
        "extends RefCounted\n\n\nfunc stub() -> int:\n\treturn 9\n",
        encoding="utf-8")
    out2 = refresh(str(proj), ["prod.gd"], timeout_s=500)
    assert out2.get("fresh") is True, out2
    doc2 = json.loads(map_file.read_text(encoding="utf-8"))
    inc2 = doc2.get("increment") or {}
    assert inc2.get("mode") == "incremental", inc2
    assert "mock_thing.gd" not in (inc2.get("rerun_scripts") or []), inc2
    assert doc2["tests_face"].get(mock_rel) == hashlib.sha256(
        (proj / mock_rel).read_bytes()).hexdigest(), doc2["tests_face"]

    (proj / mock_rel).unlink()
    out3 = refresh(str(proj), ["prod.gd"], timeout_s=500)
    assert out3.get("fresh") is True, out3
    doc3 = json.loads(map_file.read_text(encoding="utf-8"))
    assert mock_rel not in (doc3.get("tests_face") or {}), \
        doc3.get("tests_face")
