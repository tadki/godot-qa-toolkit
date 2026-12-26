"""SEE-1717 §SPEC-027（GQT-018，Owner 终裁：只传 error 级）—— `gqt gut
run` 的诊断透传：

- GUT 自己的 ``[ERROR]:`` 行：source=GUT、level=error，原样透传；
- Godot 引擎 stderr 的 error 行（``SCRIPT ERROR: …`` / ``ERROR: …``）：
  source=Godot、level=error，原样透传——GUT 的 tracker 跟踪不到的
  错误，Godot 的原话（含 ``at: … (res://…:行号)`` 位置行）必须传出来；
- 低于 error 的 GUT 标签（``[WARNING]:`` / ``[INFO]:``）暂不传；
- 测试结果类行（``Failed`` 等）走 ``failures[]``，不进诊断；
- ``ok`` 与退出码跟 GUT 走：GUT 9.6.0 实测（evidence/r13/）对装载
  失败不中断、rc=0，故 ``ok`` 不变；
- 壳侧失败（分片/槽位/拉起/超时/聚合）不进诊断，由 gqt 具名 reason
  走 ``failures[]``——两类可区分。
"""

from __future__ import annotations

import json
import os
import shutil
import types

import pytest

from godot_qa_toolkit.gutrun import _run_summary, cmd_gut_run
from godot_qa_toolkit.gutexec import diagnostics
from godot_qa_toolkit.gutexec import perf
from godot_qa_toolkit.gutexec.parse import extract_gut_diagnostics


def _fix_abundant_snapshot(monkeypatch):
    """SEE-1809 R4：真机例固定充足快照（公开缝）——显式 `--jobs 4` 的
    通道/分片形态不再随门内负载波动（钳制契约本身由「动态上限+具名
    披露」用例另行钉）。断言面零变化。
    SEE-1822：核数与 conftest §SPEC-024 同口径**钉常量 16**（宿主无关）
    ——核数随 `os.cpu_count()` 时 4 核宿主的 CPU 维预算会把 4 片钳成
    单片退冷通道（scripts_dropped 消失）；小核数公式验证走
    `conftest.pin_perf_cores` 换缝，不在此处。"""
    import time as _time

    def _abundant():
        return {"sampled_at": _time.time(), "mem_total_mib": 262144,
                "mem_available_mib": 245760,
                "mem_available_source": "memavailable",
                "cgroup_mem_max_mib": None, "cgroup_headroom_mib": None,
                "load1": 0.0, "load5": 0.0,
                "cores": 16}
    monkeypatch.setattr(perf, "sample_snapshot", _abundant)
    perf.reset_snapshot_cache()


def test_abundant_snapshot_fixture_pins_cores_host_independent(
        tmp_path, monkeypatch):
    """SEE-1822 回归钉（快车道）：真机例的充足快照夹具核数必须宿主无关
    （§SPEC-024 口径钉常量）——核数随 `os.cpu_count()` 时，4 核宿主的
    CPU 维预算（25% 余量 → k_cpu=3//2=1）会把显式 `--jobs 4` 钳成单片
    退冷通道，`scripts_dropped` 随之消失（2026-12-26 真机 CI 两例红）。
    行为断言走公开计划入口：模拟 4 核宿主装上夹具快照后，`gut_run`
    `--jobs 4` 的授予片数不得低于请求。"""
    monkeypatch.setattr(os, "cpu_count", lambda: 4)
    _fix_abundant_snapshot(monkeypatch)
    from godot_qa_toolkit.gutexec import perf as perf_mod

    plan = perf_mod.resolve_entry_plan("gut_run", {
        "entry": "gut_run", "units": {"shard": 4}, "requested_jobs": 4,
        "timeout_s": 120, "project_root": str(tmp_path)})
    with perf_mod.hold(plan):
        pass  # 即取即放：租约在 with 退出时释放
    assert plan["run"]["shards"]["shard"] == 4, plan["run"]["shards"]
    assert plan["effective"]["clamped"] is False, plan["effective"]


