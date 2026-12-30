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
SEVEN_FILE_COUNTS = {  # pin: implementation-behavior: SEVEN_FILE_COUNTS 冻结各文件函数计数首项 22 核心管理器 38
    "systems/effect/effect_definition_factory.gd": 22,
    "scenes/ui/sane/sane_effect_formatter.gd": 2,
    "autoload/effect_manager.gd": 38,
    "autoload/hardware_manager.gd": 32,
    "autoload/hardware_multi_driver.gd": 11,
    "autoload/sane_subsystem.gd": 45,
    "autoload/shadowconsole_subsystem.gd": 36,
}
SEVEN_TOTAL_FUNCTIONS = 186  # pin: implementation-behavior: SEVEN_TOTAL_FUNCTIONS KOL 冻结快照七函数总清单项数 186
SEVEN_PARITY_MATCH = 183  # pin: implementation-behavior: SEVEN_PARITY_MATCH 冻结对照中期望一致的函数条数 183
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
        root = Path(__file__).parents[2].parent / "KingOfLikes-Godot"
    if not all((root / d).is_dir() for d in ("systems", "scenes", "autoload")):
        return None
    return root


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
    """module 级只读快照夹具（bdd see1546 与 unit 真树钉共用）。

    SEE-1819：缺 KOL 树即红（fail-loud，不跳过）——先查本地 tar 快照
    （Bazel 工作区文件登记的 third_party/ 树 1 tar，sha256 钉死；
    见 SNAPSHOT_TAR_BASENAME / SNAPSHOT_TAR_SHA256），再退回 KOL 检出
    git archive；两者都取不到或摘要/目录缺失即 pytest.fail。"""
    dest = tmp_path_factory.mktemp("kol_snapshot")
    tar_path = _local_snapshot_tar()
    if tar_path is not None:
        return materialize_kol_tar(tar_path, dest)
    repo = kol_repo_root()
    if repo is None:
        pytest.fail(
            "KOL tree not found — real-tree checks fail loudly (SEE-1819): "
            "neither the pinned snapshot tar nor a KOL checkout "
            "(KOL_ROOT/SEE1288_REPO) is available",
            pytrace=False)
    return materialize_kol_snapshot(repo, dest)


# SEE-1819：树 1 快照 tar（沙箱外取自 KOL 固定 SHA，工作区文件登记）。
SNAPSHOT_TAR_BASENAME = "kol-232a1580.tar.gz"
SNAPSHOT_TAR_SHA256 = (
    "3dc46d80e9da06ca1958d0916812f24c3d6b24ffa9f8f2c8fa89755b82c5eff8")
_TREE1_REQUIRED_DIRS = ("systems", "scenes", "autoload")


def _local_snapshot_tar() -> "Path | None":
    """定位本地 tar 快照：$SEE1819_KOL_TAR → 仓根 third_party/。"""
    env = os.environ.get("SEE1819_KOL_TAR")
    if env:
        p = Path(env)
        if not p.is_file():
            pytest.fail(
                f"SEE1819_KOL_TAR points to missing file: {p}", pytrace=False)
        return p
    p = Path(__file__).parents[2] / "third_party" / SNAPSHOT_TAR_BASENAME
    if p.is_file():
        return p
    return None


def materialize_kol_tar(tar_path: Path, dest: Path) -> Path:
    """校验 tar 摘要并解包到 dest；摘要不符/缺目录即具名失败（不跳过）。"""
    import hashlib

    digest = hashlib.sha256(tar_path.read_bytes()).hexdigest()
    if digest != SNAPSHOT_TAR_SHA256:
        pytest.fail(
            f"KOL snapshot tar sha256 mismatch: {tar_path} expected "
            f"{SNAPSHOT_TAR_SHA256}, got {digest}", pytrace=False)
    with tarfile.open(tar_path, mode="r:gz") as tf:
        try:
            tf.extractall(dest, filter="data")
        except TypeError:  # Python < 3.12 无 filter 参数
            tf.extractall(dest)
    roots = [d for d in dest.iterdir() if d.is_dir()]
    root = roots[0] if len(roots) == 1 else dest
    missing = [d for d in _TREE1_REQUIRED_DIRS if not (root / d).is_dir()]
    if missing:
        pytest.fail(
            f"KOL snapshot tar missing required dirs {missing}: {tar_path}",
            pytrace=False)
    return root


def kol_snapshot_available() -> bool:
    """SEE-1819：KOL 树可得性 = 本地 tar 快照或 KOL 检出任一在位。"""
    return _local_snapshot_tar() is not None or kol_repo_root() is not None


def in_bazel_lane() -> bool:
    """SEE-1819 D-006：Bazel 车道判定（runfiles 环境在位）——该车道下
    KOL 输入取不到一律 fail-loud，绝不 skip。"""
    return bool(os.environ.get("TEST_SRCDIR") or os.environ.get("RUNFILES_DIR"))


def should_skip_without_kol() -> bool:
    """原生车道（非 Bazel）：树不可得时保留既有模块级 skip 语义。
    Bazel 车道：不 skip（由 fixture 的 fail-loud 兜底）。"""
    return not kol_snapshot_available() and not in_bazel_lane()
