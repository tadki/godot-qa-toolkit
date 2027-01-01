"""SEE-1562 R25 — §SPEC-070 Final Review 阻断修复。

FR-1 备份/恢复信任边界（私有备份根 + ownership/mode + root 限定 +
symlink 拒绝 + 原子恢复）；FR-2 shadow 不与 base 共享可写 inode；
FR-3 root 外目标转 MeasurementError；FR-4 块压缩近似显式披露；
FR-5 全部 LOW（union:null 重复身份、arm_failures 死代码、diagnose
ok/--godot-bin、sink_path、str 行号契约、docs 旧阈值）。
"""

from __future__ import annotations

import io
import json
import os
import subprocess as sp
import sys
import tempfile  # gazelle:include_dep //:cli_subproc_py_info
from contextlib import redirect_stdout
from pathlib import Path

import pytest

from tests.unit.final_review_fixtures import _prepare_shadow  # noqa: F401

from tests.unit.final_review_fixtures import (  # noqa: F401
    MeasurementError,
    _backup_base,
    _recover_stale_backups,
    _rel_within_root,
)

from tests.unit.final_review_fixtures import (  # noqa: F401
    _load_baseline_report,
)

from godot_qa_toolkit.measurement.orchestrator import (
    run_measurement,
)

REPO = Path(__file__).parents[2]
from godot_qa_toolkit.measurement.recipe import build_recipe
from godot_qa_toolkit.cli import build_parser

from tests.support.canonical_report import FakeGodot

TARGET_SRC = """extends RefCounted


func work(n: int) -> int:
\tvar acc = 0
\tfor i in range(n):
\t\tacc += i
\treturn acc
"""


@pytest.fixture(autouse=True)
def _restore_subprocess():
    orig = sp.run
    yield
    sp.run = orig


@pytest.fixture(autouse=True)
def _reset_mutation_process_state():
    """§SPEC-079-rebase：in-process 测试会改写跨测试进程态——
    detect_binary_kind 的 per-process 缓存（M2 用 quiet-godot 判出
    win64 会泄漏给 battery 的 worker 通道）与 runner 的
    _ACTIVE_ENV/_ACTIVE_SCRIPT/_ACTIVE_GATE_ROOT 全局。每个测试后
    复位，避免同 pytest 进程内的跨文件状态泄漏。"""
    yield
    from godot_qa_toolkit.gutexec import engine as _inject
    from godot_qa_toolkit.mutation import runner as _runner
    _inject.reset_binary_kind_cache()
    _runner._ACTIVE_ENV = None
    _runner._ACTIVE_SCRIPT = _runner.GUT_SCRIPT_RES_PATH
    _runner._ACTIVE_GATE_ROOT = None