def _attach(record, result, channel="cold"):
    """产品落点 `gutrun._land_shard_diagnostics` 本身（CR-M5：不得用测试
    内复制品替身——落点语义（含无诊断零键增量）由产品代码自证）。"""
    from godot_qa_toolkit.gutrun import _land_shard_diagnostics
    _land_shard_diagnostics(record, result, channel)

# 取证原文（evidence/r13/s27-raw-gut.{stdout,stderr}.txt 逐字摘录，
# ANSI 色码保留以验证剥除）
RAW_STDOUT = (
    "---  GUT  ---\n"
    "\x1b[1m[INFO]:  \x1b[0musing [/home/iso/xdg/godot/app_userdata/"
    "[unnamed project]] for temporary output.\n"
    "\x1b[33m[WARNING]:  \x1b[0mIgnoring script "
    "res://tests/unit/test_broken.gd because it does not extend GutTest\n"
    "res://tests/unit/test_ok.gd\n"
    "* test_passes\n"
    "Totals\n"
    "Warnings              1\n"
)
RAW_STDERR = (
    "SCRIPT ERROR: Parse Error: Expected parameter name.\n"
    "          at: GDScript::reload (res://tests/unit/test_broken.gd:4)\n"
    'ERROR: Failed to load script "res://tests/unit/test_broken.gd" '
    'with error "Parse error".\n'
)


def test_resident_merged_log_diagnostics_extracted():
    """S-23 + H-1（Harden）：常驻片腿日志合流（stdout=引擎+GUT 合流面、
    stderr 恒空）——resident 通道下引擎 error 块从 stdout 提取，条目
    集合与冷通道形态**逐条一致**（顺序、文本、来源、脚本归属、级别
    全等，不只是来源/级别）；诊断缺失或形态漂移即 RED（2902c91 只扫
    stderr；e3194dc 首版只断言来源与级别）。"""
    result = types.SimpleNamespace(status="passed",
                                   stdout=RAW_STDOUT + RAW_STDERR,
                                   stderr="")
    record = {"shard": 2, "status": "passed"}
    _attach(record, result, channel="resident")
    diags = record["gut_diagnostics"]
    # 冷通道参照形态：同一组取证原文按冷通道分离流（GUT→stdout、
    # 引擎→stderr）提取——合流提取不得改变条目集合。
    cold = extract_gut_diagnostics(RAW_STDOUT, RAW_STDERR)
    assert cold, "冷通道参照本身必须产出诊断条目"
    assert diags == cold, (diags, cold)


def test_cold_channel_ignores_engine_blocks_in_stdout():
    """冷通道保持既有口径：引擎块只从 stderr 提取——同一份合流文本放
    在 stdout、stderr 留空时零诊断（对 2902c91 逐字节一致的前提）。"""
    result = types.SimpleNamespace(status="passed",
                                   stdout=RAW_STDOUT + RAW_STDERR,
                                   stderr="")
    record = {"shard": 0, "status": "passed"}
    _attach(record, result, channel="cold")
    assert "gut_diagnostics" not in record


def test_gut_error_tag_line_is_error_level():
    """GUT 自己打 `[ERROR]:` 标签的行 → error，source=GUT。"""
    diags = extract_gut_diagnostics(
        "\x1b[31m[ERROR]:\x1b[0m something failed loudly\n", "")
    assert len(diags) == 1
    assert diags[0]["level"] == "error"
    assert diags[0]["source"] == "GUT"
    assert diags[0]["text"] == "[ERROR]: something failed loudly"


