"""SEE-1665 §SPEC-008 hardener：存活变异点的判别力钉（纯新增文件）。

本文件由硬化轮（Harti）新增，零既有测试文件改动、零产品代码 diff。
每个用例对应一个第一轮存活的注入点，按「当前行为」钉死判别力：
- compile_write 探测/快照/回滚走廊的具名错误文本与零残留语义；
- 默认 clean 的计划分类（caller 目录不入 remove、cleanup 失败具名归档、
  manifest 归属标识的类型收窄）与 clean=False 的零触碰语义；
- 启动清扫的「存活外来 pid 不动」（并发互不误删）与 run_mutate 入口的
  清扫调用；mutate batch env_extra 显式投喂最后合并；
- 残留扫描的目录候选展开、根相对披露形态、恢复计数如实披露；
- 恢复走廊四处入口（measure / diagnose 腿 2 / 两条增量腿）各自调用点
  在场：守卫先于备份落盘、先于 _rerun_one / GUT 执行；
- 测试自包含：现场构造，零 Godot，零执行顺序依赖。
"""


from __future__ import annotations

import hashlib
import json
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.unit.gherkin_fixtures import FEATURE, SECOND_FEATURE, make_addon_project

from godot_qa_toolkit.gherkin.compile import compile_feature
from godot_qa_toolkit.gutexec.engine import _sweep_pid_tagged_dirs
from godot_qa_toolkit.gherkin import mutate_runner
from godot_qa_toolkit.measurement import increment_runner, orchestrator
from godot_qa_toolkit.measurement.backup import (
    MeasurementError,
    _backup_base,
    _recover_stale_backups,
    detect_probe_residue,
    require_clean_stage_face,
    require_no_probe_residue,
)

RESIDUE_MARK = "__qa_cov_probe_"


# ---------- 自包含小工具 ----------

def _compile(project: Path, stem: str, *, clean=True, clean_report=None):
    src = project / "addons" / "gqt_gherkin" / "features" / f"{stem}.feature"
    return compile_feature(src, project, write=True, clean=clean,
                           clean_report=clean_report)


def _sha_tree(project: Path) -> dict[str, str]:
    base = project / "gherkin"
    out: dict[str, str] = {}
    if not base.exists():
        return out
    for p in sorted(base.rglob("*")):
        if p.is_file():
            out[str(p.relative_to(project))] = hashlib.sha256(
                p.read_bytes()).hexdigest()
    return out


def _base_for(root: Path) -> Path:
    return _backup_base(root)


def _dead_pid() -> int:
    proc = subprocess.Popen(["true"])
    pid = proc.pid
    proc.wait()
    return pid


def _write_probed(root: Path, rel: str, orig: str) -> Path:
    f = root / rel
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(orig + f"\n\tif {RESIDUE_MARK}0():\n\t\tpass\n",
                 encoding="utf-8")
    return f


def _write_backup_record(root: Path, files: dict, created: list) -> Path:
    base = _base_for(root)
    base.mkdir(parents=True, mode=0o700, exist_ok=True)
    rec_dir = base / "33d1a9d0-0000-4000-8000-00000000ea05"
    rec_dir.mkdir()
    record = {
        "run_uuid": "33d1a9d0-0000-4000-8000-00000000ea05",
        "project_root": str(root.resolve()),
        "files": files,
        "created": created,
    }
    (rec_dir / "started.json").write_text(
        json.dumps(record, ensure_ascii=False), encoding="utf-8")
    return rec_dir


# ---------- compile_write：探测 / 快照 / 回滚走廊 ----------

