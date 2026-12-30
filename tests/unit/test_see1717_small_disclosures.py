"""SEE-1717 §SPEC-017 — 三项小披露（GQT-012/014/015）。

1. 显式 `--timeout` 低于默认值 → 一行 stderr 提示 + summary 标记；
2. `invalid_by_kind` 聚合且合计等于 `invalid_mutants`；
3. 插桩不耐受中断文案首行精简、声明草稿不内联在 stderr（走证据文件）。
"""


from __future__ import annotations

import json
from pathlib import Path

from godot_qa_toolkit.mutation import runner
from godot_qa_toolkit.mutation.reporting import _mutation_report
from godot_qa_toolkit.attrmap.map_source import _intolerance_draft_annex
from godot_qa_toolkit.measurement import arms


# ── 1. timeout 低于默认 ─────────────────────────────────────

def test_timeout_below_default_flag_and_stderr(capsys):
    assert runner.timeout_below_default_disclosure(3, 600) is True
    runner.warn_timeout_below_default(3, 600)
    err = capsys.readouterr().err
    assert "--timeout 3" in err and "600" in err


def test_timeout_default_constant_is_six_hundred():
    """Harden（§SPEC-009 补强）：默认超时常量迁移（T-2）后值恒 600——
    显式 default 形参的既有用例测不到常量漂移，这里钉绑定缺省。"""
    from godot_qa_toolkit.mutation.constants import DEFAULT_TIMEOUT_S

    assert DEFAULT_TIMEOUT_S == 600
    assert runner.DEFAULT_TIMEOUT_S == 600
    assert runner.timeout_below_default_disclosure(600) is False
    assert runner.timeout_below_default_disclosure(599) is True


def test_timeout_at_default_is_silent(capsys):
    assert runner.timeout_below_default_disclosure(600, 600) is False
    assert runner.timeout_below_default_disclosure(900, 600) is False
    runner.warn_timeout_below_default(600, 600)
    assert capsys.readouterr().err == ""


# ── 2. invalid_by_kind 聚合 ────────────────────────────────

def _result(verdict: str, kind: str) -> dict:
    return {"file": "x.gd", "line": 3, "column": 1, "kind": kind,
            "operator": "+", "original": "+", "mutated": "-",
            "verdict": verdict, "reason": "r", "id": "x#f#1"}


def test_invalid_by_kind_aggregates_and_sums():
    results = [_result("invalid_mutant", "AOR"),
               _result("invalid_mutant", "AOR"),
               _result("invalid_mutant", "ROR"),
               _result("killed", "AOR")]
    rep = _mutation_report(
        "x.gd", killed=1, survived=0, timeout_count=0, run_error_count=0,
        suspect_count=0, invalid_count=3, budget=50, results=results)
    s = rep["summary"]
    assert s.get("invalid_by_kind") == {"AOR": 2, "ROR": 1}
    assert sum(s["invalid_by_kind"].values()) == s["invalid_mutants"] == 3


def test_no_invalid_mutants_no_key():
    results = [_result("killed", "AOR")]
    rep = _mutation_report(
        "x.gd", killed=1, survived=0, timeout_count=0, run_error_count=0,
        suspect_count=0, invalid_count=0, budget=50, results=results)
    assert "invalid_by_kind" not in rep["summary"]


# ── 3. 插桩不耐受文案精简 ──────────────────────────────────

PAIRS = ["res://tests/unit/a.gd::test_x", "res://tests/unit/b.gd::test_y"]


def test_intolerance_annex_concise_no_inline_json():
    msg = _intolerance_draft_annex(PAIRS)
    assert "{" not in msg, "declaration draft must not be inlined"
    assert '"tests"' not in msg
    assert "suspected_instrumentation_intolerance" in msg
    assert "declaration draft: not inlined" in msg
    assert len(msg) < 800  # pin: implementation-behavior: msg 不容忍附录消息长度限制小于 800 字符
    # Harden（§SPEC-009 补强）：首行只报计数与 top-1——top-1 必须是
    # 输入对之一（`top1 = ""` 的实现在此必红）。
    assert "top-1: " in msg
    assert any(str(p) in msg for p in PAIRS), msg


def test_classify_intolerance_writes_draft_file(tmp_path, capsys):
    draft_path = tmp_path / "gqt-intolerance-draft.json"
    pairs = {("res://tests/unit/a.gd", "test_x"),
             ("res://tests/unit/b.gd", "test_y")}
    out = arms._classify_suspected_intolerance(pairs, draft_path=draft_path)
    assert out == pairs
    assert draft_path.is_file()
    doc = json.loads(draft_path.read_text(encoding="utf-8"))
    assert isinstance(doc, dict) and isinstance(doc.get("tests"), list)
    assert len(doc["tests"]) == len(pairs), \
        "draft 必须携带全部疑似不耐受对（Harden §SPEC-009 补强）"
    assert all("name" in t for t in doc["tests"])
    err = capsys.readouterr().err
    assert "{" not in err, "declaration draft must not be inlined in stderr"
    assert str(draft_path) in err


# ── M-1（Leader 复核）：首次触达项目中断不污染 git 状态 ────────────

def _git_init_project(tmp_path: Path) -> Path:
    import subprocess
    root = tmp_path / "proj"
    (root / "addons" / "gut").mkdir(parents=True)
    (root / "project.godot").write_text(
        'config_version=5\n[application]\nconfig/name="see1717-m1"\n')
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    subprocess.run(["git", "-C", str(root), "add", "-A"], check=True)
    # S-13：提交身份用仓库级 -c 传入，不读环境/全局 gitconfig——干净
    # 隔离 HOME 与 CI 上没有 user.name/user.email，裸 commit 会 exit 128。
    subprocess.run(["git", "-C", str(root), "-c", "user.name=t",
                    "-c", "user.email=t@l", "commit", "-qm", "base"],
                   check=True)
    return root


def _git_porcelain(root: Path) -> str:
    import subprocess
    return subprocess.run(["git", "-C", str(root), "status", "--porcelain"],
                          capture_output=True, text=True).stdout


def test_arms_draft_on_first_touch_keeps_git_clean(tmp_path):
    import subprocess

    root = _git_init_project(tmp_path)
    pairs = {("res://tests/unit/a.gd", "test_x")}
    arms._classify_suspected_intolerance(
        pairs, draft_path=root / ".qa-cache" / "gqt-intolerance-draft.json")
    assert (root / ".qa-cache" / "gqt-intolerance-draft.json").is_file()
    assert (root / ".qa-cache" / ".gitignore").read_text() == "*\n"
    assert _git_porcelain(root) == ""


def test_refresh_draft_persist_on_first_touch_keeps_git_clean(tmp_path):
    from godot_qa_toolkit.attrmap.map_source import _persist_intolerance_draft

    root = _git_init_project(tmp_path)
    after = {"arms": {"gut_full": {"test_failures": {"new_pairs": [
        "res://tests/unit/a.gd::test_x",
        "res://tests/unit/b.gd::test_y",
    ]}}}}
    dp = _persist_intolerance_draft(str(root), after)
    assert dp is not None and Path(dp).is_file()
    doc = json.loads(Path(dp).read_text(encoding="utf-8"))
    assert isinstance(doc.get("tests"), list) and len(doc["tests"]) == 2
    assert (root / ".qa-cache" / ".gitignore").read_text() == "*\n"
    assert _git_porcelain(root) == ""