def test_godot_error_lines_passed_with_godot_source():
    """Godot 引擎 stderr 的 error 块（头行 + at: 位置行）→ source=godot、
    level=error、带脚本路径——GUT tracker 跟踪不到的错误原话传出；
    backtrace 帧行不逐条透传。"""
    stderr = (
        "SCRIPT ERROR: Parse Error: Expected parameter name.\n"
        "          at: GDScript::reload (res://tests/unit/test_broken.gd:4)\n"
        "          GDScript backtrace (most recent call first):\n"
        "              [0] _parse_script "
        "(res://addons/gut/test_collector.gd:76)\n"
        "              [1] add_script (res://addons/gut/gut.gd:1053)\n"
        'ERROR: Failed to load script "res://tests/unit/test_broken.gd" '
        'with error "Parse error".\n'
    )
    diags = extract_gut_diagnostics("", stderr)
    assert len(diags) == 3, diags
    assert all(d["source"] == "godot" for d in diags)
    assert all(d["level"] == "error" for d in diags)
    texts = [d["text"] for d in diags]
    assert texts[0] == ("SCRIPT ERROR: Parse Error: "
                        "Expected parameter name.")
    assert texts[1] == ("          at: GDScript::reload "
                        "(res://tests/unit/test_broken.gd:4)")
    assert texts[2] == ('ERROR: Failed to load script '
                        '"res://tests/unit/test_broken.gd" with error '
                        '"Parse error".')
    scripts = {d.get("script") for d in diags}
    assert "res://tests/unit/test_broken.gd" in scripts
    assert not any("test_collector" in d["text"] for d in diags), \
        "backtrace 帧行不逐条透传"


def test_engine_error_block_attributed_to_tests_not_passed():
    """归属规则（修订 67 S-20 收紧）：调用栈帧落在测试面且函数名以
    `test` 开头的引擎错误块不重复列——测试失败时 §SPEC-015 已在
    failures[].detail，全绿的跑不列被断言为预期的 push_error。"""
    stderr = (
        "SCRIPT ERROR: assert_always: expected push_error\n"
        "          at: GDScript::push_error (res://tests/unit/test_ok.gd:6)\n"
        "          GDScript backtrace (most recent call first):\n"
        "              [0] test_pushes (res://tests/unit/test_ok.gd:7)\n"
    )
    assert extract_gut_diagnostics("", stderr) == []


def test_engine_error_in_test_file_non_test_func_passes_through():
    """S-20：帧行在测试文件里但函数名不以 `test` 开头（装载期 `_init`）
    的引擎错误块不算归属到测试——必须透传（此前实现整块跳过会静默
    丢掉装载测试脚本时的引擎错误）。"""
    stderr = (
        "SCRIPT ERROR: Parse Error: bad init\n"
        "          at: GDScript::reload "
        "(res://tests/unit/test_widget.gd:3)\n"
        "          GDScript backtrace (most recent call first):\n"
        "              [0] _init (res://tests/unit/test_widget.gd:5)\n"
    )
    diags = extract_gut_diagnostics("", stderr)
    assert len(diags) == 2, diags
    assert all(d["source"] == "godot" and d["level"] == "error"
               for d in diags)
    assert diags[0]["text"].startswith("SCRIPT ERROR: Parse Error: bad init")
    assert diags[0]["script"] == "res://tests/unit/test_widget.gd"
    assert "at: GDScript::reload" in diags[1]["text"]


def test_user_error_variants_are_godot_source():
    """`USER ERROR:` / `USER SCRIPT ERROR:` 同走 godot 来源。"""
    diags = extract_gut_diagnostics(
        "", "USER ERROR: boom\nUSER SCRIPT ERROR: boom again\n")
    assert [d["source"] for d in diags] == ["godot", "godot"]
    assert all(d["level"] == "error" for d in diags)


def test_sub_error_gut_tags_not_passed():
    """GUT 的 `[WARNING]:` / `[INFO]:` 行（低于 error）暂不传。"""
    diags = extract_gut_diagnostics(RAW_STDOUT, "")
    assert diags == [], "低于 error 的 GUT 标签不透传"