def test_unwritable_dir_named_as_cannot_write_before_artifacts(tmp_path):
    """CW01 钉：不可写目录在触碰任何既有产物**之前**暴露，且具名错误以
    「cannot write compile output」开头并点名该目录——写失败阶段的后置
    报错（compile write failed）不满足探测走廊语义。"""
    project = make_addon_project(tmp_path)
    suite, error = _compile(project, "demo")
    assert error is None
    before = _sha_tree(project)
    gen_dir = project / "gherkin" / "generated"
    gen_dir.chmod(0o555)
    try:
        suite2, error2 = _compile(project, "demo")
    finally:
        gen_dir.chmod(0o755)
    assert suite2 is None
    reason = str(error2["reason"])
    assert reason.startswith("cannot write compile output"), reason
    assert "gherkin/generated" in reason
    assert _sha_tree(project) == before


def test_unreadable_previous_product_refuses_non_atomic_overwrite(tmp_path):
    """CW05 钉：既有产物不可读（被目录占位）→ 具名拒绝非原子覆写
    （refusing to overwrite non-atomically），占位目录原样保留。"""
    project = make_addon_project(tmp_path)
    suite, error = _compile(project, "demo")
    assert error is None
    ir_path = project / "gherkin" / "ir" / "demo.json"
    ir_path.unlink()
    ir_path.mkdir()
    suite2, error2 = _compile(project, "demo")
    assert suite2 is None
    reason = str(error2["reason"])
    assert "refusing to overwrite non-atomically" in reason, reason
    assert ir_path.is_dir()


def test_midway_write_failure_restores_changed_first_product(tmp_path,
                                                             monkeypatch):
    """CW09 钉：中途写失败必须按快照回滚——编译间内容**已变化**的第一
    件产物被失败轮改写后，回滚必须逐字节恢复到失败前状态。"""
    project = make_addon_project(tmp_path)
    suite, error = _compile(project, "demo")
    assert error is None
    ir_path = project / "gherkin" / "ir" / "demo.json"
    ir_path.write_text('{"tampered": true}\n', encoding="utf-8")
    before = _sha_tree(project)

    real_replace = os.replace
    calls = {"n": 0}

    def flaky_replace(src, dst):
        calls["n"] += 1
        if calls["n"] == 2:
            raise OSError(28, "No space left on device")
        return real_replace(src, dst)

    monkeypatch.setattr(
        "godot_qa_toolkit.gherkin.compile_write.os.replace", flaky_replace)
    suite2, error2 = _compile(project, "demo")
    assert suite2 is None
    assert "write failed" in str(error2["reason"])
    assert _sha_tree(project) == before  # ir 保持 tampered 内容（回滚生效）


def test_midway_failure_on_fresh_tree_leaves_no_created_product(tmp_path,
                                                                monkeypatch):
    """CW06 钉：全新树上中途写失败，本次**新建**的产物也必须被回滚删除
    ——零半成品残留。"""
    project = make_addon_project(tmp_path)
    real_replace = os.replace
    calls = {"n": 0}

    def flaky_replace(src, dst):
        calls["n"] += 1
        if calls["n"] == 2:  # 首件产物已成功落盘（本次新建）后才失败
            raise OSError(28, "No space left on device")
        return real_replace(src, dst)

    monkeypatch.setattr(
        "godot_qa_toolkit.gherkin.compile_write.os.replace", flaky_replace)
    suite, error = _compile(project, "demo")
    assert suite is None
    assert isinstance(error, dict) and error.get("reason")
    assert not (project / "gherkin" / "ir" / "demo.json").exists()
    leftovers = [str(p) for p in project.rglob("*gqt-tmp-*")]
    assert leftovers == [], leftovers


# ---------- 默认 clean 的计划分类与 clean=False ----------

def test_manifest_lookalike_with_non_string_ir_hash_is_kept(tmp_path):
    """CP04 钉：manifest 归属标识要求 ir_hash 为**字符串**——bindings 为
    dict 但 ir_hash 非字符串的调用方 JSON 不算工具产物，保留并具名归档。"""
    project = make_addon_project(tmp_path)
    suite, error = _compile(project, "demo")
    assert error is None
    lookalike = project / "gherkin" / "generated" / "caller-man.json"
    lookalike.write_text('{"bindings": {}, "ir_hash": 123}\n',
                         encoding="utf-8")
    report: dict = {}
    suite2, error2 = _compile(project, "demo", clean_report=report)
    assert error2 is None
    assert lookalike.is_file()
    assert any("caller-man.json" in p
               for p in report["kept_unowned"])
    assert not any("caller-man.json" in p for p in report["removed"])


