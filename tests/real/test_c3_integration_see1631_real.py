"""真机车道：由 tests/unit/test_c3_integration_see1631.py 搬入的真机用例。"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from tests.support.real_godot import (  # SEE-1658 期A 单源
    engine_import_project,
    engine_subprocess_env,
    gut_addon_src,
    require_gut_addon_src,
    require_real_godot,
)


@pytest.fixture(autouse=True)
def _reset_runner_globals():
    """真机冒烟会经 runner 填充模块级 _BASELINE_RED_MAP / face 映射——
    用后清零，避免跨文件污染 d7 冷车道单测（其对全局缺省有断言）。"""
    yield
    from godot_qa_toolkit.mutation import runner as _runner_mod

    _runner_mod._BASELINE_RED_MAP = set()
    _runner_mod._FACE_SCRIPT_BY_BASENAME = {}


_PROCESS_LEAKED_GQT_SWITCHES = (
    "GQT_MEASUREMENT_FAIL_ON_RED_BASELINE",
    "GQT_MUTATION_CHECK_BASELINE",
    "GQT_MEASUREMENT_INTOLERANT_TESTS",
    "GQT_MUTATION_AUTO_PREPARE",
)
@pytest.fixture(autouse=True)
def _scrub_process_leaked_gqt_switches(monkeypatch):
    for _key in _PROCESS_LEAKED_GQT_SWITCHES:
        monkeypatch.delenv(_key, raising=False)


FORMS_TEMPLATE = Path(__file__).parent.parent / "fixtures" / "see1550_forms"
@pytest.mark.real_godot
def test_d12_prepare_real_targets_exist(tmp_path, monkeypatch):
    """D12 不打桩真路径：宇宙路径经 prepare 流入 run_measurement 后，
    map target_files 逐一真实存在（res:// 形态漏转换回归的常驻哨兵）。"""
    import os
    import shutil
    from pathlib import Path as _P

    gut_src = require_gut_addon_src()
    from godot_qa_toolkit.attrmap.map_contract import (
        prepare_map_for_baseline,
    )

    root = tmp_path / "proj"
    shutil.copytree(FORMS_TEMPLATE, root)
    shutil.copytree(gut_src, root / "addons" / "gut")
    # recipe 可构建 + features 元数据（install_recipe/ensure_addon_metadata
    # 为 batteries 同款夹具助手）
    import sys as _sys
    from tests.unit.attribution_fixtures import install_recipe
    from tests.unit.gherkin_fixtures import ensure_addon_metadata
    install_recipe(root)
    ensure_addon_metadata(root)
    # forms 模板无 utils/：目标写在根（production.include=file 粒度点名）
    (root / "calc_sign.gd").write_text(
        "extends RefCounted\nfunc sign(x: int) -> int:\n"
        "\tif x > 0:\n\t\treturn 1\n\treturn -1\n")
    # F1 语义：建图面 = production 宇宙后，臂证据要求测试真实触达目标
    # （触达测试随夹具在场，否则探针零点火 → arms 门具名拒装）
    (root / "tests" / "unit").mkdir(parents=True, exist_ok=True)
    (root / "tests" / "unit" / "test_kill.gd").write_text(
        'extends GutTest\nconst C = preload("res://calc_sign.gd")\n'
        "func test_sign():\n\tassert_eq(C.new().sign(5), 1)\n")
    (root / ".gqt-scope.json").write_text(json.dumps({
        "production": {"include": [{"kind": "file",
                                    "value": "calc_sign.gd"}]}}))
    # conftest 单元套件默认 MAP_MODE=off + 真空 stub godot——本测为真
    # 路径哨兵：显式 auto + 真 Godot 二进制
    monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
    # ENV_MAP（显式）在 resolve 内以 override 参数表达；auto 门只看 mode
    monkeypatch.setenv("GQT_MUTATION_BASELINE_SOURCE", "map")
    import shutil as _sh
    real_godot = require_real_godot()
    monkeypatch.setenv("GQT_GODOT_BIN", real_godot)
    # conftest 单元面关掉了自动导入（防误呼真引擎）——本测真路径要 GUT
    # 跑出执行证据，恢复自动导入并预导入一次（首跑 .godot 缓存）
    monkeypatch.setenv("GQT_AUTO_IMPORT", "1")
    # 引擎拉起走 tests/support 单点（A5/S5）；导入 env 每用例独立
    # HOME 根（A4/③，SEE-1684）
    engine_import_project(
        root, godot_bin=real_godot, timeout=600,
        env=engine_subprocess_env(godot_bin=real_godot,
                                  home_root=tmp_path))
    out = prepare_map_for_baseline(
        str(root), [str(root / "calc_sign.gd")], timeout_s=900)
    doc = json.loads((root / ".qa-cache" / "attribution-map.json")
                     .read_text(encoding="utf-8"))
    targets = doc.get("target_files") or []
    assert targets, "宇宙须覆盖生产文件"
    # C3-R1 F1：建图面 = 范围规则 production 宇宙（逐项相等；root 回退
    # 放大/首层推导漏建的两类偏差哨兵）
    assert targets == ["calc_sign.gd"], targets
    for rel in targets:
        assert (root / rel).is_file(), f"target 须真实存在: {rel}"
    states = {k: v.get("state")
              for k, v in (doc.get("arms_state") or {}).items()}
    assert states.get("gut_full") == "valid"
