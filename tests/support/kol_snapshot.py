"""SEE-1756：KOL 输入树冻结——固定 SHA 的只读快照（单一出处）。

真树用例不读活 KOL 工作树：从 KOL 仓库按 SNAPSHOT_SHA 用 `git archive`
取只读快照到临时目录，计数 / 对拍 / 门禁全对着快照跑——KOL 检出前进或
回退都不影响读数。要更新覆盖（换一棵被钉的输入树）就改 SNAPSHOT_SHA——
一次有意识的改动：改完按两条独立收集面对拍（collect_file 的 radon 块数
vs gdtoolkit 原生 AST func_def 节点数，parity mismatch 必须为 0）重算
下面的计数钉。
"""

from __future__ import annotations

import io
import os
import subprocess
import tarfile
from pathlib import Path

import pytest

# 冻结输入树的 SHA：KOL master 头 232a1580（2026-12-16 QA 失败时对着的那
# 棵树）。要更新覆盖就改这里，是一次有意识的改动。
SNAPSHOT_SHA = "232a158055fee6e17f7cb15cb2b62cb310f1090a"

# 被钉的七个 var def 文件（与 SNAPSHOT_SHA 配套）。
SEVEN_VAR_DEF_FILES = [
    "systems/effect/effect_definition_factory.gd",
    "scenes/ui/sane/sane_effect_formatter.gd",
    "autoload/effect_manager.gd",
    "autoload/hardware_manager.gd",
    "autoload/hardware_multi_driver.gd",
    "autoload/sane_subsystem.gd",
    "autoload/shadowconsole_subsystem.gd",
]

# 快照上的计数真值。逐文件 collect_file 块数 == run_gate 函数数；gdtoolkit
# 原生 AST parity 合计 match 183 + lambda_gap 3 = 186，mismatch 0：
#   effect_definition_factory 22 match / sane_effect_formatter 2 match /
#   effect_manager 38 match / hardware_manager 31 match + 1 lambda_gap /
#   hardware_multi_driver 11 match / sane_subsystem 44 match + 1 lambda_gap /
#   shadowconsole_subsystem 35 match + 1 lambda_gap。
SEVEN_FILE_COUNTS = {
    "systems/effect/effect_definition_factory.gd": 22,
    "scenes/ui/sane/sane_effect_formatter.gd": 2,
    "autoload/effect_manager.gd": 38,
    "autoload/hardware_manager.gd": 32,
    "autoload/hardware_multi_driver.gd": 11,
    "autoload/sane_subsystem.gd": 45,
    "autoload/shadowconsole_subsystem.gd": 36,
}
SEVEN_TOTAL_FUNCTIONS = 186
SEVEN_PARITY_MATCH = 183
SEVEN_PARITY_LAMBDA_GAP = 3

# 快照上的全部存量复杂度违规（三处；旧锚的 vendor_panel 两处已在 KOL
# SEE-1721 Tidy 拆到阈值以下）。
PREEXISTING_VIOLATIONS = {
    ("active_range_calculator.gd", "_compute", 19),
    ("fair_absorption_solver.gd", "solve", 25),
    ("debug_panel.gd", "_row_less", 19),
}


def kol_repo_root() -> "Path | None":
    """按既有口径定位 KOL 检出：KOL_ROOT → SEE1288_REPO → 并排布局。

    SEE1288_SKIP_KOL=1 或找不到具备 systems/scenes/autoload 的检出 →
    None（调用方按原有口径具名跳过）。"""
    if os.environ.get("SEE1288_SKIP_KOL") == "1":
        return None
    root = None
    for env in ("KOL_ROOT", "SEE1288_REPO"):
        value = os.environ.get(env)
        if value:
            root = Path(value)
            break
    if root is None:
        # 本工作区双仓并排布局：gqt/../KingOfLikes-Godot
        root = Path(__file__).resolve().parents[2].parent / "KingOfLikes-Godot"
    if not all((root / d).is_dir() for d in ("systems", "scenes", "autoload")):
        return None
    return root


KOL_REPO = kol_repo_root()


def _git_archive(repo: Path, sha: str) -> "bytes | None":
    proc = subprocess.run(
        ["git", "-C", str(repo), "archive", "--format=tar", sha],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    return proc.stdout if proc.returncode == 0 else None


def materialize_kol_snapshot(repo: Path, dest: Path,
                             sha: str = SNAPSHOT_SHA) -> Path:
    """把 `repo` 里 pinned SHA 的树物化到只读快照 `dest`（git archive）。

    SHA 不在本地对象库（CI 浅克隆等）→ 按 SHA `git fetch origin <sha>`
    一次再取；仍取不到 → 具名失败（附 git fetch 的 stderr 末尾），不退回
    活工作树、不静默 skip。"""
    data = _git_archive(repo, sha)
    fetch_stderr = ""
    if data is None:
        proc = subprocess.run(
            ["git", "-C", str(repo), "fetch", "origin", sha],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        fetch_stderr = proc.stderr.decode("utf-8", errors="replace")
        data = _git_archive(repo, sha)
    if data is None:
        tail = fetch_stderr.strip()[-600:]
        suffix = f"; git fetch stderr: {tail}" if tail else ""
        pytest.fail(
            f"KOL snapshot unavailable: pinned SHA {sha} not in {repo} and "
            f"`git fetch origin {sha}` did not provide it{suffix}",
            pytrace=False,
        )
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as tf:
        try:
            tf.extractall(dest, filter="data")
        except TypeError:  # Python < 3.12 无 filter 参数
            tf.extractall(dest)
    return dest


@pytest.fixture(scope="module")
def kol_snapshot(tmp_path_factory) -> Path:
    """module 级只读快照夹具（bdd see1546 与 unit 真树钉共用）。"""
    repo = kol_repo_root()
    if repo is None:
        pytest.skip("KOL tree not found — real-tree checks skipped")
    dest = tmp_path_factory.mktemp("kol_snapshot")
    return materialize_kol_snapshot(repo, dest)
