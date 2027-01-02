"""SEE-1546 WP3 PR-C — gqt measure run 双源批式编排单测（§SPEC-037）。

判据先行（TDD RED）：批式臂（gut_full 一次 + acceptance 私有目录一次）、
逐文件 sink `qa-coverage-hits-{uuid}-{file_key8}`、在树插桩备份/恢复零残留、
coverage-union/1 逐文件 union、canonical-report/1 形状（arms=2、run_uuid
不同、union.valid、not_certified、exploratory、performance.gherkin_probe）、
evidence recipe.arm 显式注入（缺省推断保留向后兼容）、失败臂 → union invalid。
"""

from __future__ import annotations

import json  # gazelle:include_dep //:cli_subproc_py_info
import os
import re
import subprocess as sp
import sys
from pathlib import Path

import godot_qa_toolkit.measurement.shadowio as shadowio

import pytest

import godot_qa_toolkit.measurement.orchestrator as orch
import godot_qa_toolkit.measurement.arms_stage as arms_stage
from godot_qa_toolkit.measurement.orchestrator import (
    MeasurementError,
    REPORT_VERSION,
    batch_sink_name,
    file_key8,
    run_measurement,
)

TARGET_SRC = """extends RefCounted


func work(n: int) -> int:
\tvar acc = 0
\tfor i in range(n):
\t\tacc += i
\treturn acc


func probe_only() -> int:
\treturn 7
"""

TARGET_SRC_2 = """extends Node


func ready_hook() -> void:
\tset_process(false)
"""


@pytest.fixture(autouse=True)
def _restore_subprocess():
    orig_run = sp.run
    yield
    sp.run = orig_run


@pytest.fixture(autouse=True)
def _dual_arm_restored(monkeypatch):
    """SEE-1623 H4：本文件为双臂编排机制套件（union/crap/收敛/对账）——
    acceptance 默认暂停契约下占位臂无 bundles_data，union 交集恒空；
    机制测试统一走显式恢复路径（暂停行为本身由 SEE-1623 H4 套件钉）。"""
    monkeypatch.setenv("GQT_MEASUREMENT_GHERKIN_DISABLED", "0")