def test_caller_dir_never_enters_remove_plan(tmp_path):
    """CP06 钉：generated 下的调用方目录（非自有套件）只能进 kept_unowned
    ——不进 remove 计划，披露为干净的根相对路径，不带 cleanup failed 标注。"""
    project = make_addon_project(tmp_path)
    suite, error = _compile(project, "demo")
    assert error is None
    caller = project / "gherkin" / "generated" / "caller-suite"
    caller.mkdir()
    notes = caller / "notes.txt"
    notes.write_text("caller data\n", encoding="utf-8")
    report: dict = {}
    suite2, error2 = _compile(project, "demo", clean_report=report)
    assert error2 is None
    assert notes.is_file() and caller.is_dir()
    joined_kept = "\n".join(report["kept_unowned"])
    assert "caller-suite" in joined_kept
    assert "cleanup failed" not in joined_kept
    assert not any("caller-suite" in p for p in report["removed"])


def test_cleanup_failure_is_disclosed_not_silently_dropped(tmp_path):
    """CP09 钉（§SPEC-031/D-011 改钉）：真孤儿（源 .feature 已删）的计划内
    产物删除失败 → 保留该文件并在 kept_unowned 具名归档（含 cleanup failed
    标注），不得静默吞掉。"""
    project = make_addon_project(tmp_path, features={
        "demo": FEATURE, "second": SECOND_FEATURE})
    for stem in ("demo", "second"):
        s, e = _compile(project, stem)
        assert e is None
    # 删除 second 的源 .feature → second 三件产物成真孤儿，进入清理计划
    (project / "addons" / "gqt_gherkin" / "features"
     / "second.feature").unlink()
    real_unlink = Path.unlink

    def selective_unlink(self, *a, **k):
        if self.name == "second.json" and "ir" in self.parts:
            raise PermissionError(1, "pin: unlink refused")
        return real_unlink(self, *a, **k)

    import pathlib

    import pytest as _pytest

    _mp = _pytest.MonkeyPatch()
    _mp.setattr(pathlib.Path, "unlink", selective_unlink)
    try:
        report: dict = {}
        suite, error = _compile(project, "demo", clean_report=report)
        assert error is None
    finally:
        _mp.undo()
    ir_second = project / "gherkin" / "ir" / "second.json"
    assert ir_second.is_file()
    assert any("gherkin/ir/second.json (cleanup failed:" in p
               for p in report["kept_unowned"]), report["kept_unowned"]


def test_clean_false_keeps_stale_products_and_report_untouched(tmp_path):
    """CP12/CP13 钉：clean=False 不制定清理计划——旧 key 产物零触碰，
    clean_report 保持空；缺 None 守卫的执行半程直接崩（TypeError）。"""
    project = make_addon_project(tmp_path, features={
        "demo": FEATURE, "second": SECOND_FEATURE})
    for stem in ("demo", "second"):
        s, e = _compile(project, stem)
        assert e is None
    report: dict = {}
    suite, error = _compile(project, "demo", clean=False, clean_report=report)
    assert error is None and suite is not None
    assert (project / "gherkin" / "ir" / "second.json").is_file()
    assert (project / "gherkin" / "generated" / "test_second.gd").is_file()
    assert (project / "gherkin" / "generated" /
            "second.manifest.json").is_file()
    assert report == {"removed": [], "kept_unowned": [],
                      "kept_owned_suites": []}


# ---------- 启动清扫：并发互不误删 / run_mutate 入口 ----------

