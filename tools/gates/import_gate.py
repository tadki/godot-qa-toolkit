"""§SPEC-A16 Import gate（CI 同语义）：
`python -m compileall src/godot_qa_toolkit`（在本沙箱的工作区 src）+
各叶子 `gqt <path> --help` 经 `//src/godot_qa_toolkit:gqt_cli`（py_binary）
真实可导入。任一失败 → rc=1（并打印 stderr）。"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from python.runfiles import runfiles

LEAVES = [
    ["--help"],
    ["gherkin", "--help"],
    ["gherkin", "compile", "--help"],
    ["gherkin", "run", "--help"],
    ["gherkin", "mutate", "--help"],
    ["mutation", "--help"],
    ["measure", "--help"],
    ["measure", "suite", "--help"],
    ["measure", "scope", "--help"],
    ["measure", "run", "--help"],
    ["measure", "diagnose", "--help"],
    ["measure", "map-update", "--help"],
    ["measure", "coverage", "--help"],
    ["measure", "complexity", "--help"],
    ["measure", "arch", "--help"],
    ["measure", "parity", "--help"],
    ["measure", "registry-diff", "--help"],
    ["measure", "risk", "--help"],
    ["doctor", "--help"],
]


def main() -> int:
    r = runfiles.Create()
    sd = r.EnvVars().get("RUNFILES_DIR") or r.EnvVars().get("TEST_SRCDIR")
    gqt = r.Rlocation("_main/src/godot_qa_toolkit/gqt_cli")
    if not gqt:
        print("gqt_cli rlocation miss")
        return 1
    env = dict(os.environ)
    env["HOME"] = env.get("TEST_TMPDIR") or "/tmp"
    env["GQT_PERF_BUDGET_DIR"] = str(Path(env["HOME"]) / "perf-budget")
    env["GQT_AUTO_IMPORT"] = "0"
    # compileall：工作区 src 作为输入树
    ws = Path(sd) / "_main"
    proc = subprocess.run(
        [sys.executable, "-m", "compileall", "-q", str(ws / "src" / "godot_qa_toolkit")],
        capture_output=True, text=True, timeout=300, env=env)
    if proc.returncode != 0:
        sys.stdout.write((proc.stdout or "")[-2000:])
        sys.stderr.write((proc.stderr or "")[-2000:])
        print(f"compileall rc={proc.returncode}")
        return 1
    for leaf in LEAVES:
        p = subprocess.run([gqt] + leaf, capture_output=True, text=True,
                           timeout=300, env=env)
        if p.returncode != 0:
            sys.stdout.write((p.stdout or "")[-1500:])
            sys.stderr.write((p.stderr or "")[-1500:])
            print(f"gqt {' '.join(leaf)} rc={p.returncode}")
            return 1
    print(f"import gate: compileall + {len(LEAVES)} leaves PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