def test_gut_error_lines_deduplicated_by_text():
    """S-21：GUT `[ERROR]:` 行按文本去重——同一行出现两次只出一条
    （恢复 a2d55cf 的语义；拆分时曾丢失）。"""
    line = "\x1b[31m[ERROR]:\x1b[0m duplicate boom\n"
    diags = extract_gut_diagnostics(line + line, "")
    assert len(diags) == 1, diags
    assert diags[0]["level"] == "error" and diags[0]["source"] == "GUT"
    assert diags[0]["text"] == "[ERROR]: duplicate boom"


def test_engine_block_lines_deduplicated_by_text():
    """引擎块的头行文本去重同样在场（两处同口径）。"""
    stderr = "ERROR: same load failure\nERROR: same load failure\n"
    diags = extract_gut_diagnostics("", stderr)
    assert len(diags) == 1, diags
    assert diags[0]["text"] == "ERROR: same load failure"


def test_result_lines_do_not_enter_diagnostics():
    """测试结果类行（`* test_x`、`[Failed]`、Totals）不进 gut_diagnostics。"""
    src = ("res://tests/unit/test_ok.gd\n* test_passes\n"
           "  - test_passes\n[Failed]\nTotals\n------\nTests 1\n")
    assert extract_gut_diagnostics(src, "") == []


def test_record_carries_diagnostics_with_sources():
    """片记录带 gut_diagnostics（引擎来源在场），summary 拍平带 shard。"""
    result = types.SimpleNamespace(status="passed", stdout=RAW_STDOUT,
                                   stderr=RAW_STDERR)
    record = {"shard": 3, "status": "passed"}
    _attach(record, result)
    sources = {d["source"] for d in record["gut_diagnostics"]}
    assert sources == {"godot"}


def test_shell_failure_not_wrapped_as_gut():
    """壳侧失败（无输出文本的 run_error）不得被包装成诊断——记录零
    gut_diagnostics 键，壳的具名原因走 failures[]（既有路径）。"""
    result = types.SimpleNamespace(status="run_error", stdout="", stderr="")
    record = {"shard": 1, "status": "run_error"}
    _attach(record, result)
    assert "gut_diagnostics" not in record


def test_summary_flattens_with_shard_and_zero_key_increment():
    """summary 拍平带 shard 号；无诊断时零键增量。"""

    def _fake_args():
        return types.SimpleNamespace(jobs=1)

    shards = [{"shard": 0, "scripts": []}]
    records = [
        {"shard": 0, "status": "passed",
         "tests_ran": 1, "pass_count": 1, "fail_count": 0,
         "gut_diagnostics": [{"source": "godot", "level": "error",
                              "text": "SCRIPT ERROR: Parse Error: x",
                              "script": "res://tests/unit/test_broken.gd"}]},
    ]
    face_cfg = {"include_subdirs": True}
    summary = _run_summary(_fake_args(), "dir", [], face_cfg, shards,
                           records, [])
    flat = summary["gut_diagnostics"]
    assert flat and flat[0]["shard"] == 0
    assert flat[0]["source"] == "godot" and flat[0]["level"] == "error"

    clean_records = [{"shard": 0, "status": "passed",
                      "tests_ran": 1, "pass_count": 1, "fail_count": 0}]
    clean = _run_summary(_fake_args(), "dir", [], face_cfg, shards,
                         clean_records, [])
    assert "gut_diagnostics" not in clean