@pytest.fixture()
def project(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    (root / "addons" / "gut").mkdir(parents=True)
    (root / "addons" / "gut" / "gut_cmdln.gd").write_text("# gut\n")
    (root / "project.godot").write_text(
        'config_version=5\n[application]\nconfig/name="fr25-fixture"\n')
    (root / ".gutconfig.json").write_text(json.dumps(
        {"dirs": ["res://tests/"], "include_subdirs": True,
         "prefix": "test_"}))
    (root / "tests" / "unit").mkdir(parents=True)
    # §SPEC-079 引用面：运行时映射归属只认 preload/load(...) 调用
    # 字面量——fixture 以真实 preload 引用 cell.gd，避免 zero-ref 短路在
    # 启动反例中先于真实拉起点返回（mutation 反例须到达 spawn_godot）。
    (root / "tests" / "unit" / "test_game.gd").write_text(
        "extends GutTest\nconst TARGET := preload(\"res://src_game/cell.gd\")\n"
        "func test_ok() -> void:\n\tassert_true(true)\n")
    feats = root / "addons" / "gqt_gherkin" / "features"
    feats.mkdir(parents=True)
    (feats / "demo.feature").write_text(
        "Feature: F\n  Scenario Outline: s\n    Then hp is <left>\n"
        "    # types: <hp>:int, <left>:numeric\n    Examples:\n"
        "      | hp | left |\n      | 10 | 7    |\n")
    game = root / "src_game"
    game.mkdir()
    (game / "cell.gd").write_text(TARGET_SRC)
    from tests.unit.gherkin_fixtures import ensure_addon_metadata
    ensure_addon_metadata(root)
    return root


def _recipe(project: Path) -> dict:
    recipe, error = build_recipe(project)
    assert error is None
    return recipe


def _targets(project: Path) -> list[str]:
    return sorted(str(p) for p in (project / "src_game").glob("*.gd"))


# ------------------------------------------------- FR-1 备份/恢复信任边界

def test_backup_base_is_private_mode_0700(tmp_path):
    # SEE-1665：备份根随项目树走（<root>/.qa-cache/gqt-canonical-backups-<uid>）
    base = _backup_base(tmp_path)
    assert base.is_dir()
    assert not base.is_symlink()
    st = base.stat()
    assert st.st_mode & 0o077 == 0, oct(st.st_mode & 0o777)
    if hasattr(os, "getuid"):
        assert st.st_uid == os.getuid()


def test_recovery_rejects_out_of_root_and_symlink_targets(
        project, tmp_path):
    """files/created 中的 root 外路径与 symlink 叶子 → 记录整体跳过，
    任意覆写/删除不可达；root 内合法条目单独成记录时正常恢复。"""
    outside = tmp_path / "outside.gd"
    outside.write_text("OUTSIDE-ORIGINAL")
    evil = tmp_path / "evil-target.gd"
    evil.write_text("EVIL-ORIGINAL")
    link = project / "src_game" / "link.gd"
    link.write_text("LINK-ORIGINAL")
    link_target = tmp_path / "link-victim.txt"
    link_target.write_text("VICTIM")
    link.unlink()
    link.symlink_to(link_target)

    base = _backup_base(project)
    d = base / "r25-stale-evil"
    d.mkdir(mode=0o700)
    (d / "started.json").write_text(json.dumps({
        "run_uuid": "r25-stale-evil",
        "project_root": str(project),
        "files": {
            str(project / "src_game" / "cell.gd"): "REWRITTEN",
            str(outside): "REWRITTEN",
            str(evil): "REWRITTEN",
            str(link): "REWRITTEN",
        },
        "created": [str(tmp_path / "created-evil.txt")],
    }), encoding="utf-8")

    restored = _recover_stale_backups(project)
    assert restored == 0  # 含越界/ symlink 条目的记录整体拒绝
    assert (project / "src_game" / "cell.gd").read_text() == TARGET_SRC
    assert outside.read_text() == "OUTSIDE-ORIGINAL"
    assert evil.read_text() == "EVIL-ORIGINAL"
    assert link_target.read_text() == "VICTIM"
    assert d.exists()  # 不可信记录不删除（不掩盖篡改痕迹）
    import shutil as _sh
    _sh.rmtree(d)


def test_recovery_restores_contained_record_atomically(project):
    base = _backup_base(project)
    d = base / "r25-stale-clean"
    d.mkdir(mode=0o700)
    (d / "started.json").write_text(json.dumps({
        "run_uuid": "r25-stale-clean",
        "project_root": str(project),
        "files": {str(project / "src_game" / "cell.gd"): "ORIGINAL"},
        "created": [str(project / "addons" / "gqt_cov_flusher.gd")],
    }), encoding="utf-8")
    (project / "src_game" / "cell.gd").write_text("INSTRUMENTED")
    created = project / "addons" / "gqt_cov_flusher.gd"
    created.parent.mkdir(parents=True, exist_ok=True)
    created.write_text("finalizer")

    restored = _recover_stale_backups(project)
    assert restored == 1
    assert (project / "src_game" / "cell.gd").read_text() == "ORIGINAL"
    assert not created.exists()
    assert not d.exists()
    leftovers = list(project.glob("src_game/.*gqt-tmp*"))
    assert leftovers == []  # 原子写零临时残留


def test_recovery_skips_foreign_writable_dir(project, tmp_path):
    """备份目录开放组/他者写位（或属主非当前用户）→ 不信任、不恢复。"""
    base = _backup_base(project)
    d = base / "r25-stale-loose"
    d.mkdir(mode=0o700, exist_ok=True)
    (d / "started.json").write_text(json.dumps({
        "run_uuid": "r25-stale-loose",
        "project_root": str(project),
        "files": {str(project / "src_game" / "cell.gd"): "REWRITTEN"},
    }), encoding="utf-8")
    os.chmod(d, 0o777)
    try:
        restored = _recover_stale_backups(project)
        assert restored == 0
        assert (project / "src_game" / "cell.gd").read_text() == TARGET_SRC
        assert d.exists()
    finally:
        import shutil as _sh
        os.chmod(d, 0o700)
        _sh.rmtree(d, ignore_errors=True)  # 共享私有根不留给其他测试


# --------------------------------------------------- FR-2 shadow inode 隔离

def test_shadow_does_not_share_writable_inodes(project):
    shadow, _disc = _prepare_shadow(project, "r25shadow", 0)
    try:
        base_file = project / "src_game" / "cell.gd"
        shadow_file = shadow / "src_game" / "cell.gd"
        assert os.stat(shadow_file).st_nlink == 1, (
            "shadow 不得与 base 共享 inode（cp -al hardlink farm 已禁用）")
        shadow_file.write_text("RUNTIME-WRITE")
        assert base_file.read_text() == TARGET_SRC, (
            "shadow 运行期写不得写穿 base")
    finally:
        import shutil as _sh
        _sh.rmtree(shadow, ignore_errors=True)


# ------------------------------------------------- §SPEC-071 H1 symlink 写穿

def test_shadow_dereferences_symlinks_zero_write_through(
        project, tmp_path):
    """§SPEC-071 H1（Revy R26-H1 反例闭合）：shadow 内任意复制的 symlink
    （绝对/相对）解引用为常规文件/实拷贝——运行期写零写穿 base；悬空
    链接移除并经 disclosure 显式披露。"""
    victim = tmp_path / "victim.gd"
    victim.write_text("BASE-ORIGINAL")
    base_file = project / "src_game" / "cell.gd"
    # 绝对 symlink → base victim（R26-H1 原反例）
    (project / "src_game" / "linked.gd").symlink_to(victim)
    # 相对 symlink → project 内另一文件
    (project / "src_game" / "rel.gd").symlink_to("cell.gd")
    # 悬空 symlink
    (project / "src_game" / "dangling.gd").symlink_to(
        tmp_path / "nonexistent.gd")

    shadow, disc = _prepare_shadow(project, "r27shadow", 0)
    try:
        assert disc["symlinks_dereferenced"] >= 2
        assert disc["dangling_links_removed"] >= 1
        # shadow 内零 symlink 残留
        assert not any(p.is_symlink() for p in shadow.rglob("*"))
        # 原反例路径：写入不再写穿 base victim
        linked = shadow / "src_game" / "linked.gd"
        assert linked.is_file() and not linked.is_symlink()
        linked.write_text("PWNED")
        assert victim.read_text() == "BASE-ORIGINAL"
        # 相对链接同样解引用为自有 inode
        relf = shadow / "src_game" / "rel.gd"
        relf.write_text("REL-WRITE")
        assert base_file.read_text() == TARGET_SRC
        # 悬空链接已移除
        assert not (shadow / "src_game" / "dangling.gd").exists()
    finally:
        import shutil as _sh
        _sh.rmtree(shadow, ignore_errors=True)


# ------------------------------------------------------------- FR-3

def test_rel_within_root_raises_domain_error(project):
    outside = str(project.parent / "out.gd")
    with pytest.raises(MeasurementError, match="outside project root"):
        _rel_within_root(outside, project)
    assert _rel_within_root(str(project / "src_game" / "cell.gd"),
                            project) == "src_game/cell.gd"


def test_run_canonical_root_external_target_is_domain_error(
        project, tmp_path):
    outside = tmp_path / "out.gd"
    outside.write_text("extends RefCounted\nfunc x():\n\treturn 1\n")
    with pytest.raises(MeasurementError, match="outside project root"):
        run_measurement(project, [str(outside)], _recipe(project))


def test_cli_root_external_target_emits_tool_json(project, tmp_path,
                                                  monkeypatch):
    outside_dir = tmp_path / "outside-root"
    outside_dir.mkdir()
    (outside_dir / "out.gd").write_text(
        "extends RefCounted\nfunc x():\n\treturn 1\n")
    recipe_path = tmp_path / "recipe.json"
    # §SPEC-075：CI 纯净环境无 godot——CLI 前置校验需可解析到存在且
    # 可执行的二进制（sys.executable 恒满足）
    monkeypatch.setenv("GQT_GODOT_BIN", sys.executable)
    recipe_path.write_text(json.dumps(_recipe(project)), encoding="utf-8")
    args = build_parser().parse_args(["measure", "run", str(outside_dir),
        "--project-root", str(project),
        "--recipe", str(recipe_path), "--out", str(tmp_path / "out.json")])
    orig = sp.run
    sp.run = FakeGodot(project)
    try:
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = args.func(args)
    finally:
        sp.run = orig
    assert code == 1
    payload = json.loads(buf.getvalue())
    assert payload["tool"] == "measure.run" and payload["ok"] is False
    assert payload["summary"]["measurement_error"] is True
    assert "outside project root" in payload["summary"]["error"]


# ------------------------------------------------------------- FR-4

def test_report_discloses_block_semantics(project, tmp_path):
    # CI 无 godot PATH：GUT 腿必须由 FakeGodot 驱动（不得依赖本机二进制）
    sp.run = FakeGodot(project)
    report = run_measurement(project, _targets(project), _recipe(project))
    sem = report["coverage_semantics"]
    assert sem["block_compressed_files"] >= 1
    assert sem["statement_files"] >= 0
    assert "approximation" in sem["semantics"]
    assert "not per-statement exact" in sem["semantics"]
    # §SPEC-070/R26 FR-4 record 级闭合：块压缩文件的每条 record 与
    # crap_line 均为 block_entry_approximation，不再冒充精确
    # statement_start_line；statement 文件保持精确语义；顶层为 mixed
    crap = report["crap"]
    counts = crap["coverage_semantics_counts"]
    assert counts.get("block_entry_approximation", 0) \
        == sem["block_compressed_files"]
    if counts.get("statement_start_line") and \
            counts.get("block_entry_approximation"):
        assert crap["coverage_semantics"] == "mixed"
    else:
        assert crap["coverage_semantics"] == (
            "block_entry_approximation"
            if counts.get("block_entry_approximation")
            else "statement_start_line")
    by_fid_sem = {(r["function_id"], r["coverage_semantics"],
                  r["crap_line"]["coverage_semantics"])
                  for r in crap["records"]}
    sems = {s for (_f, s, _cl) in by_fid_sem}
    assert sems <= {"block_entry_approximation", "statement_start_line"}
    assert "block_entry_approximation" in sems
    assert all(cl == s for (_f, s, cl) in by_fid_sem)


# ------------------------------------------------------------- FR-5

def test_baseline_duplicate_file_via_null_union_rejected(tmp_path):
    doc = {
        "unions": [
            {"file": "res://a.gd", "union": {"per_fid": [
                {"fid": "f", "covered_line_ids": [1], "total": 1}]}},
            {"file": "res://a.gd", "union": None},
        ],
        "crap": {"records": []},
    }
    p = tmp_path / "b.json"
    p.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(MeasurementError, match="duplicate"):
        _load_baseline_report(str(p))


def test_baseline_non_digit_string_line_id_rejected(tmp_path):
    doc = {
        "unions": [{"file": "res://a.gd", "union": {"per_fid": [
            {"fid": "f", "covered_line_ids": ["abc"], "total": 1}]}}],
        "crap": {"records": []},
    }
    p = tmp_path / "b.json"
    p.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(MeasurementError, match="covered_line_ids"):
        _load_baseline_report(str(p))
    # 数字字符串仍合法（sink 落盘形态）
    doc["unions"][0]["union"]["per_fid"][0]["covered_line_ids"] = ["0", "1"]
    p.write_text(json.dumps(doc), encoding="utf-8")
    lines, _ = _load_baseline_report(str(p))
    assert lines["res://a.gd"]["f"] == (frozenset({"0", "1"}), 1)


def test_diagnose_gate_flags_timed_out_feature():
    from godot_qa_toolkit.cli import _diagnose_gate
    ok, failures = _diagnose_gate({"features": [
        {"key": "a", "instrumented": {"timed_out": False}},
        {"key": "b", "instrumented": {"timed_out": True}},
    ]})
    assert ok is False
    assert any("b" in f["reason"] for f in failures)
    ok, failures = _diagnose_gate({"features": [
        {"key": "a", "instrumented": {"timed_out": False}}]})
    assert ok is True and failures == []


def test_cli_diagnose_forwards_godot_bin(project, tmp_path):
    """--godot-bin 不再是死旗标：显式非法路径在此早验证并转统一 JSON
    契约（ok=false），先于任何 GUT 执行。"""
    recipe_path = tmp_path / "recipe.json"
    recipe_path.write_text(json.dumps(_recipe(project)), encoding="utf-8")
    args = build_parser().parse_args(["measure", "diagnose", str(project / "src_game"),
        "--project-root", str(project),
        "--recipe", str(recipe_path), "--features", "demo",
        "--out", str(tmp_path / "diag.json"),
        "--godot-bin", str(tmp_path / "nonexistent-godot")])
    buf = io.StringIO()
    with redirect_stdout(buf):
        code = args.func(args)
    assert code == 1
    payload = json.loads(buf.getvalue())
    assert payload["tool"] == "measure.diagnose"
    assert payload["ok"] is False


def test_canonical_evidence_record_has_no_phantom_sink_path(
        project, tmp_path):
    # CI 无 godot PATH：GUT 腿必须由 FakeGodot 驱动
    sp.run = FakeGodot(project)
    evidence = tmp_path / "evidence"
    run_measurement(project, _targets(project), _recipe(project),
                  evidence_out=str(evidence))
    records = [p for p in evidence.glob("*.json")
               if "run_record" in p.name or "record" in p.name]
    assert records, "evidence run records must exist"
    for p in records:
        doc = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(doc, dict) and "run_uuid" in doc:
            assert "sink_path" not in doc, (
                "canonical evidence record 不得携带指向不存在位置的 sink_path")


# ---------------------------------------- R26：FR-1 残余加固反例

def test_atomic_write_excl_0600_no_leftover(project):
    """O_CREAT|O_EXCL|O_NOFOLLOW + 0600 + 随机后缀（经 pinned dirfd）：
    临时名不可抢注、不跟随 symlink、replace 后零残留、终态 0600。"""
    from godot_qa_toolkit.measurement.backup import \
        _atomic_write_via_dir_fd
    src_dir = project / "src_game"
    target = src_dir / "cell.gd"
    dir_fd = os.open(src_dir, os.O_RDONLY | os.O_NOFOLLOW
                     | os.O_DIRECTORY)
    try:
        _atomic_write_via_dir_fd(dir_fd, "cell.gd", "ATOMIC-CONTENT")
    finally:
        os.close(dir_fd)
    assert target.read_text() == "ATOMIC-CONTENT"
    assert target.stat().st_mode & 0o777 == 0o600
    assert list(src_dir.glob(".*gqt-tmp*")) == []


def test_backup_base_rejects_symlink(tmp_path):
    # SEE-1665：备份根落 <root>/.qa-cache/ 下——symlink 拒绝语义不变
    root = tmp_path / "proj"
    root.mkdir()
    import shutil as _sh
    real_dir = tmp_path / "gqt-r26-real"
    real_dir.mkdir(mode=0o700)
    base = root / ".qa-cache" / f"gqt-canonical-backups-{os.getuid()}"
    base.parent.mkdir(parents=True)
    base.symlink_to(real_dir)
    try:
        with pytest.raises(MeasurementError, match="private directory|not a"):
            _backup_base(root)
    finally:
        base.unlink()
        _sh.rmtree(real_dir, ignore_errors=True)


def test_backup_base_no_uid_fails_loud(monkeypatch, tmp_path):
    """无 uid 的非 POSIX 平台：显式 MeasurementError，不做不安全回退。"""
    monkeypatch.delattr(os, "getuid", raising=False)
    with pytest.raises(MeasurementError, match="POSIX uid"):
        _backup_base(tmp_path)


def test_backup_base_rejects_tampered_mode(tmp_path):
    base = _backup_base(tmp_path)
    import shutil as _sh
    os.chmod(base, 0o755)
    try:
        with pytest.raises(MeasurementError, match="not private"):
            _backup_base(tmp_path)
    finally:
        os.chmod(base, 0o700)


# ---------------------------------------- §SPEC-071 H2 竞态注入（确定性）





# ---------------------------------------- §SPEC-071 L1 marker schema



# ---------------------------------------- §SPEC-071 L2 ghost 回放语义



# ---------------------------------------- §SPEC-071 L3 文档/负行号



# ------------------------- §SPEC-072 快照无关 no-write-through（真实序列）







# ------------------------- §SPEC-073 目录链接解引用语义（R28 反例闭合）









# ------------------------- §SPEC-074 R30：只读目录 + 泄漏 + CLI 契约

def _shadow_leak_count() -> int:
    import glob as _g
    return len(_g.glob(str(Path(tempfile.gettempdir()) / "gqt-shadow-*")))


def _readonly_dangling_base(project, tmp_path) -> Path:
    """构造只读目录（0555）内含悬空链接的 base；返回只读目录路径。
    非 root 环境专用（root 无法构造写位缺失）。"""
    ro = project / "readonly-outer"
    ro.mkdir()
    (ro / "dangling.gd").symlink_to(tmp_path / "nonexistent.gd")
    os.chmod(ro, 0o555)
    return ro








# ------------------------- §SPEC-075 R31：godot 二进制启动校验







# ------------------------- §SPEC-076 R32：启动校验与拉起条件一致

def _spawn_cli_mismatch(tool: str, godot_bin_env: str, project: Path,
                        tmp_path: Path, monkeypatch):
    """§SPEC-076 四形态真实 CLI 反例驱动：spawn cwd = tmp_path（CLI cwd，
    放置诱饵 wrapper/伪二进制），project root（= 子进程 cwd）不含任何
    godot——校验与拉起条件一致后两形态均须 tool JSON ok=false。"""
    import io
    from contextlib import redirect_stdout

    from godot_qa_toolkit.cli import build_parser

    monkeypatch.chdir(tmp_path)
    recipe_path = tmp_path / "recipe.json"
    recipe_path.write_text(json.dumps(_recipe(project)), encoding="utf-8")
    tail = ["measure", "run", str(project / "src_game"),
            "--project-root", str(project),
            "--recipe", str(recipe_path), "--out", str(tmp_path / "out.json")]
    if tool == "measure.diagnose":
        tail = ["measure", "diagnose", str(project / "src_game"),
                "--project-root", str(project),
                "--recipe", str(recipe_path), "--features", "demo",
                "--out", str(tmp_path / "diag.json")]
    args = build_parser().parse_args(tail)
    old_bin = os.environ.get("GQT_GODOT_BIN")
    old_path = os.environ.get("PATH")
    os.environ["GQT_GODOT_BIN"] = godot_bin_env
    os.environ["PATH"] = "/usr/bin:/bin"
    orig = sp.run
    sp.run = FakeGodot(project)
    try:
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = args.func(args)
    finally:
        sp.run = orig
        if old_bin is None:
            os.environ.pop("GQT_GODOT_BIN", None)
        else:
            os.environ["GQT_GODOT_BIN"] = old_bin
        if old_path is None:
            os.environ.pop("PATH", None)
        else:
            os.environ["PATH"] = old_path
    assert code == 1
    payload = json.loads(buf.getvalue())
    assert payload["tool"] == tool and payload["ok"] is False
    assert payload["summary"]["error"]
    return payload














# ------------------------- §SPEC-077 R33：裸名/路径形态判定修正







# ------------------------- §SPEC-078/079：启动失败领域收口

def _spawn_clean_env(tool_args, project, tmp_path, extra_env=None):
    """纯净环境（PATH 无 godot、无 GQT_GODOT_BIN，可经 extra_env 覆写）
    真实 CLI 子进程驱动：断言 exit 1 + 领域 JSON ok=false + stderr 零
    traceback（具体错误消息断言由调用方追加）。§SPEC-079 B 后启动失败
    由真实拉起点 spawn_godot 收口，入口不再静态拦截。"""
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path / "home"),
           "TMPDIR": str(tmp_path / "tmp"), "LANG": "C.UTF-8",
           "PYTHONPATH": os.environ.get("PYTHONPATH") or str(REPO / "src"), "GQT_PERF_BUDGET_DIR": os.environ.get("GQT_PERF_BUDGET_DIR") or str(tmp_path / "perf")}
    if extra_env:
        env.update(extra_env)
    # C3-R16：同测试可能多次调用 helper（每次都重设干净 env）——幂等。
    (tmp_path / "home").mkdir(exist_ok=True)
    (tmp_path / "tmp").mkdir(exist_ok=True)
    proc = sp.run(
        [sys.executable, "-m", "godot_qa_toolkit.cli", *tool_args,
         "--project-root", str(project)],
        capture_output=True, text=True, timeout=120, env=env,
        cwd=str(REPO))
    assert proc.returncode == 1, proc.stderr[-800:]
    payload = json.loads(proc.stdout)
    assert payload["ok"] is False
    assert "Traceback" not in proc.stderr, proc.stderr[-800:]
    assert proc.stdout.strip(), "stdout 非空"
    return payload