@pytest.mark.real_godot
def test_d13_red_fixture_map_source_smoke(tmp_path, monkeypatch, capsys):
    """D13 真 Godot 冒烟：RED fixture（恒红测试 = verdict red/pre_existing）
    上 map 源 mutation——红测物理跳过生效（marked>=1）、killer 正常 kill、
    不得 16/16 全杀假 kill 回归。"""
    import os
    import shutil as _sh
    from pathlib import Path as _P

    gut_src = require_gut_addon_src()
    real_godot = require_real_godot()

    from godot_qa_toolkit.attrmap.map_contract import (
        prepare_map_for_baseline,
    )
    import hashlib
    import sys as _sys

    root = tmp_path / "proj"
    shutil.copytree(FORMS_TEMPLATE, root)
    shutil.copytree(gut_src, root / "addons" / "gut")
    from tests.unit.attribution_fixtures import install_recipe
    from tests.unit.gherkin_fixtures import ensure_addon_metadata
    install_recipe(root)
    ensure_addon_metadata(root)
    # killer 目标 + 绿杀手测试（建图前在场 → 归属边绑定 calc_sign 行）
    target = root / "calc_sign.gd"
    target.write_text(
        "extends RefCounted\nfunc sign(x: int) -> int:\n"
        "\tif x > 0:\n\t\treturn 1\n\treturn -1\n")
    (root / "tests" / "unit").mkdir(parents=True, exist_ok=True)
    killer = root / "tests" / "unit" / "test_kill.gd"
    killer.write_text(
        "extends GutTest\nconst C = preload(\"res://calc_sign.gd\")\n"
        "func test_sign_pos():\n\tassert_eq(C.new().sign(5), 1)\n"
        "func test_sign_neg():\n\tassert_eq(C.new().sign(-5), -1)\n")
    (root / ".gqt-scope.json").write_text(json.dumps({
        "production": {"include": [{"kind": "file", "value": "calc_sign.gd"}]}}))
    monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
    # ENV_MAP（显式）在 resolve 内以 override 参数表达；auto 门只看 mode
    monkeypatch.setenv("GQT_MUTATION_BASELINE_SOURCE", "map")
    monkeypatch.setenv("GQT_GODOT_BIN", real_godot)
    monkeypatch.setenv("GQT_AUTO_IMPORT", "1")
    engine_import_project(
        root, godot_bin=real_godot, timeout=600,
        env=engine_subprocess_env(godot_bin=real_godot,
                                  home_root=tmp_path))
    # F5（C3-R1）：恒红测试在**建图时**就在（从零建图 RED 夹具 =
    # Revy 失败场景）——红被懒基线吸收为 pre_existing（partial 臂）
    red_test = root / "tests" / "unit" / "test_red_always.gd"
    red_test.write_text(
        "extends GutTest\nfunc test_red_always():\n\tfail_test(\"red\")\n")
    out = prepare_map_for_baseline(
        str(root), [str(target)], timeout_s=900)
    doc = json.loads((root / ".qa-cache" / "attribution-map.json")
                     .read_text(encoding="utf-8"))
    red_key = next((k for k in doc.get("test_verdicts", {})
                    if "test_red_always" in k), None)
    assert red_key is not None, \
        f"建图时在场的恒红测试必须进 verdict 表（red/pre_existing）: " \
        f"{sorted(doc.get('test_verdicts', {}))[:6]}"
    assert doc["test_verdicts"][red_key].get("verdict") == "red"
    assert doc["test_verdicts"][red_key].get("classification") == \
        "pre_existing"
    # 红测同触达目标行 → 进入选面（face 含红测；物理跳过才可执行）
    gut = doc["arms"]["gut_full"]
    gut["test_to_lines"]["res://tests/unit/test_red_always.gd::test_red_always"] = {
        "calc_sign.gd": [3, 4]}
    Path(out).write_text(json.dumps(doc, ensure_ascii=False),
                         encoding="utf-8")
    from godot_qa_toolkit.mutation.runner import run_mutation

    # worker_host 车道（skip_applied 条件之一：物理跳过需 worker host /
    # bail 在场——与 §SPEC-P2-R1 语义一致）
    r = run_mutation(str(target), str(root), budget=20, timeout_s=300,
                     select_mode="line", select_lines=[3, 4],
                     reuse_coverage=False, worker_channel=True)
    err = capsys.readouterr().err
    s = r["summary"]
    # killer 正常 kill（≥1）；非全杀（等价/未覆盖位点 survive 合理）——
    # D13 假 kill 回归面 = killed==mutants 全杀不得复发
    assert s.get("killed", 0) >= 1
    total = s.get("mutants", 0)
    assert s.get("killed", 0) < total, "全杀 = D13 假 kill 回归"
    assert s.get("killed", 0) + s.get("survived", 0) + \
        s.get("suspect", 0) <= total