@pytest.mark.real_godot
def test_gut_run_load_failure_diagnostics_passthrough_real_godot(
        tmp_path, capsys, monkeypatch):
    """§SPEC-027 真机端到端（Owner 终裁只传 error 级）：解析失败脚本在
    场时 `gut run` 的 ok 与退出码跟 GUT 走（GUT 9.6 不中断 → ok=true、
    rc=0）；GUT 的 [WARNING] 行不透传；Godot 的两条 error 原话（含
    at: 位置行）以 source=Godot 透传；壳侧失败（failures=[]）与 GUT/
    Godot 诊断可区分。"""
    from tests.support.real_godot import (require_gut_addon_src,
                                          require_real_godot)

    godot_bin = require_real_godot()
    monkeypatch.setenv("GQT_AUTO_IMPORT", "1")
    root = tmp_path / "proj"
    root.mkdir()
    (root / "project.godot").write_text("config_version=5\n",
                                        encoding="utf-8")
    shutil.copytree(require_gut_addon_src(), root / "addons" / "gut")
    (root / "tests" / "unit").mkdir(parents=True)
    (root / "tests" / "unit" / "test_ok.gd").write_text(
        "extends GutTest\n\n\nfunc test_passes() -> void:\n"
        "\tassert_true(true)\n", encoding="utf-8")
    (root / "tests" / "unit" / "test_broken.gd").write_text(
        "extends GutTest\n\n\nfunc test_broken(:\n"
        "\tthis line is not valid gdscript +++\n", encoding="utf-8")
    monkey_env = {"GQT_GODOT_BIN": godot_bin}
    old = {k: os.environ.get(k) for k in monkey_env}
    os.environ.update(monkey_env)
    from godot_qa_toolkit.cli import build_parser

    try:
        args = build_parser().parse_args(
            ["gut", "run", "--project-root", str(root),
             "--jobs", "1", "--timeout", "120"])
        rc = cmd_gut_run(args)
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    captured = capsys.readouterr()
    out = json.loads(captured.out)
    # ok 与退出码跟 GUT 走：不中断 → ok=true、rc=0
    assert rc == 0 and out["ok"] is True, out
    diags = out["summary"]["gut_diagnostics"]
    assert diags, "Godot 的 error 原话应透传出场"
    assert all(d["level"] == "error" for d in diags)
    sources = {d["source"] for d in diags}
    assert sources == {"godot"}, sources
    texts = "\n".join(d["text"] for d in diags)
    assert "Parse Error: Expected parameter name." in texts
    assert "at: GDScript::reload" in texts
    assert 'Failed to load script "res://tests/unit/test_broken.gd"' in texts
    scripts = {d.get("script") for d in diags}
    assert "res://tests/unit/test_broken.gd" in scripts
    assert not any("does not extend GutTest" in d["text"] for d in diags), \
        "低于 error 的 GUT [WARNING] 行不透传"
    # 壳侧失败与诊断可区分：ok=true 时 failures=[]（壳无失败）
    assert out["failures"] == []


def _write_min_project(root, gut_src, files):
    (root / "project.godot").write_text("config_version=5\n",
                                        encoding="utf-8")
    shutil.copytree(gut_src, root / "addons" / "gut")
    (root / "tests" / "unit").mkdir(parents=True)
    for name, body in files.items():
        (root / "tests" / "unit" / name).write_text(body, encoding="utf-8")


def _run_gut_real(root, godot_bin, *extra):
    """真机调用封装：GQT_GODOT_BIN 注入 → cmd_gut_run → (rc, JSON)。"""
    monkey_env = {"GQT_GODOT_BIN": godot_bin}
    old = {k: os.environ.get(k) for k in monkey_env}
    os.environ.update(monkey_env)
    from godot_qa_toolkit.cli import build_parser
    import io
    import contextlib

    try:
        args = build_parser().parse_args(
            ["gut", "run", "--project-root", str(root), *extra])
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = cmd_gut_run(args)
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    return rc, json.loads(buf.getvalue())


GREEN_GD = ("extends GutTest\n\n\nfunc test_passes() -> void:\n"
            "\tassert_true(true)\n")
BROKEN_GD = ("extends GutTest\n\n\nfunc test_broken(:\n"
             "\tthis line is not valid gdscript +++\n")