@pytest.fixture()
def project(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    (root / "addons" / "gut").mkdir(parents=True)
    (root / "addons" / "gut" / "gut_cmdln.gd").write_text("# gut\n")
    (root / "project.godot").write_text(
        'config_version=5\n[application]\nconfig/name="canon-fixture"\n')
    (root / ".gutconfig.json").write_text(json.dumps(
        {"dirs": ["res://tests/"], "include_subdirs": True,
         "prefix": "test_"}))
    (root / "tests" / "unit").mkdir(parents=True)
    (root / "tests" / "unit" / "test_game.gd").write_text(
        "extends GutTest\nfunc test_ok() -> void:\n\tassert_true(true)\n")
    feats = root / "addons" / "gqt_gherkin" / "features"
    feats.mkdir(parents=True)
    (feats / "demo.feature").write_text(
        "Feature: F\n  Scenario Outline: s\n    Then hp is <left>\n"
        "    # types: <hp>:int, <left>:numeric\n    Examples:\n"
        "      | hp | left |\n      | 10 | 7    |\n")
    game = root / "src_game"
    game.mkdir()
    (game / "cell.gd").write_text(TARGET_SRC)
    (game / "node.gd").write_text(TARGET_SRC_2)
    from tests.unit.gherkin_fixtures import ensure_addon_metadata
    ensure_addon_metadata(root)
    return root


from tests.support.canonical_report import FakeGodot  # SEE-1658 S4 单源


def _recipe(project: Path, tmp_path: Path) -> tuple[dict, Path]:
    from godot_qa_toolkit.measurement.recipe import build_recipe
    recipe, error = build_recipe(project)
    assert error is None, error
    path = tmp_path / "recipe.json"
    path.write_text(json.dumps(recipe), encoding="utf-8")
    return recipe, path


def _targets(project: Path) -> list[str]:
    return sorted(str(p) for p in (project / "src_game").glob("*.gd"))


def test_file_key8_and_batch_sink_name():
    rel = "src_game/cell.gd"
    k = file_key8(rel)
    assert re.fullmatch(r"[0-9a-f]{8}", k)
    name = batch_sink_name("uuid-1", rel)
    assert name == f"qa-coverage-hits-uuid-1-{k}.txt"


def test_run_canonical_happy_shape(project: Path, tmp_path: Path):
    recipe, rpath = _recipe(project, tmp_path)
    fake = FakeGodot(project)
    sp.run = fake
    report = run_measurement(project, _targets(project), recipe)
    assert report["report_version"] == REPORT_VERSION
    assert len(report["arms"]) == 2
    arms = {a["arm"] for a in report["arms"]}
    assert arms == {"gut_full", "gherkin"}
    uuids = {a["run_uuid"] for a in report["arms"]}
    assert len(uuids) == 2  # 两臂 run_uuid 必不同
    assert report["union"]["valid"] is True
    assert report["certification"]["status"] == "not_certified"
    assert report["evidence_level"] == "exploratory"
    assert report["diagnostic_only"] is True
    assert "gherkin_probe" in report["performance"]
    assert all(u["valid"] for u in report["unions"])
    assert report["unmeasured"] == []


def test_union_covers_union_not_average(project: Path, tmp_path: Path):
    recipe, _ = _recipe(project, tmp_path)
    fake = FakeGodot(project)  # acceptance 臂半量命中
    sp.run = fake
    report = run_measurement(project, _targets(project), recipe)
    by_file = {u["file"]: u for u in report["unions"]}
    cell = by_file["res://src_game/cell.gd"]
    a_cov = cell["arms"][0]["covered"]
    b_cov = cell["arms"][1]["covered"]
    assert cell["union"]["covered"] == 5  # ∪C 全量（cell.gd 共 5 个探针行）
    assert b_cov < 5  # acceptance 臂确为半量（平均会被此断言拆穿）
    assert cell["union"]["total"] == 5
    assert cell["comparable"] is True  # canonical 同配方


def test_tree_restored_and_no_residue(project: Path, tmp_path: Path):
    recipe, _ = _recipe(project, tmp_path)
    before = {p: p.read_bytes() for p in (project / "src_game").glob("*.gd")}
    fake = FakeGodot(project)
    sp.run = fake
    run_measurement(project, _targets(project), recipe)
    for p, data in before.items():
        assert p.read_bytes() == data  # 在树插桩恢复零残留
    assert not list(project.glob("qa-coverage-hits-*.txt"))  # sink 落盘即清
    import glob as g
    from godot_qa_toolkit.measurement.backup import _backup_base
    # SEE-1665：备份根随项目树（<root>/.qa-cache/gqt-canonical-backups-<uid>）
    assert g.glob(str(_backup_base(project) / "*")) == []  # 备份目录已清


def _find_sets(obj, path="$"):
    hits = []
    if isinstance(obj, (set, frozenset)):
        hits.append(path)
    elif isinstance(obj, dict):
        for k, v in obj.items():
            hits += _find_sets(v, f"{path}.{k}")
    elif isinstance(obj, (list, tuple)):
        for i, v in enumerate(obj):
            hits += _find_sets(v, f"{path}[{i}]")
    return hits


def test_report_json_serializable_no_set_leak(project: Path, tmp_path: Path):
    """SEE-1619 C3-R2：report 含 set → measure run 写盘 TypeError
    （A/A 三轮全 rc=1 的根因）。回归判据：报告树零 set。"""
    import json as _json
    recipe, _ = _recipe(project, tmp_path)
    fake = FakeGodot(project)
    sp.run = fake
    report = run_measurement(project, _targets(project), recipe)
    hits = _find_sets(report)
    assert hits == [], f"set 泄漏: {hits[:6]}"
    _json.dumps(report, ensure_ascii=False, indent=2)


def test_gut_arm_uses_config_face_acceptance_uses_private_dir(
        project: Path, tmp_path: Path):
    recipe, _ = _recipe(project, tmp_path)
    fake = FakeGodot(project)
    sp.run = fake
    run_measurement(project, _targets(project), recipe)
    gut_calls = [c for c in fake.calls if any(
        x == "-s" for x in c) and "gut_cmdln.gd" in " ".join(c)]
    assert len(gut_calls) == 2  # §SPEC-051：face 1 轮 + acceptance 1 共享组×1 遍
    # （SEE-1619 §SPEC-005：acceptance 按 gherkin_shards 共享分片；
    # §SPEC-051 改判：默认（自适应关）只跑一遍，旧 3 遍默认退役）
    gdirs = [" ".join(x for x in c if str(x).startswith("-gdir="))
             for c in gut_calls]
    # 两臂均按分片扇出（-gdir 均在）：face 分片引用 gutconfig 目录，
    # acceptance 分片引用私有 .gqt-run 套件
    face = [g for g in gdirs if ".gqt-run-" not in g]
    suite = [g for g in gdirs if ".gqt-run-" in g]
    assert len(face) == 1 and len(suite) == 1
    assert "res://tests/" in face[0]
    # 共享组语义：同组 reps 复用同一 suite（-gdir 恒同），rep 间隔离靠
    # 独立进程 + 独立 XDG，非独立套件目录
    assert len(set(suite)) == 1 and len(suite) == 1


def test_unparseable_target_isolated_not_fatal(project: Path, tmp_path: Path):
    (project / "src_game" / "broken.gd").write_text("func broken(:\n")
    recipe, _ = _recipe(project, tmp_path)
    fake = FakeGodot(project)
    sp.run = fake
    report = run_measurement(project, _targets(project), recipe)
    lanes = {u["file"]: u["reason"] for u in report["unmeasured"]}
    assert any("broken.gd" in f for f in lanes)
    assert len(report["unions"]) == 2  # 其余两文件照常测
    assert report["arms"][0]["bundles"] == 2


def test_invalid_recipe_raises(project: Path, tmp_path: Path):
    recipe, _ = _recipe(project, tmp_path)
    recipe["recipe_hash"] = "0" * 64
    sp.run = FakeGodot(project)
    with pytest.raises(MeasurementError, match="recipe"):
        run_measurement(project, _targets(project), recipe)


def test_gut_launch_failure_makes_arm_invalid(project: Path, tmp_path: Path):
    recipe, _ = _recipe(project, tmp_path)
    fake = FakeGodot(project)
    fake.returncode = 1
    fake.stderr_text = "ERROR: Cannot open project"
    sp.run = fake
    report = run_measurement(project, _targets(project), recipe)
    assert report["ok"] is False
    states = {a["arm"]: a["state"] for a in report["arms"]}
    assert "invalid" in states.values()
    assert report["union"]["valid"] is False


def test_gut_timeout_records_wall_and_sentinel(project, tmp_path, monkeypatch):
    """超时墙钟如实记录（首跑缺陷修复锚）：wall_s>0、timed_out 哨兵进
    bundle、invalid_reason=timeout——超时本身也是 §SPEC-039 门量证据。"""
    import time as _t

    from godot_qa_toolkit.measurement import orchestrator as orch
    recipe, _ = _recipe(project, tmp_path)
    sp.run = FakeGodot(project)

    def fake_gut(root, gut_args, timeout_s, env=None, gate_root=None):
        _t.sleep(0.01)
        raise orch.MeasurementError(f"GUT timed out after {timeout_s}s")

    monkeypatch.setattr(shadowio, "_run_one_gut", fake_gut)
    report = run_measurement(project, _targets(project), recipe)
    for arm in report["arms"]:
        assert arm["timed_out"] is True
        assert arm["wall_s"] > 0
        assert arm["invalid_reason"] == "shard_timeout"  # §SPEC-PLANFIRST 细分
    assert report["ok"] is False


def test_evidence_arm_injection_explicit_and_default():
    from godot_qa_toolkit.coverage.evidence import build_bundle, build_run_record
    b = build_bundle(
        run_uuid="u", file_path="res://x.gd", gd_source=TARGET_SRC,
        tests_glob=None, hits_lines=[], probes_fired=0, gut_ok=True,
        run_error=False, timeout=False, zero_tests=False, vacuous=False,
        arm="gherkin")
    assert b["recipe"]["arm"] == "gherkin"  # 显式注入
    b2 = build_bundle(
        run_uuid="u", file_path="res://x.gd", gd_source=TARGET_SRC,
        tests_glob="res://tests/unit/x.gd", hits_lines=[], probes_fired=0,
        gut_ok=True, run_error=False, timeout=False, zero_tests=False,
        vacuous=False)
    assert b2["recipe"]["arm"] == "gut_core"  # 缺省推断保留（向后兼容）
    b3 = build_bundle(
        run_uuid="u", file_path="res://x.gd", gd_source=TARGET_SRC,
        tests_glob=None, hits_lines=[], probes_fired=0, gut_ok=True,
        run_error=False, timeout=False, zero_tests=False, vacuous=False)
    assert b3["recipe"]["arm"] == "gut_full"
    rec = build_run_record(run_uuid="u", file_path="res://x.gd",
                           gd_source=TARGET_SRC, tests_glob=None,
                           probe_manifest={}, arm="gut_full")
    assert rec["recipe"]["arm"] == "gut_full"


def test_cli_canonical_end_to_end(project: Path, tmp_path: Path,
                                  monkeypatch):
    import io
    from contextlib import redirect_stdout

    from godot_qa_toolkit.cli import build_parser

    # §SPEC-075：CI 纯净环境无 godot——CLI 前置校验需可解析到存在且可
    # 执行的二进制（FakeGodot 负责 GUT 执行，不依赖真实 godot）
    monkeypatch.setenv("GQT_GODOT_BIN", sys.executable)
    recipe, rpath = _recipe(project, tmp_path)
    sp.run = FakeGodot(project)
    out_path = tmp_path / "canonical.json"
    parser = build_parser()
    args = parser.parse_args(["measure", "run", str(project / "src_game"),
        "--project-root", str(project),
        "--recipe", str(rpath), "--out", str(out_path),
    ])
    buf = io.StringIO()
    with redirect_stdout(buf):
        code = args.func(args)
    assert code == 0
    doc = json.loads(out_path.read_text(encoding="utf-8"))
    assert doc["report_version"] == REPORT_VERSION
    assert len(doc["arms"]) == 2
    assert doc["certification"]["status"] == "not_certified"
    assert "gherkin_probe" in doc["performance"]
    assert doc["ok"] is True


def test_zero_executable_file_gets_vacuous_lane_not_no_probe(
        project: Path, tmp_path: Path):
    """§SPEC-042 (D2 RED)：零可执行行文件（纯 signal 声明）必须进显式
    vacuous 车道，不再误报 no_probe_fired——no_probe 只属于「有可执行面
    但探针未点火」的文件。"""
    (project / "src_game" / "decl.gd").write_text(
        "extends RefCounted\n\nsignal alpha\nsignal beta\n")
    recipe, _ = _recipe(project, tmp_path)
    sp.run = FakeGodot(project)
    report = run_measurement(project, _targets(project), recipe)
    vac = [u for u in report["unions"] if "decl.gd" in u["file"]]
    assert vac, "decl.gd 应仍参与 union 披露"
    assert vac[0]["valid"] is False  # §SPEC-036 严格 invalid 语义不变
    assert "vacuous" in (vac[0]["invalid_reason"] or "")
    assert "no_probe_fired" not in (vac[0]["invalid_reason"] or "")


def test_measurable_subset_and_unmeasurable_disclosure(
        project: Path, tmp_path: Path):
    """§SPEC-043 (D3)：报告必须给出 measurable 子集 union 有效性、
    unmeasurable 清单及原因；measurable + unmeasurable == 全集（禁止
    静默排除）。"""
    (project / "src_game" / "decl.gd").write_text(
        "extends RefCounted\n\nsignal alpha\nsignal beta\n")
    recipe, _ = _recipe(project, tmp_path)
    sp.run = FakeGodot(project)
    report = run_measurement(project, _targets(project), recipe)
    u = report["union"]
    assert u["measurable"]["all_valid"] is True
    assert u["measurable"]["files"] >= 2
    assert u["measurable"]["files"] + len(u["unmeasurable"]) == u["files"]
    reasons = {x["file"]: x["reason"] for x in u["unmeasurable"]}
    assert any("decl.gd" in f for f in reasons)
    assert all(r for r in reasons.values())  # 原因非空——禁止静默排除


def test_flag_mode_registers_finalizer_via_hook_and_project_godot_untouched(
        project: Path, tmp_path: Path):
    """§SPEC-062A：finalizer 经 GUT pre_run_script 通道注册——GUT 调用
    窗口内 project.godot 与原文逐字节一致（autoload 表零变化）、flusher
    与 pre-hook 文件在场、argv 带 -gpre_run_script；run 结束后零残留。"""
    recipe, _ = _recipe(project, tmp_path)
    before_pg = (project / "project.godot").read_text(encoding="utf-8")
    fake = FakeGodot(project)
    sp.run = fake
    run_measurement(project, _targets(project), recipe)
    assert len(fake.pg_at_gut) == 2  # §SPEC-051：face 1 + acceptance 1 遍
    for pg_text, flusher in zip(fake.pg_at_gut, fake.flusher_at_gut):
        # 测量窗口内 project.godot 零 diff（不再注入 autoload 注册行）
        assert pg_text == before_pg
        assert flusher is True
    for argv in fake.calls:
        if "gut_cmdln.gd" in " ".join(argv):
            assert "-gpre_run_script=res://addons/gqt_cov_pre_hook.gd" in argv
    assert (project / "project.godot").read_text(
        encoding="utf-8") == before_pg
    assert not (project / "addons" / "gqt_cov_flusher.gd").exists()
    assert not (project / "addons" / "gqt_cov_pre_hook.gd").exists()


def test_flag_instrument_zero_io_hit_lines_and_substitution():
    """§SPEC-046 静态扫描门：命中点只允许 `__qa_cov_probe_m[id] = 1` 内存
    flag 标记——生成物任何位置不得出现 FileAccess/store/write/append 等
    I/O token，也不得出现自定义 probe 函数调用；sink 名等长替换后除 sink
    名外逐字节一致且插桩产物仍合法。"""
    from gdtoolkit.parser import parser as gd_parser
    from godot_qa_toolkit.coverage.runner import instrument

    inst_a, manifest_a = instrument(
        TARGET_SRC, "qa-coverage-hits-aaaa-12345678.txt", flags=True)
    hit_lines = re.findall(
        r"^\s*__qa_cov_probe_m_[0-9a-f]{8}\[(\d+)\] = 1$", inst_a, re.M)
    assert sorted(map(int, hit_lines)) == list(range(len(manifest_a)))
    # 零 I/O / 零自定义函数调用 token（§SPEC-046 静态扫描）
    for token in ("FileAccess", "store_string", "store_line", "append",
                  ".close(", "__qa_cov_probe_hit(", "__qa_cov_probe_1"):
        assert token not in inst_a, f"forbidden token {token!r} in hit path"
    assert re.search(r"static var __qa_cov_probe_m_[0-9a-f]{8}: Array = "
                      r"__qa_cov_probe_reg_[0-9a-f]{8}\(\)", inst_a)
    assert "arr.resize(%d)" % len(manifest_a) in inst_a
    inst_b = inst_a.replace("qa-coverage-hits-aaaa-12345678.txt",
                            "qa-coverage-hits-bbbb-12345678.txt")
    assert inst_b.count("qa-coverage-hits-bbbb-12345678.txt") == \
        inst_a.count("qa-coverage-hits-aaaa-12345678.txt")
    assert inst_b.replace("qa-coverage-hits-bbbb-12345678.txt",
                          "qa-coverage-hits-aaaa-12345678.txt") == inst_a
    gd_parser.parse(inst_b)


def test_flag_drain_io_bounded_by_files_not_events():
    """§SPEC-046：统一落盘只在 finalizer 的 _exit_tree 单循环里进行——
    FileAccess 每 sink 恰好一次 open（主+回退两形态）、一次写循环；写入
    次数由文件数决定，不随命中事件数增长。"""
    from godot_qa_toolkit.measurement.probe_templates import _FLUSHER_GD
    assert _FLUSHER_GD.count("FileAccess.open") == 2  # 主 + 回退
    assert _FLUSHER_GD.count("store_line") == 1
    assert _FLUSHER_GD.count("func _notification") == 1  # §SPEC-062A PREDELETE
    # 除 open（主+回退）与模式枚举外无任何其他 FileAccess 用法
    fa_uses = re.findall(r"FileAccess\.\w+", _FLUSHER_GD)
    assert sorted(fa_uses) == ["FileAccess.READ_WRITE", "FileAccess.WRITE",
                               "FileAccess.open", "FileAccess.open"]


def test_canonical_diagnose_shape_and_restore(project: Path,
                                              tmp_path: Path):
    """§SPEC-048：诊断模式逐 feature 输出基线/插桩两腿墙钟、wait 步数与
    归因；运行后树零残留（插桩与 finalizer 全部恢复）。"""
    from godot_qa_toolkit.measurement.diagnose import (
    run_measurement_diagnose,
)

    recipe, _ = _recipe(project, tmp_path)
    fake = FakeGodot(project)
    sp.run = fake
    out = tmp_path / "diag.json"
    before = {p: p.read_bytes() for p in (project / "src_game").glob("*.gd")}
    report = run_measurement_diagnose(
        project, _targets(project), recipe, ["demo"],
        timeout_s=60, progress_out=str(out))
    assert report["report_version"] == "canonical-diagnostic/1"
    assert report["instrumentation"]["files"] == 2
    f = report["features"][0]
    assert f["key"] == "demo"
    assert f["baseline"]["wall_s"] >= 0
    assert f["instrumented"]["wall_s"] >= 0
    assert f["instrumented"]["timed_out"] is False
    assert f["wait_commands"] == 0  # demo.feature 无 wait 步骤
    assert f["attribution"]
    assert f["instrumented"]["hit_files"] >= 1
    assert out.is_file()
    for path, data in before.items():
        assert path.read_bytes() == data  # 零残留
    assert not (project / "addons" / "gqt_cov_flusher.gd").exists()
    import glob as g
    from godot_qa_toolkit.measurement.orchestrator import _backup_base
    # SEE-1665：备份根随项目树
    assert g.glob(str(_backup_base(project) / "*")) == []


def test_flag_var_names_unique_per_file_no_inheritance_collision():
    """R5 实证缺陷回归：static var 同名在插桩的父/子类脚本间触发
    "member already exists in parent class" Parse Error，且子类探针经继承
    解析到父类数组造成索引越界。per-file 唯一变量名必须消除两者。"""
    import re as _re

    from godot_qa_toolkit.coverage.runner import instrument

    parent_src = "extends Node\n\nfunc p() -> void:\n\tpass\n"
    child_src = "extends \"res://parent.gd\"\n\nfunc c() -> void:\n\tpass\n"
    inst_p, _ = instrument(
        parent_src, "qa-coverage-hits-u1-aaaaaaaa.txt", flags=True)
    inst_c, _ = instrument(
        child_src, "qa-coverage-hits-u1-bbbbbbbb.txt", flags=True)
    var_p = _re.search(r"static var (__qa_cov_probe_m_\w+): Array", inst_p)
    var_c = _re.search(r"static var (__qa_cov_probe_m_\w+): Array", inst_c)
    assert var_p and var_c
    assert var_p.group(1) != var_c.group(1), (
        "per-file static var names must differ (parent/child collision)")
    # 命中线必须引用本文件的唯一名
    assert f"{var_p.group(1)}[" in inst_p
    assert f"{var_c.group(1)}[" in inst_c


def test_flag_var_suffix_fallback_executes():
    """§SPEC-053：sink 名不含 key8 时走 hashlib fallback——该路径必须可
    执行（旧实现 hashlib 未导入，潜伏 NameError）。"""
    from godot_qa_toolkit.coverage.runner import _flag_var_suffix

    suffix = _flag_var_suffix("no-key8-sink-name.txt")
    assert len(suffix) == 8 and all(c in "0123456789abcdef" for c in suffix)
























    # union=None 的文件由调用方按 file-vanished 处理（哨兵键另测）








class FailingConfigFaceGodot(FakeGodot):
    """H-1 反例注入：gut_full 臂（无 .gqt-run-）的 GUT 输出带一个普通
    测试失败（rc=1 + Run Summary 段 [Failed] 形态，非启动失败）。

    S6.3 §SPEC-060a：失败只注入**插桩**运行（-gpre_run_script 在场），
    无插桩懒基线运行保持绿——该失败相对基线是**真新增**，门控语义
    按新口径成立。"""

    def __call__(self, *a, **k):
        r = super().__call__(*a, **k)
        cmd = " ".join(a[0])
        if ("gut_cmdln.gd" in cmd and ".gqt-run-" not in cmd
                and "-gpre_run_script=" in cmd):
            r.returncode = 1
            # SEE-1623 M10：注入失败置于 Run Summary 段（真实引擎的
            # 回显形态）——脚本归属不可知 → 裸名身份与基线/声明匹配。
            r.stderr = ("= Run Summary\n"
                        "- test_font_row_height\n"
                        "  [Failed] Expected row height 12 got 13\n")
        return r










class TwoFailuresConfigFaceGodot(FakeGodot):
    """§SPEC-061b 反例注入：gut_full 臂两个普通失败——字体族（基线内）+
    一个「插桩不容忍」契约测试（原文匹配撞探针行）。"""

    def __call__(self, *a, **k):
        r = super().__call__(*a, **k)
        cmd = " ".join(a[0])
        if "gut_cmdln.gd" in cmd and ".gqt-run-" not in cmd:
            r.returncode = 1
            # SEE-1623 M10：注入失败置于 Run Summary 段（真实回显形态，
            # 脚本归属不可知 → 裸名身份与基线/声明匹配）。
            r.stderr = ("= Run Summary\n"
                        "- test_font_row_height\n"
                        "  [Failed] Expected row height 12 got 13\n"
                        "- test_intolerant_probe_shape\n"
                        "  [Failed] byte-exact source contract sees probe "
                        "lines\n")
        return r
















class UnparseableFaceGodot(FakeGodot):
    """§SPEC-063a 反例注入：gut_full 臂 rc=1 但输出只有通过行（无可解析
    失败名、非启动失败形态）——不可归因失败必须 fail-closed 门控。"""

    def __call__(self, *a, **k):
        r = super().__call__(*a, **k)
        cmd = " ".join(a[0])
        if "gut_cmdln.gd" in cmd and ".gqt-run-" not in cmd:
            r.returncode = 1
            r.stderr = "* test_seen\n  [Passed] all fine\n" \
                       "POST-RUN ENGINE ANOMALY: something odd happened\n"
        return r




class ReconcileBreakerGodot(FakeGodot):
    """§SPEC-063b 反例注入：acceptance 臂输出多执行一个未声明脚本
    （全部 [Passed]）→ 对账 R2 失败。"""

    def __call__(self, *a, **k):
        r = super().__call__(*a, **k)
        cmd = " ".join(a[0])
        if "gut_cmdln.gd" in cmd and ".gqt-run-" in cmd:
            r.stdout = r.stdout + "\nres://somewhere/undeclared_extra.gd" \
                                  "\n* test_undeclared_extra"
        return r




class CrossScriptDuplicateGodot(FakeGodot):
    """§SPEC-063c 反例注入：gut_full 臂两个脚本同名失败 test_duplicate
    （脚本头 + `* test_duplicate` + [Failed] 双段）。

    S6.3 §SPEC-060a：失败只注入**插桩**运行——懒基线运行保持绿，
    两个同名失败相对基线都是真新增，身份豁免语义按新口径成立。"""

    def __call__(self, *a, **k):
        r = super().__call__(*a, **k)
        cmd = " ".join(a[0])
        if ("gut_cmdln.gd" in cmd and ".gqt-run-" not in cmd
                and "-gpre_run_script=" in cmd):
            r.returncode = 1
            r.stderr = (
                "res://tests/unit/test_game.gd\n"
                "* test_duplicate\n"
                "  [Failed] script one instance\n"
                "res://tests/unit/test_other.gd\n"
                "* test_duplicate\n"
                "  [Failed] script two instance\n")
        return r








class MixedSummaryGodot(FakeGodot):
    """§SPEC-064a 反例注入（Revy 新 N-H-1）：gut_full 臂 rc=1，输出含
    已归因基线失败（运行流）+ Run Summary 段新失败（未归因）——混合形态
    必须门控，Summary 失败不得静默丢弃。"""

    def __call__(self, *a, **k):
        r = super().__call__(*a, **k)
        cmd = " ".join(a[0])
        if "gut_cmdln.gd" in cmd and ".gqt-run-" not in cmd:
            r.returncode = 1
            r.stderr = (
                "res://tests/unit/test_game.gd\n"
                "* test_known_baseline\n"
                "  [Failed] known pre-existing\n"
                "Run Summary\n"
                "- test_summary_secret\n"
                "  [Failed] hidden new failure\n")
        return r


def test_intolerant_declared_bypasses_gating_and_disclosed(project, tmp_path):
    """§SPEC-061b：具名声明项旁路失败门控（不门控、不静默），报告逐名
    披露理由并作为覆盖率盲点声明。"""
    recipe, _ = _recipe(project, tmp_path)
    sp.run = TwoFailuresConfigFaceGodot(project)
    report = run_measurement(
        project, _targets(project), recipe,
        baseline_failures={("", "test_font_row_height")},
        intolerant_config={"tests": [{"name": "test_intolerant_probe_shape",
                                      "reason": "byte-exact source contract "
                                                "breaks under probe lines"}]})
    assert report["ok"] is True
    assert report["failures"]["gated"] is False
    assert report["failures"]["arms"]["gut_full"]["new"] == []
    assert report["failures"]["arms"]["gut_full"][
        "instrumentation_intolerant"] == ["::test_intolerant_probe_shape"]
    blk = report["instrumentation_intolerant"]
    assert blk["observed"] == ["::test_intolerant_probe_shape"]
    assert blk["declared"] == [{"name": "test_intolerant_probe_shape",
                                "reason": "byte-exact source contract breaks "
                                          "under probe lines"}]
    assert blk["coverage_blind_spots"] == ["test_intolerant_probe_shape"]
    assert blk["note"]
    assert any(r["score_status"] == "scored"
               for r in report["crap"]["records"])


def test_prep_cache_tampered_registry_quarantined(project, tmp_path,
                                                  monkeypatch):
    """§SPEC-060c 反例（Revy H-3）：篡改缓存内 registry 的 cc_oracle 必须
    quarantine + 回落 fresh 重建——伪造 CC 不得进入评分。"""
    import glob as g
    import json as j

    from godot_qa_toolkit.measurement import prepcache
    monkeypatch.setenv("GQT_CANONICAL_PREP_DIR", str(tmp_path / "prep"))
    recipe, _ = _recipe(project, tmp_path)
    sp.run = FakeGodot(project)
    fresh = run_measurement(project, _targets(project), recipe)
    fid = next(r["function_id"] for r in fresh["crap"]["records"])
    fresh_cc = next(r["cc"] for r in fresh["crap"]["records"]
                    if r["function_id"] == fid)
    assert fresh_cc >= 1

    # 直接篡改缓存条目内的 registry 语义内容（绕过 store 接口）
    entries = g.glob(str(prepcache.prep_dir(project)) + "/*.json")
    assert entries
    for path in entries:
        doc = j.loads(Path(path).read_text(encoding="utf-8"))
        for e in doc.get("registry", {}).get("entries", []):
            e["cc_oracle"] = 99
        Path(path).write_text(j.dumps(doc), encoding="utf-8")

    warm = run_measurement(project, _targets(project), recipe)
    warm_cc = next(r["cc"] for r in warm["crap"]["records"]
                   if r["function_id"] == fid)
    assert warm_cc == fresh_cc, "tampered cached CC must never reach scoring"
    assert warm["crap"]["records"] == fresh["crap"]["records"]
    bad = g.glob(str(prepcache.prep_dir(project)) + "/*.bad")
    assert bad, "tampered entry must be quarantined as .bad"