def test_sweep_keeps_live_foreign_pid_entries(tmp_path):
    """ISO01 钉：`<prefix>-<pid>-<token>` 且 pid **存活的外来进程**条目
    一律不动（并发进程互不误删）——同批死 pid 条目被回收作对照，证明
    清扫确已执行。"""
    child = subprocess.Popen(["sleep", "30"])
    try:
        base = tmp_path / "sweepbase"
        base.mkdir()
        dead_dir = base / f"sweep-pin-{_dead_pid()}-deadbeef"
        dead_dir.mkdir()
        live_dir = base / f"sweep-pin-{child.pid}-livetok"
        live_dir.mkdir()
        own_dir = base / f"sweep-pin-{os.getpid()}-owntok"
        own_dir.mkdir()
        _sweep_pid_tagged_dirs(base, "sweep-pin")
        assert not dead_dir.exists()  # 对照：死 pid 条目确被回收
        assert live_dir.is_dir()  # 存活外来 pid：并发进程，不动
        assert own_dir.is_dir()  # 本进程条目：不动
    finally:
        child.terminate()
        child.wait()


def test_run_mutate_startup_sweeps_dead_pid_scratch(tmp_path, monkeypatch):
    """MR03 钉：run_mutate 业务面（replay 之前）执行启动清扫——死 pid 的
    mutate scratch 在入口即被回收，而非仅由 _run_batch_channel 间接兜底。"""
    from godot_qa_toolkit.gherkin.run import GherkinRunError

    root = tmp_path / "proj"
    (root / "addons" / "gut").mkdir(parents=True)
    (root / "addons" / "gut" / "gut_cmdln.gd").write_text("# gut\n",
                                                         encoding="utf-8")
    ir_dir = root / "gherkin" / "ir"
    ir_dir.mkdir(parents=True)
    (ir_dir / "demo.json").write_text('{"ops_version": "gherkin-ir/4"}',
                                      encoding="utf-8")
    cache = root / ".qa-cache"
    cache.mkdir()
    stale = cache / f"gqt-gherkin-mutate-{_dead_pid()}-deadbeef"
    stale.mkdir()
    (stale / "mutant_0000.json").write_text("{}", encoding="utf-8")

    monkeypatch.setattr(mutate_runner, "replay_check",
                        lambda project_root, feature_key:
                        {"ir_path": "res://gherkin/ir/demo.json"})
    monkeypatch.setattr(mutate_runner, "run_validator_preflight",
                        lambda root: None)
    monkeypatch.setattr(mutate_runner, "mutate_ir", lambda ir: [])
    with pytest.raises(GherkinRunError):
        mutate_runner.run_mutate(root, "demo", timeout_s=60)
    assert not stale.exists()


def test_run_gut_env_extra_wins_over_isolated_env(tmp_path, monkeypatch):
    """MR01 钉：`env_extra` 显式投喂在隔离环境**之后**合并——与原生键
    冲突时以显式投喂为准（先剥离 → 后合并的契约顺序）。"""
    import contextlib

    root = tmp_path / "proj"
    root.mkdir()
    captured: "list[dict]" = []

    def fake_spawn(argv, capture_output=True, text=True, timeout=None,
                   cwd=None, env=None):
        captured.append({"argv": list(argv), "env": dict(env or {})})

        class R:
            returncode = 0
            stdout = ""
            stderr = ""

        return R()

    monkeypatch.setattr(mutate_runner, "spawn_godot", fake_spawn)
    monkeypatch.setattr(mutate_runner, "godot_command",
                        lambda: "/fake/godot")
    monkeypatch.setattr(mutate_runner, "GlobalGodotGate",
                        lambda root, **kwargs: contextlib.nullcontext())
    rc, _out = mutate_runner._run_gut(
        root, 60, "demo",
        env_extra={"HOME": "/explicit/home",
                   "GQT_PIN_EXTRA": "x"})
    assert rc == 0
    assert captured[0]["env"]["HOME"] == "/explicit/home"
    assert captured[0]["env"]["GQT_PIN_EXTRA"] == "x"