def _mutation_target(project):
    return str(project / "src_game" / "cell.gd")


def _compile_demo_suite(project, tmp_path):
    """编译 fixture 的 demo 特性到标准 gherkin/ir（mutate 前置——
    replay_check 需要已编译 IR；compile 不拉 Godot）。"""
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path / "home"),
           "TMPDIR": str(tmp_path / "tmp"), "LANG": "C.UTF-8",
           "PYTHONPATH": os.environ.get("PYTHONPATH") or str(REPO / "src"), "GQT_PERF_BUDGET_DIR": os.environ.get("GQT_PERF_BUDGET_DIR") or str(tmp_path / "perf")}
    proc = sp.run(
        [sys.executable, "-m", "godot_qa_toolkit.cli","gherkin", "compile",
         str(project / "addons" / "gqt_gherkin" / "features" / "demo.feature"),
         "--project-root", str(project), "--write"],
        capture_output=True, text=True, timeout=60, env=env,
        cwd=str(REPO))
    assert proc.returncode == 0, proc.stderr[-800:]












# ------------------------- §SPEC-079 R35：伪格式五路领域收口

def _pseudo_elf(tmp_path):
    """R34-M1 形态 1：仅 4 字节魔数 + 垃圾（截断/损坏下载常见形态）。"""
    f = tmp_path / "pseudo-elf-godot"
    f.write_bytes(b"\x7fELFgarbage-not-a-real-executable")
    f.chmod(0o755)
    return f


def _bad_interpreter_godot(tmp_path):
    """R34-M1 形态 2：外层 #! 的解释器带执行位但自身非可执行格式。"""
    interp = tmp_path / "interpreter-not-format"
    interp.write_text("I only have the executable bit\n")
    interp.chmod(0o755)
    outer = tmp_path / "outer-bad-interpreter"
    outer.write_text(f"#!{interp}\nexit 0\n")
    outer.chmod(0o755)
    return outer


