# load() 非 null 但 can_instantiate()==false 的包装脚本（extends 目标缺失，
# SEE-1615 §SPEC-HANG 的 KOL 实测形态）
WRAPPER_GD = ("extends \"res://tests/unit/does_not_exist_base.gd\"\n\n\n"
              "func test_wrapper() -> void:\n\tassert_true(true)\n")


def _godot_diag_texts(out):
    diags = out["summary"].get("gut_diagnostics") or []
    return [d for d in diags if d["source"] == "godot"], "\n".join(
        d["text"] for d in diags if d["source"] == "godot")


@pytest.mark.real_godot
def test_gut_run_resident_load_failure_diagnostics_real_godot(
        tmp_path, capsys, monkeypatch):
    """SEE-1728 §SPEC-003(a) 真机（常驻通道，旧用例改钉）：jobs=4 两份脚本
    （绿测 + 解析坏测）→ 坏测片被宿主预检剔出执行清单（scripts_dropped），
    其余片照跑 → ok=true、rc=0、failures=[]；Godot 的 Parse Error 原话经
    gut_diagnostics（source=godot）点名，坏脚本不在 executed_scripts。"""
    from tests.support.real_godot import (require_gut_addon_src,
                                          require_real_godot)

    godot_bin = require_real_godot()
    monkeypatch.setenv("GQT_AUTO_IMPORT", "1")
    _fix_abundant_snapshot(monkeypatch)
    root = tmp_path / "proj"
    root.mkdir()
    _write_min_project(root, require_gut_addon_src(),
                       {"test_ok.gd": GREEN_GD, "test_broken.gd": BROKEN_GD})
    rc, out = _run_gut_real(root, godot_bin, "--jobs", "4",
                            "--timeout", "120")
    # 改钉（SEE-1728）：旧断言 rc==1 / ok=False / failures 非空是 A 生效前的
    # 拒片形态；A 之后坏脚本被剔除、其余照跑 → 与冷通道等价。
    assert rc == 0 and out["ok"] is True, out
    assert out["failures"] == []
    bad_shard = next(s for s in out["summary"]["shards"]
                     if "res://tests/unit/test_broken.gd" in s["scripts"])
    assert bad_shard["scripts_dropped"] == ["res://tests/unit/test_broken.gd"]
    assert bad_shard["status"] == "not_run"
    godot_diags, texts = _godot_diag_texts(out)
    assert godot_diags, "Godot 的 error 原话应经合流腿日志透传"
    assert all(d["level"] == "error" for d in godot_diags)
    assert "Parse Error" in texts
    assert "res://tests/unit/test_broken.gd" in texts
    assert not any("res://tests/unit/test_broken.gd" in s.get(
        "executed_scripts") or [] for s in out["summary"]["shards"])
    # GUT 的 [WARNING]/[INFO] 不透传（低于 error）
    assert not any("does not extend GutTest" in d["text"]
                   for d in out["summary"].get("gut_diagnostics") or [])


@pytest.mark.real_godot
def test_gut_run_channels_agree_on_load_failure_real_godot(
        tmp_path, monkeypatch):
    """§SPEC-003(a) 真机：同一选面（绿测 + 解析坏测）三种形态——`--jobs 1`
    （冷通道单片）、`--jobs 4`（常驻分片）、显式两脚本 `--jobs 1`（常驻单片）
    ——ok、退出码、summary.totals 三项一致；坏脚本每次经 gut_diagnostics
    （source=godot，含 Parse Error 与路径）点名且不在 executed_scripts。"""
    from tests.support.real_godot import (require_gut_addon_src,
                                          require_real_godot)

    godot_bin = require_real_godot()
    monkeypatch.setenv("GQT_AUTO_IMPORT", "1")
    root = tmp_path / "proj"
    root.mkdir()
    _write_min_project(root, require_gut_addon_src(),
                       {"test_ok.gd": GREEN_GD, "test_broken.gd": BROKEN_GD})
    forms = [
        ("--jobs", "1"),
        ("--jobs", "4"),
        ("--jobs", "1", "--tests",
         "res://tests/unit/test_ok.gd,res://tests/unit/test_broken.gd"),
    ]
    readings = []
    for form in forms:
        rc, out = _run_gut_real(root, godot_bin, *form, "--timeout", "120")
        readings.append((form, rc, out))
        godot_diags, texts = _godot_diag_texts(out)
        assert godot_diags, form
        assert "Parse Error" in texts, form
        assert "res://tests/unit/test_broken.gd" in texts, form
        assert not any("res://tests/unit/test_broken.gd" in s.get(
            "executed_scripts") or [] for s in out["summary"]["shards"]), form
    ok_rc = {(rc, out["ok"]) for _, rc, out in readings}
    totals = {json.dumps(out["summary"]["totals"], sort_keys=True)
              for _, _, out in readings}
    assert ok_rc == {(0, True)}, readings
    assert len(totals) == 1, [t for t in totals]