# ---------- 残留扫描：目录候选 / 披露形态 / 恢复计数 ----------

def test_dir_candidate_residue_outside_production_universe_found(tmp_path):
    """BK10 钉：目录候选按 `*.gd` 递归展开——残留只在候选目录内部（且该
    目录不属于生产面，如隐藏目录）时仍被检出并具名拒绝。"""
    from godot_qa_toolkit.measurement.classify import gd_universe

    root = tmp_path / "proj"
    root.mkdir()
    target = _write_probed(root, ".dev/tool.gd", "extends Node\n")
    assert "res://.dev/tool.gd" not in gd_universe(root)  # 确在生产面之外
    with pytest.raises(MeasurementError) as ei:
        require_no_probe_residue(root, [str(root / ".dev")], recovered=0)
    assert ".dev/tool.gd" in str(ei.value)


def test_residue_findings_are_root_relative_posix(tmp_path):
    """BK11 钉：探针命中清单是项目根相对 posix 路径形态（非绝对路径）。"""
    root = tmp_path / "proj"
    root.mkdir()
    _write_probed(root, "autoload/a.gd", "extends Node\n")
    findings = detect_probe_residue(root, [str(root / "autoload" / "a.gd")])
    assert findings == ["autoload/a.gd"], findings


def test_guard_error_discloses_recovery_count_verbatim(tmp_path):
    """BK16 钉：残留守卫错误如实披露启动恢复计数（恢复几份写几份；
    未执行恢复时写 unknown）。"""
    root = tmp_path / "proj"
    root.mkdir()
    probed = _write_probed(root, "autoload/a.gd", "extends Node\n")
    with pytest.raises(MeasurementError) as ei:
        require_no_probe_residue(root, [probed], recovered=2)
    assert ("startup recovery restored 2 stale backup record(s)"
            in str(ei.value))
    with pytest.raises(MeasurementError) as ei0:
        require_no_probe_residue(root, [probed], recovered=0)
    assert ("startup recovery restored 0 stale backup record(s)"
            in str(ei0.value))
    with pytest.raises(MeasurementError) as ein:
        require_no_probe_residue(root, [probed])
    assert "startup recovery state unknown" in str(ein.value)


def test_corridor_evaluates_pg_text_fn_and_names_flusher_autoload(tmp_path):
    """BK19 钉：走廊入口求值 `pg_text_fn`（延迟读取的 project.godot）——
    flusher autoload 残留经走廊具名拒绝，候选面为空也不放行。"""
    root = tmp_path / "proj"
    root.mkdir()
    pg = root / "project.godot"
    pg.write_text("[autoload]\nGqtCovFlusher="
                  "\"*res://addons/gqt_cov_flusher.gd\"\n",
                  encoding="utf-8")
    with pytest.raises(MeasurementError) as ei:
        require_clean_stage_face(
            root, recovered=0, rewrite_face=[], hook_relpaths=(),
            pg_text_fn=lambda: pg.read_text(encoding="utf-8"))
    assert "project.godot" in str(ei.value)


# ---------- 恢复走廊入口：diagnose 腿 2 ----------

def test_diagnose_stage_flags_refuses_production_face_residue(tmp_path):
    """DG01 钉：diagnose 腿 2 的守卫在场——生产面探针残留具名拒绝，
    备份记录目录零落盘（守卫先于备份 mkdir）。"""
    root = tmp_path / "proj"
    root.mkdir()
    probed = _write_probed(root, "autoload/a.gd", "extends Node\n")
    (root / "project.godot").write_text("[application]\n",
                                        encoding="utf-8")
    with pytest.raises(MeasurementError) as ei:
        from godot_qa_toolkit.measurement.diagnose import \
            _diagnose_stage_flags

        _diagnose_stage_flags(root, {}, "dg-pin-0001")
    assert "autoload/a.gd" in str(ei.value)
    base = _base_for(root)
    assert not base.exists() or list(base.iterdir()) == []


