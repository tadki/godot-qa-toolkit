"""§SPEC-A14：F821 门（锁内 ruff，工作区 `python -m ruff` 形态不可用时
直接定位 hub runfiles 的 ruff 原生二进制）。

扫描面 = 工作区 src/ 与 tests/ 全树（沙箱输入挂 src_tests_py_tree）。
正向 rc=0；发现未定义名 → 打印 ruff 输出（含 F821）并 rc=1。
"""

from __future__ import annotations

import glob
import subprocess
import sys
from pathlib import Path

from python.runfiles import runfiles


def _find_ruff() -> str:
    r = runfiles.Create()
    sd = r.EnvVars().get("RUNFILES_DIR") or r.EnvVars().get("TEST_SRCDIR")
    if not sd:
        raise SystemExit("runfiles dir unavailable")
    # hub runfiles 里 wheel 的原生二进制：.../<repo>/bin/ruff
    for cand in glob.glob(str(Path(sd) / "**" / "bin" / "ruff"), recursive=True):
        return cand
    raise SystemExit("ruff binary not found in runfiles")


def _workspace_dir() -> Path:
    r = runfiles.Create()
    sd = r.EnvVars().get("RUNFILES_DIR") or r.EnvVars().get("TEST_SRCDIR")
    return Path(sd) / "_main"


def main() -> int:
    ruff = _find_ruff()
    ws = _workspace_dir()
    proc = subprocess.run(
        [ruff, "check", "--select", "F821", "src", "tests"],
        cwd=ws, capture_output=True, text=True, timeout=600)
    out = (proc.stdout or "") + (proc.stderr or "")
    if proc.returncode != 0:
        sys.stdout.write(out[-4000:])
        print(f"ruff F821 rc={proc.returncode}")
        return 1
    print("ruff F821 clean")
    return 0


if __name__ == "__main__":
    sys.exit(main())
