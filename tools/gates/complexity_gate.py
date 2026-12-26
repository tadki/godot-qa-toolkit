"""§SPEC-A17 Complexity gate（CI 同语义）：`gqt measure complexity
tests/fixtures/complex.gd --warn 10 --max 15` 经 py_binary 入口跑，
rc=0 通过；非 0 → rc=1。"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from python.runfiles import runfiles


def main() -> int:
    r = runfiles.Create()
    sd = r.EnvVars().get("RUNFILES_DIR") or r.EnvVars().get("TEST_SRCDIR")
    gqt = r.Rlocation("_main/src/godot_qa_toolkit/gqt_cli")
    if not gqt:
        print("gqt_cli rlocation miss")
        return 1
    ws = Path(sd) / "_main"
    env = dict(os.environ)
    env["HOME"] = env.get("TEST_TMPDIR") or "/tmp"
    env["GQT_PERF_BUDGET_DIR"] = str(Path(env["HOME"]) / "perf-budget")
    env["GQT_AUTO_IMPORT"] = "0"
    proc = subprocess.run(
        [gqt, "measure", "complexity", "tests/fixtures/complex.gd",
         "--warn", "10", "--max", "15"],
        cwd=ws, capture_output=True, text=True, timeout=300, env=env)
    if proc.returncode != 0:
        sys.stdout.write((proc.stdout or "")[-2500:])
        sys.stderr.write((proc.stderr or "")[-1000:])
        print(f"complexity gate rc={proc.returncode}")
        return 1
    print("complexity gate PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