def test_diagnose_stage_flags_refuses_residue_in_sources_only(tmp_path):
    """DG02 钉：残留只在本次改写面（sources，不在生产面）时，diagnose
    腿 2 仍具名拒绝——rewrite_face 不可缺位。"""
    from godot_qa_toolkit.measurement.classify import gd_universe
    from godot_qa_toolkit.measurement.diagnose import _diagnose_stage_flags

    root = tmp_path / "proj"
    (root / ".dev").mkdir(parents=True)
    target = _write_probed(root, ".dev/src.gd", "extends Node\n")
    assert "res://.dev/src.gd" not in gd_universe(root)
    (root / "project.godot").write_text("[application]\n",
                                        encoding="utf-8")
    with pytest.raises(MeasurementError) as ei:
        _diagnose_stage_flags(
            root, {str(target): "extends Node\n"}, "dg-pin-0002")
    assert ".dev/src.gd" in str(ei.value)


# ---------- 恢复走廊入口：增量腿 ----------

def test_execute_rerun_scripts_refuses_residue_before_record(tmp_path,
                                                             monkeypatch):
    """IN04 钉：gut 增量腿写入前「恢复 → 残留守卫」在场——改写面残留
    具名拒绝，备份记录零落盘，_rerun_one 零执行。"""
    from godot_qa_toolkit.measurement.classify import gd_universe

    root = tmp_path / "proj"
    (root / ".dev").mkdir(parents=True)
    target = _write_probed(root, ".dev/tool.gd", "extends Node\n")
    assert "res://.dev/tool.gd" not in gd_universe(root)

    def _fail_rerun_one(*a, **k):
        raise AssertionError("_rerun_one must not run on residue")

    monkeypatch.setattr(increment_runner, "_rerun_stage",
                        lambda root, templates, hook_files, run_uuid:
                        ({str(target): "extends Node\n"}, {}))
    monkeypatch.setattr(increment_runner, "_rerun_one", _fail_rerun_one)
    with pytest.raises(MeasurementError) as ei:
        increment_runner.execute_rerun_scripts(
            root, [], [], 30, {}, False, "incr-pin-0001")
    assert ".dev/tool.gd" in str(ei.value)
    base = _base_for(root)
    assert not base.exists() or list(base.iterdir()) == []


def test_gherkin_leg_refuses_residue_before_record(tmp_path, monkeypatch):
    """IN07 钉：gherkin 增量腿写入前守卫在场——改写面残留具名拒绝，
    GUT 执行零发生。"""
    from godot_qa_toolkit.measurement.classify import gd_universe

    root = tmp_path / "proj"
    (root / ".dev").mkdir(parents=True)
    target = _write_probed(root, ".dev/tool.gd", "extends Node\n")
    assert "res://.dev/tool.gd" not in gd_universe(root)

    def _fail_run_one_gut(*a, **k):
        raise AssertionError("GUT must not run on residue")

    monkeypatch.setattr(increment_runner, "_run_one_gut", _fail_run_one_gut)
    with pytest.raises(MeasurementError) as ei:
        increment_runner._gherkin_leg_execute(
            root, "res://gherkin/generated/x",
            {str(target): "extends Node\n"}, {},
            [("addons/gqt_cov_flusher.gd", "# f\n")],
            "incr-pin-0002", 30, [])
    assert ".dev/tool.gd" in str(ei.value)