@pytest.mark.real_godot
def test_gut_run_only_bad_scripts_fail_close_real_godot(
        tmp_path, monkeypatch):
    """§SPEC-003(a) 真机：只有坏脚本的选面——冷通道单片（`--jobs 1`）与
    常驻形态（显式两个坏脚本 `--jobs 1`）都是 not_run、ok=false、退出码 1、
    failures 逐片带 no_tests_ran（R-3 自洽），坏脚本被点名。"""
    from tests.support.real_godot import (require_gut_addon_src,
                                          require_real_godot)

    godot_bin = require_real_godot()
    monkeypatch.setenv("GQT_AUTO_IMPORT", "1")
    root = tmp_path / "proj"
    root.mkdir()
    _write_min_project(root, require_gut_addon_src(), {
        "test_bad1.gd": BROKEN_GD,
        "test_bad2.gd": BROKEN_GD.replace("test_broken(", "test_bad2("),
    })
    forms = [
        ("--jobs", "1"),
        ("--jobs", "1", "--tests",
         "res://tests/unit/test_bad1.gd,res://tests/unit/test_bad2.gd"),
    ]
    for form in forms:
        rc, out = _run_gut_real(root, godot_bin, *form, "--timeout", "120")
        assert rc == 1 and out["ok"] is False, (form, out)
        statuses = {s["status"] for s in out["summary"]["shards"]}
        assert statuses == {"not_run"}, (form, statuses)
        assert any(f.get("reason") == "no_tests_ran"
                   for f in out["failures"]), (form, out["failures"])
        _godot_diags, texts = _godot_diag_texts(out)
        assert "Parse Error" in texts, form


@pytest.mark.real_godot
def test_gut_run_wrapper_script_dropped_not_timeout_real_godot(
        tmp_path, monkeypatch):
    """§SPEC-003(a) 真机：`load()` 非 null 但 `can_instantiate()==false` 的
    包装脚本（extends 目标缺失）同样被剔除；该片不是 timeout，绿测片照常
    passed，ok=true。"""
    from tests.support.real_godot import (require_gut_addon_src,
                                          require_real_godot)

    godot_bin = require_real_godot()
    monkeypatch.setenv("GQT_AUTO_IMPORT", "1")
    _fix_abundant_snapshot(monkeypatch)
    root = tmp_path / "proj"
    root.mkdir()
    _write_min_project(root, require_gut_addon_src(),
                       {"test_ok.gd": GREEN_GD, "test_wrapper.gd": WRAPPER_GD})
    rc, out = _run_gut_real(root, godot_bin, "--jobs", "4",
                            "--timeout", "120")
    assert rc == 0 and out["ok"] is True, out
    wrapper_shard = next(
        s for s in out["summary"]["shards"]
        if "res://tests/unit/test_wrapper.gd" in s["scripts"])
    assert wrapper_shard["scripts_dropped"] == [
        "res://tests/unit/test_wrapper.gd"]
    assert wrapper_shard["status"] != "timeout"