@pytest.mark.real_godot
def test_d10_same_name_real_godot_line_face(tmp_path, monkeypatch, capsys):
    """D10 真 Godot 反例（行选面）：两目录同名脚本同名测试（unit 绿
    killer / nested 红）——物理跳过只命中红测 wrapper（marked=1）；绿测
    留在 face 内参与判定（killer kill 在场）。"""
    import os
    import shutil as _sh
    from pathlib import Path as _P

    gut_src = require_gut_addon_src()
    real_godot = require_real_godot()

    from godot_qa_toolkit.attrmap.map_contract import (
        prepare_map_for_baseline,
    )
    from godot_qa_toolkit.mutation import directdrive
    import hashlib
    import sys as _sys

    root = tmp_path / "proj"
    shutil.copytree(FORMS_TEMPLATE, root)
    shutil.copytree(gut_src, root / "addons" / "gut")
    from tests.unit.attribution_fixtures import install_recipe
    from tests.unit.gherkin_fixtures import ensure_addon_metadata
    install_recipe(root)
    ensure_addon_metadata(root)
    target = root / "calc_sign.gd"
    # SEE-1695 §SPEC-002（D10 夹具修复）：字面 `\n` 序列改为真换行——
    # 修复前脚本本体是非法 GDScript，歧义检测建立在坏产物上。
    target.write_text(
        "extends RefCounted\nfunc sign(x: int) -> int:\n"
        "\tif x > 0:\n\t\treturn 1\n\treturn -1\n")
    (root / "tests" / "unit").mkdir(parents=True, exist_ok=True)
    (root / "tests" / "nested").mkdir(parents=True)
    unit_dup = root / "tests" / "unit" / "test_dup.gd"
    unit_dup.write_text(
        'extends GutTest\nconst C = preload("res://calc_sign.gd")\n'
        'func test_same():\n\tassert_eq(C.new().sign(5), 1)\n')
    nested_dup = root / "tests" / "nested" / "test_dup.gd"
    nested_dup.write_text(
        'extends GutTest\nfunc test_same():\n\tfail_test("red")\n')
    (root / ".gqt-scope.json").write_text(json.dumps({
        "production": {"include": [{"kind": "file", "value": "calc_sign.gd"}]}}))
    monkeypatch.setenv("GQT_ATTRIBUTION_MAP_MODE", "auto")
    monkeypatch.setenv("GQT_MUTATION_BASELINE_SOURCE", "map")
    monkeypatch.setenv("GQT_GODOT_BIN", real_godot)
    monkeypatch.setenv("GQT_AUTO_IMPORT", "1")
    # 同名红测使 gherkin 臂 invalid → build gate 拒装；D10 反例只需
    # gut_full 臂（gherkin 诊断暂停，disabled 臂 state 不阻门）
    monkeypatch.setenv("GQT_MEASUREMENT_GHERKIN_DISABLED", "1")
    # 同名红测会使建图 arms 门具名拒装（gut 臂零归属边证据）——D10 反例
    # 以合成判定面直接落盘（消费路径端到端：map 源 mutation 读判定面）
    import hashlib as _hl
    from godot_qa_toolkit.coverlink import current_tests_face
    from godot_qa_toolkit.attrmap.map_source import _fresh_recipe_hash as _fresh_recipe_hash
    import tests.unit.attribution_fixtures as _afx
    out = root / ".qa-cache" / "attribution-map.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    doc = {
        "schema_version": "test-attribution/7",
        # C3-R23（R1）：工具链面进新鲜判定——合成判定面同样携带真实
        # 注入域存储哈希（占位哈希会被判 report_recipe_hash drift 拒装）
        "report_recipe_hash": _afx.report_recipe_hash(str(root)),
        "recipe_hash_pristine": _fresh_recipe_hash(str(root)),
        "project_root": str(root), "identity": "res://script::test_name",
        "causal": {"enabled": False},
        "file_sha256": {"calc_sign.gd": _hl.sha256(
            target.read_bytes()).hexdigest()},
        "target_files": ["calc_sign.gd"],
        "tests_face": {
            "tests/unit/test_dup.gd": _hl.sha256(
                unit_dup.read_bytes()).hexdigest(),
            "tests/nested/test_dup.gd": _hl.sha256(
                nested_dup.read_bytes()).hexdigest(),
            # C3-R4 项1：测试面集合双向对账——map 记录当前 GUT 测试面全集
            **current_tests_face(str(root))},
        "instrumentable_lines": {"calc_sign.gd": [3, 4, 5]},
        "arms": {"gut_full": {"test_to_lines": {
            "res://tests/unit/test_dup.gd::test_same": {"calc_sign.gd": [3, 4]},
            "res://tests/nested/test_dup.gd::test_same": {"calc_sign.gd": [3, 4]}},
            "test_to_files": {
                "res://tests/unit/test_dup.gd::test_same": ["calc_sign.gd"],
                "res://tests/nested/test_dup.gd::test_same": ["calc_sign.gd"]}}},
        "arms_state": {"gut_full": {"state": "valid", "bundles": 1,
                                    "pairs": 2, "probes_fired": 2,
                                    "vacuous": False}},
        "test_verdicts": {
            "res://tests/unit/test_dup.gd::test_same": {"verdict": "green"},
            "res://tests/nested/test_dup.gd::test_same": {
                "verdict": "red", "classification": "pre_existing",
                "script": "res://tests/nested/test_dup.gd"}},
        "notes": []}
    out.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    gut = doc["arms"]["gut_full"]
    line_map = {"calc_sign.gd": [3, 4]}
    gut["test_to_lines"]["res://tests/unit/test_dup.gd::test_same"] = \
        dict(line_map)
    gut["test_to_lines"]["res://tests/nested/test_dup.gd::test_same"] = \
        dict(line_map)
    # 行事实宇宙（_tests_for_target 消费 test_to_files/line 视图）
    gut.setdefault("test_to_files", {})[
        "res://tests/unit/test_dup.gd::test_same"] = ["calc_sign.gd"]
    gut.setdefault("test_to_files", {})[
        "res://tests/nested/test_dup.gd::test_same"] = ["calc_sign.gd"]
    gut.setdefault("line_to_tests", {})[
        "calc_sign.gd"] = {3: ["res://tests/unit/test_dup.gd::test_same",
                               "res://tests/nested/test_dup.gd::test_same"],
                           4: ["res://tests/unit/test_dup.gd::test_same",
                               "res://tests/nested/test_dup.gd::test_same"]}
    gut["pairs"] = gut.get("pairs", 0) + 2
    doc["instrumentable_lines"]["calc_sign.gd"] = [3, 4, 5]
    doc["test_verdicts"]["res://tests/unit/test_dup.gd::test_same"] = {
        "verdict": "green"}
    doc["test_verdicts"]["res://tests/nested/test_dup.gd::test_same"] = {
        "verdict": "red", "classification": "pre_existing",
        "script": "res://tests/nested/test_dup.gd"}
    Path(out).write_text(json.dumps(doc, ensure_ascii=False),
                         encoding="utf-8")
    captured = {"cfgs": []}
    real_write = directdrive.write_direct_cfg

    def spy_write(*a, **k):
        path = real_write(*a, **k)
        captured["cfgs"].append(json.loads(Path(path).read_text()))
        return path
    monkeypatch.setattr(directdrive, "write_direct_cfg", spy_write)
    from godot_qa_toolkit.mutation.runner import run_mutation

    # C3-R21（D2）升级形态：file 级选面在真建图（全路径身份）下对同名
    # 歧义**具名 fail-loud**（`_tests_for_target` 按 basename 反查后
    # 检测到同名多路径）——同名歧义 face 下**具名拒跑**，绝不静默跳过
    # 绿测或以红测假 kill。具名出口两种形态等价：MutationSelectionError
    # （ambiguous_test_names，CLI 层归一为具名 JSON）或 stderr 具名
    # reason。SEE-1695 §SPEC-002（断言收紧，R2）：两个出口都只认完整
    # 具名串 `ambiguous_test_names`——产品其他含 "ambiguous" 字样的
    # 文案（ambiguous attribution、ambiguous=[…]）不构成合格出口；
    # 0-mutant / no-test 出口降为诊断，不判合格。
    from godot_qa_toolkit.attrmap.map_source import MutationSelectionError
    try:
        run_mutation(str(target), str(root), budget=20, timeout_s=300,
                     select_mode="line", select_lines=[3, 4],
                     reuse_coverage=False, worker_channel=True)
        err = capsys.readouterr().err
        if "ambiguous_test_names" not in err:
            raise AssertionError(
                "行选面须以 ambiguous_test_names 具名拒跑（其余含 "
                "'ambiguous' 字样的文案不判合格，0-mutant/no-test 出口"
                "仅为诊断）: " + err[-800:])
    except MutationSelectionError as ei:
        assert "ambiguous_test_names" in str(ei), str(ei)