def test_gherkin_leg_success_restores_files_and_clears_hooks(tmp_path,
                                                             monkeypatch):
    """IN08 钉：gherkin 增量腿成功路径 finally 清钩子——插桩原文还原且
    flusher / pre_hook 零残留。"""
    root = tmp_path / "proj"
    root.mkdir()
    target = root / "autoload" / "a.gd"
    target.parent.mkdir(parents=True)
    original = "extends Node\nfunc fire() -> void:\n\tpass\n"
    target.write_text(original, encoding="utf-8")

    def fake_run_one_gut(r, argv, timeout_s, env=None, gate_root=None):
        out = "-gdir=res://gherkin/generated/x\nRun Summary\n"
        return (SimpleNamespace(returncode=0, stdout=out, stderr=""), 0.1)

    monkeypatch.setattr(increment_runner, "_run_one_gut", fake_run_one_gut)
    executions = increment_runner._gherkin_leg_execute(
        root, "res://gherkin/generated/x",
        {str(target): original},
        {str(target): original + "\n\t# instrumented\n"},
        [("addons/gqt_cov_flusher.gd", "# f\n"),
         ("addons/gqt_cov_pre_hook.gd", "# p\n")],
        "incr-pin-0003", 30, [])
    assert executions and executions[0]["rc"] == 0
    assert target.read_text(encoding="utf-8") == original
    assert not (root / "addons" / "gqt_cov_flusher.gd").exists()
    assert not (root / "addons" / "gqt_cov_pre_hook.gd").exists()


# ---------- 恢复走廊入口：measure ----------

def test_measure_stage_recovers_stale_backup_before_prepare(
        tmp_path, monkeypatch):
    """OR01/OR04 钉：`_measure_stage` 在目标准备**之前**执行启动恢复
    （被杀现场经可信备份还原后放行，prepare 真实到达）；summary 的
    recovered 是恢复阶段的那一次计数（如实，1），不是事后再跑一次的 0。"""
    root = tmp_path / "proj"
    root.mkdir()
    orig = "extends Node\nfunc fire() -> void:\n\tpass\n"
    probed = _write_probed(root, "autoload/a.gd", orig)
    flusher = root / "addons" / "gqt_cov_flusher.gd"
    flusher.parent.mkdir(parents=True, exist_ok=True)
    flusher.write_text("# leftover flusher\n", encoding="utf-8")
    rec_dir = _write_backup_record(root, {str(probed): orig},
                                   [str(flusher)])

    seen = {"prepare": 0}

    def fake_prepare(*a, **k):
        seen["prepare"] += 1
        return {"prepared": [], "unmeasured": [], "causal_sites": []}

    monkeypatch.setattr(orchestrator, "_prepare_targets", fake_prepare)
    summary = orchestrator._measure_stage(
        root, ["autoload"], "rh", True, False, False, None, None)
    assert seen["prepare"] == 1  # 恢复后才到达目标准备
    assert summary["recovered"] == 1  # 如实计数（非事后再跑一次的 0）
    assert probed.read_text(encoding="utf-8") == orig
    assert RESIDUE_MARK not in probed.read_text(encoding="utf-8")
    assert not flusher.exists()
    assert not rec_dir.exists()


def test_measure_stage_refuses_pre_hook_residue(tmp_path, monkeypatch):
    """OR03 钉：守卫钩子清单覆盖 flusher / pre_hook / attr_ctx 三处
    ——只剩 pre_hook 残留时同样具名拒绝。"""

    def _fail_prepare(*a, **k):
        raise AssertionError("_prepare_targets must not run on residue")

    monkeypatch.setattr(orchestrator, "_prepare_targets", _fail_prepare)
    monkeypatch.setattr(orchestrator, "_recover_stale_backups",
                        lambda _root: 0)
    root = tmp_path / "proj"
    root.mkdir()
    pre_hook = root / "addons" / "gqt_cov_pre_hook.gd"
    pre_hook.parent.mkdir(parents=True)
    pre_hook.write_text("# leftover pre hook\n", encoding="utf-8")
    with pytest.raises(MeasurementError) as ei:
        orchestrator._measure_stage(
            root, ["autoload"], "rh", True, False, False, None, None)
    assert "gqt_cov_pre_hook.gd" in str(ei.value)
