"""SEE-1726 §SPEC-004/005 — 真机多位点 `--lines` 卡尺并行等价对拍。

真实 Godot + GUT：jobs=1 与 jobs=4 的逐 stable-id verdict / 差分复用 /
条目落盘一致；并行只发生在新鲜 map 之后且测试面（selection dir）逐字
同构（未扩大）；单点 `--mutation` 恒单任务。
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SRC = REPO / "src"

TARGET_SRC = """extends RefCounted

func fa(a: int, b: int) -> int:
\treturn a + b

func fb(a: int, b: int) -> int:
\treturn a - b

func fc(a: int, b: int) -> int:
\treturn a * b
"""


def _test_src(name: str, body: str) -> str:
    return ('extends GutTest\n\nconst C = preload("res://calc.gd")\n\n'
            + body + "\n")


TEST_A = _test_src("t_a", """func test_fa() -> void:
\tassert_eq(C.new().fa(6, 2), 8)
func test_fb() -> void:
\tassert_eq(C.new().fb(6, 2), 4)
""")
TEST_B = _test_src("t_b", """func test_fc() -> void:
\tassert_eq(C.new().fc(6, 2), 12)
""")
# 诱饵测试：不覆盖被选行 → 不得进入卡尺面（证明未扩大测试面）
TEST_C = _test_src("t_c", """func test_zzz() -> void:
\tpass
""")


def _build_project(root: Path, gut_src: Path) -> Path:
    (root / "tests" / "unit").mkdir(parents=True)
    (root / "addons").mkdir(parents=True)
    shutil.copytree(gut_src, root / "addons" / "gut")
    (root / "project.godot").write_text(
        'config_version=5\n\n[application]\nconfig/name="see1726"\n',
        encoding="utf-8")
    (root / ".gutconfig.json").write_text(
        json.dumps({"dirs": ["res://tests/unit"]}), encoding="utf-8")
    (root / "calc.gd").write_text(TARGET_SRC, encoding="utf-8")
    (root / "tests" / "unit" / "test_a.gd").write_text(TEST_A, encoding="utf-8")
    (root / "tests" / "unit" / "test_b.gd").write_text(TEST_B, encoding="utf-8")
    (root / "tests" / "unit" / "test_c.gd").write_text(TEST_C, encoding="utf-8")
    (root / "addons" / "gqt_gherkin" / "features").mkdir(parents=True)
    (root / "addons" / "gqt_gherkin" / "features" / "see1726.feature").write_text(
        "Feature: smoke\n\n  Scenario: smoke\n    Given a project\n",
        encoding="utf-8")
    from gherkin_fixtures import ensure_addon_metadata
    ensure_addon_metadata(root)
    (root / ".gqt-scope.json").write_text(json.dumps({
        "production": {"include": [{"kind": "file", "value": "calc.gd"}]}}),
        encoding="utf-8")
    return root / "calc.gd"


@pytest.fixture(scope="module")
def see1726_template(tmp_path_factory, request):
    from tests.support.real_godot import (
        build_real_project_template, engine_subprocess_env,
        require_gut_addon_src, require_real_godot)

    godot = require_real_godot()
    root = tmp_path_factory.mktemp("see1726-cal") / "proj"
    root.mkdir(parents=True)
    _build_project(root, require_gut_addon_src())
    # 行事实图（与盘面绑定：report/pristine 哈希、tests_face、feature 指纹）
    from godot_qa_toolkit.mutation.ops import _collect_mutations
    from attribution_fixtures import line_facts_map
    sites = _collect_mutations(TARGET_SRC, "calc.gd")
    lines_a = sorted({m.line for m in sites
                      if m.line in (4,)})
    lines_b = sorted({m.line for m in sites if m.line in (7, 10)})
    facts = {
        "test_a.gd::test_fa": {"calc.gd": sorted({m.line for m in sites})},
        "test_b.gd::test_fc": {"calc.gd": sorted({m.line for m in sites})},
    }
    line_facts_map(root, facts, instrumentable={"calc.gd": list(range(1, 30))})
    tpl = build_real_project_template(
        root, godot_bin=godot,
        env=engine_subprocess_env(godot_bin=godot, home_root=root))
    request.addfinalizer(tpl.release)
    return {"tpl": tpl, "godot": godot, "lines": (lines_a, lines_b)}


@pytest.fixture()
def proj(see1726_template, tmp_path):
    clone = see1726_template["tpl"].clone(tmp_path / "proj")
    return {"root": clone, "target": clone / "calc.gd",
            "godot": see1726_template["godot"], "lines": see1726_template["lines"]}


def _cli_env(proj) -> dict:
    from tests.support.real_godot import engine_subprocess_env
    extra = {
        "PYTHONPATH": str(SRC),
        "GQT_MUTATION_WORKER": "0",  # 冷直驱通道（确定性面）
        "GQT_ATTRIBUTION_MAP_MODE": "auto",
        "GQT_MUTATION_BASELINE_SOURCE": "map",
    }
    # 隔离 HOME/TMPDIR 必须落在项目根之外（影子槽复制项目树，
    # 根内 tmp 会被递归复制导致 cp 失败）
    return engine_subprocess_env(
        extra=extra, home_root=proj["root"].parent / "iso",
        godot_bin=proj["godot"])


def _run_cli(proj, *args, timeout=600):
    p = subprocess.run(
        [sys.executable, "-m", "godot_qa_toolkit.cli", "mutation",
         "calc.gd", "--project-root", ".", *args],
        cwd=str(proj["root"]), env=_cli_env(proj),
        capture_output=True, text=True, timeout=timeout)
    assert "Traceback" not in p.stderr, p.stderr[-2000:]
    out = json.loads(p.stdout)
    return p, out


def _verdict_map(root: Path) -> dict:
    from godot_qa_toolkit.mutation.resume2 import RESUME_V2_DIRNAME
    out = {}
    for manifest in (root / ".qa-cache" / RESUME_V2_DIRNAME).glob(
            "*/manifest.json"):
        doc = json.loads(manifest.read_text(encoding="utf-8"))
        if doc.get("rel") != "calc.gd":
            continue
        for entry in manifest.parent.glob("*.json"):
            if entry.name == "manifest.json":
                continue
            rec = json.loads(entry.read_text(encoding="utf-8"))
            if isinstance(rec, dict) and rec.get("id"):
                out[str(rec["id"])] = str(rec.get("verdict") or "")
    return out


def _selected_lines(proj) -> str:
    lines_a, lines_b = proj["lines"]
    all_lines = sorted(lines_a + lines_b)
    assert all_lines, "fixture must yield caliper lines"
    return ",".join(map(str, all_lines))


CAL_LINES = ""


@pytest.mark.real_godot
def test_jobs1_vs_jobs4_identical(proj):
    sel = _selected_lines(proj)
    p1, r1 = _run_cli(proj, "--lines", sel, "--mutate-all", "--auto-prepare")
    m1 = _verdict_map(proj["root"])
    assert m1, "store must record executed sites"

    p4, r4 = _run_cli(proj, "--lines", sel, "--mutate-all",
                      "--auto-prepare", "--jobs", "4")
    m4 = _verdict_map(proj["root"])
    s1, s4 = r1["summary"], r4["summary"]
    assert p1.returncode in (0, 1) and p4.returncode in (0, 1)
    # 逐 stable-id verdict 等价（jobs1 vs jobs4，同起点 clone 的同一目录）
    assert m4 == m1, f"verdict mismatch: {sorted(set(m1) ^ set(m4))[:5]}"
    assert len(m4) == s4["mutants"], \
        f"each retry site exactly once: entries={len(m4)} mutants={s4['mutants']}"
    # killed 证书有效（每条 killed 带 killer-cert/5 证书——SEE-1756 契约 8
    # CERT_SCHEMA 升版 /4→/5，钉随版走）
    from godot_qa_toolkit.mutation.resume2 import RESUME_V2_DIRNAME
    for pth in (proj["root"] / ".qa-cache" / RESUME_V2_DIRNAME).glob(
            "*/[!m]*.json"):
        rec = json.loads(pth.read_text(encoding="utf-8"))
        if rec.get("verdict") == "killed":
            certs = rec.get("killed_by") or []
            assert certs and all(c.get("schema") == "killer-cert/5"
                                 for c in certs), rec.get("id")
    assert s1["selection_mode"] == s4["selection_mode"] == "lines"
    # SEE-1809 R5（动态上限契约，按披露的计划授予值分支——分支变量来自
    # summary.perf 而非输出形态，两个方向都保持判别力）：
    # - 授予 ≥2 必须并行：原并行断言全保留，加钉 jobs ≤ 授予值；
    # - 授予 ==1 必须钳串行：jobs==1、chunk_slices ≤1、caliper_serial
    #   具名、预算原因在 summary.perf 具名（memory_budget/load_budget）。
    # 确定性并行钉在 unit 面（替身池+固定快照）与 perf 探针。
    perf_block = s4.get("perf")
    assert isinstance(perf_block, dict) and perf_block.get("plan"), \
        f"summary.perf 计划披露必须在场: {s4}"
    granted = (perf_block["plan"].get("effective") or {}).get("granted")
    assert granted is not None and granted >= 1, perf_block["plan"]
    assert s4.get("requested_jobs") == 4
    if granted >= 2:
        assert (s4.get("chunk_slices") or 0) > 1, s4
        assert s4["jobs"] == min(4, s4["chunk_slices"]), s4
        assert s4["jobs"] <= granted, s4
    else:
        assert granted == 1, perf_block["plan"]
        assert s4["jobs"] == 1, s4
        assert not (s4.get("chunk_slices") or 0) > 1, s4
        assert s4.get("jobs_limit_reason") == "caliper_serial", s4
        eff = perf_block["plan"].get("effective") or {}
        assert eff.get("clamped") is True, eff
        assert eff.get("reason") in ("memory_budget", "load_budget"), eff
    assert s1["jobs"] == 1
    # 测试面逐字同构（新鲜 map 的并集：test_a + test_b；诱饵 test_c 不进入）
    t1 = sorted((s1.get("test_selection") or {}).get("tests") or [])
    t4 = sorted((s4.get("test_selection") or {}).get("tests") or [])
    assert t1 == t4
    assert {Path(t).name for t in t4} == {"test_a.gd", "test_b.gd"}
    # 条目恰一次：无重复 id，executed 计数与首跑一致（并行不丢不重）
    assert s4["mutants"] == s1["mutants"] > 0
    # 披露同形：lines_selection 契约对象逐字同形、baseline_reused 同值、
    # gut_diagnostics/host_wait 键在场性与串行同面
    assert isinstance(s4.get("lines_selection"), dict), s4.get("lines_selection")
    assert s4["lines_selection"] == s1["lines_selection"]
    assert set(s4["lines_selection"]) == {
        "requested", "requested_count", "hit", "hit_count", "skipped_no_site"}
    assert s4.get("baseline_reused") == s1.get("baseline_reused")
    assert ("gut_diagnostics" in s4) == ("gut_diagnostics" in s1)
    assert ("host_wait" in s4) == ("host_wait" in s1)


@pytest.mark.real_godot
def test_parallel_second_run_diff_reuses(proj):
    sel = _selected_lines(proj)
    p1, r1 = _run_cli(proj, "--lines", sel, "--mutate-all",
                      "--auto-prepare", "--jobs", "4")
    m1 = _verdict_map(proj["root"])
    # 第二次并行：killed 证书复用（diff_skipped 覆盖已杀集合）
    p2, r2 = _run_cli(proj, "--lines", sel, "--auto-prepare", "--jobs", "4")
    s2 = r2["summary"]
    diff = s2.get("diff_skipped") or []
    assert diff, f"second run must reuse diff entries: {s2}"
    m2 = _verdict_map(proj["root"])
    assert set(m2) == set(m1)
    for sid in diff:
        assert m2[sid] == m1[sid]
    # manifest 单一（恰好一份，单写者收尾）
    from godot_qa_toolkit.mutation.resume2 import RESUME_V2_DIRNAME
    mans = list((proj["root"] / ".qa-cache" / RESUME_V2_DIRNAME)
                .glob("*/manifest.json"))
    assert len(mans) == 1
    # run-local 变更事件不得落进 manifest/resume（MEDIUM-1 泄漏守卫）
    for jf in (proj["root"] / ".qa-cache" / RESUME_V2_DIRNAME).rglob("*.json"):
        text = jf.read_text(encoding="utf-8")
        assert "changed_events" not in text and "test_changed" not in text \
            and "test_new" not in text, jf


@pytest.mark.real_godot
def test_mutation_single_site_stays_single_task(proj):
    from godot_qa_toolkit.mutation.ops import _collect_mutations
    sites = _collect_mutations(TARGET_SRC, "calc.gd")
    # 单点 id：用 stable id 计算（与 scopemanifest 同源）
    from godot_qa_toolkit.mutation.scopemanifest import build_manifest
    _, _, mutants, _ = build_manifest(TARGET_SRC, "calc.gd", sites)
    # stable id 含 file 段（CLI 以 "<root>/<目标>" 绝对路径锚定匹配）
    sid_raw = mutants[0].stable_id
    file_seg = sid_raw.split("#", 1)[0]
    sid = str(proj["root"] / file_seg) + sid_raw[len(file_seg):]
    p, r = _run_cli(proj, "--mutation", sid, "--jobs", "4")
    s = r["summary"]
    assert p.returncode in (0, 1)
    assert s.get("jobs", 1) == 1, s
    assert s.get("requested_jobs") == 4
    assert s.get("jobs_limit_reason") == "caliper_serial"
    assert not (s.get("chunk_slices") or 0) > 1


@pytest.mark.real_godot
def test_few_retry_below_jobs_no_crash_units_clamp(proj):
    """少 retry 位点（n_retry=3 < jobs=4）：不崩溃，披露 units 钳制具名。

    QA 复验点名边界：`_inject_selection_block` 在 groups=None 时
    int(groups) 的 TypeError 不得再现（stdout 恒 JSON、manifest 仍单写）。
    """
    p1, r1 = _run_cli(proj, "--lines", "4", "--mutate-all", "--auto-prepare")
    m1 = _verdict_map(proj["root"])
    p4, r4 = _run_cli(proj, "--lines", "4", "--mutate-all",
                      "--auto-prepare", "--jobs", "4")
    s4 = r4["summary"]
    assert p1.returncode in (0, 1) and p4.returncode in (0, 1)
    # SEE-1809 R5（按披露的计划授予值分支）：n_retry=3 < 请求 4——
    # 授予 ≥2 必须并行（真实并发 = 片数 ≤3、片数钳具名 mutation_sites/
    # jobs_cap、jobs ≤ 授予值）；授予 ==1 必须钳串行（jobs==1、
    # chunk_slices ≤1、caliper_serial 具名、预算原因在 summary.perf 具
    # 名）。requested_jobs 恒披露 4。
    perf_block = s4.get("perf")
    assert isinstance(perf_block, dict) and perf_block.get("plan"), \
        f"summary.perf 计划披露必须在场: {s4}"
    granted = (perf_block["plan"].get("effective") or {}).get("granted")
    assert granted is not None and granted >= 1, perf_block["plan"]
    assert s4.get("requested_jobs") == 4
    if granted >= 2:
        assert s4["jobs"] == s4.get("chunk_slices"), s4
        expected_jobs = min(3, s4["jobs"])
        assert expected_jobs == s4["jobs"], s4
        assert s4.get("jobs_limit_reason") in ("mutation_sites", "jobs_cap"), s4
        assert s4["jobs"] <= granted, s4
    else:
        assert granted == 1, perf_block["plan"]
        assert s4["jobs"] == 1, s4
        assert not (s4.get("chunk_slices") or 0) > 1, s4
        assert s4.get("jobs_limit_reason") == "caliper_serial", s4
        eff = perf_block["plan"].get("effective") or {}
        assert eff.get("clamped") is True, eff
        assert eff.get("reason") in ("memory_budget", "load_budget"), eff
    # lines_selection 同形对象
    assert isinstance(s4.get("lines_selection"), dict)
    assert s4["lines_selection"] == r1["summary"]["lines_selection"]
    # verdict 条目恰一次且与串行同图
    assert _verdict_map(proj["root"]) == m1
    assert len(m1) == 3


@pytest.mark.real_godot
def test_caliper_serial_clamp_discloses_budget_plan(proj, monkeypatch):
    """SEE-1809 R5（设计 §5.3 T07/T08/T14；库直调入口）：固定紧水位快照
    把显式 `--jobs 4` 钳到卡尺串行面时，`summary.perf` 必须携带计划授予
    值与预算原因——`granted==1`、`clamped` 真、`reason` ∈ 预算词表，
    `jobs==1`、`requested_jobs==4`、`caliper_serial` 具名同面成立。
    预算钳制行为本身不放宽：断言的是披露契约。"""
    from godot_qa_toolkit.gutexec import perf
    from godot_qa_toolkit.mutation.runner import run_mutation
    from tests.support.real_godot import require_real_godot

    require_real_godot()
    sel = _selected_lines(proj)
    # 先行预热：串行预热 map/baseline/store（请求面与卡尺两例同构）。
    _run_cli(proj, "--lines", sel, "--mutate-all", "--auto-prepare")

    import time as _time

    def _tight_snapshot():
        return {"sampled_at": _time.time(), "mem_total_mib": 16384,
                "mem_available_mib": 12000,
                "mem_available_source": "memavailable",
                "cgroup_mem_max_mib": None, "cgroup_headroom_mib": None,
                "load1": 0.0, "load5": 0.0, "cores": 16}

    monkeypatch.setattr(perf, "sample_snapshot", _tight_snapshot)
    perf.reset_snapshot_cache()
    result = run_mutation(
        file_path=str(proj["target"]), project_root=str(proj["root"]),
        budget=10, timeout_s=240,
        select_lines=[int(x) for x in sel.split(",")],
        mutate_all=True, select_mode="line", jobs=4)
    s = result["summary"]
    assert s["jobs"] == 1, s
    assert s.get("requested_jobs") == 4, s
    assert s.get("jobs_limit_reason") == "caliper_serial", s
    perf_block = s.get("perf")
    assert isinstance(perf_block, dict) and perf_block.get("plan"), \
        "钳到卡尺串行时 summary.perf 必须携带计划披露"
    eff = perf_block["plan"]["effective"]
    assert eff.get("granted") == 1, eff
    assert eff.get("clamped") is True, eff
    assert eff.get("reason") in ("memory_budget", "load_budget"), eff


@pytest.mark.real_godot
def test_caliper_parallel_bites_with_granted_ge2(proj, monkeypatch):
    """SEE-1809 R5（库直调入口，授予 ≥2 面）：固定充足快照（授予 ≥2）
    时卡尺并行面必须咬合——编排体直连真池 / 并行面被旁路回串行 /
    run_parallel 恒 None 等错误实现都让 chunk_slices 缺失而红；
    `jobs` 不得超过计划授予值（预算封顶钉）。"""
    from godot_qa_toolkit.gutexec import perf
    from godot_qa_toolkit.mutation.runner import run_mutation
    from tests.support.real_godot import require_real_godot

    require_real_godot()
    sel = _selected_lines(proj)
    _run_cli(proj, "--lines", sel, "--mutate-all", "--auto-prepare")

    import time as _time

    def _abundant_snapshot():
        return {"sampled_at": _time.time(), "mem_total_mib": 262144,
                "mem_available_mib": 245760,
                "mem_available_source": "memavailable",
                "cgroup_mem_max_mib": None, "cgroup_headroom_mib": None,
                "load1": 0.0, "load5": 0.0, "cores": 16}

    monkeypatch.setattr(perf, "sample_snapshot", _abundant_snapshot)
    perf.reset_snapshot_cache()
    result = run_mutation(
        file_path=str(proj["target"]), project_root=str(proj["root"]),
        budget=10, timeout_s=240,
        select_lines=[int(x) for x in sel.split(",")],
        mutate_all=True, select_mode="line", jobs=4)
    s = result["summary"]
    perf_block = s.get("perf")
    assert isinstance(perf_block, dict) and perf_block.get("plan"), s
    eff = perf_block["plan"].get("effective") or {}
    granted = eff.get("granted")
    assert granted is not None and granted >= 2, eff
    assert (s.get("chunk_slices") or 0) > 1, s
    assert s["jobs"] == min(4, s["chunk_slices"]), s
    assert s["jobs"] <= granted, s
    assert s.get("requested_jobs") == 4
