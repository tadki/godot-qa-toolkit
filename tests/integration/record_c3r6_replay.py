#!/usr/bin/env python3
"""SEE-1695 §SPEC-008：c3r6 录制件生成驱动（真实引擎，来源三件齐全）。

生成命令（GQT_GODOT_BIN 指向真引擎、GQT_FORMS_GUT_DIR 指向 GUT addon
时）：

    python3 tests/integration/record_c3r6_replay.py --case all

逐 case 独立工作区（/tmp 下真拷贝、隔离 HOME/XDG/TMPDIR）；产出
tests/unit/recordings/c3r6/<case>/manifest.json（含 provenance：Godot
版本、GUT 版本、gqt 提交、生成命令）。生成过程零 commit、零 push。
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "src"))
sys.path.insert(0, str(REPO))

from tests.support import r6_replay_flow as flow  # noqa: E402
from tests.support.real_godot import engine_subprocess_env, require_real_godot  # noqa: E402

CASES = ("case_b", "case_d", "case_e")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--case", choices=(*CASES, "all"), default="all")
    ap.add_argument("--out", default=str(flow.RECORDINGS_DIR))
    args = ap.parse_args()

    godot = require_real_godot()
    cases = list(CASES) if args.case == "all" else [args.case]
    out_root = Path(args.out)

    for case in cases:
        workspace = Path(tempfile.mkdtemp(
            prefix=f"gqt-record-{case}-", dir=os.environ.get(
                "GQT_REALMACHINE_TMP", tempfile.gettempdir())))
        try:
            env = engine_subprocess_env(
                extra={"PYTHONPATH": str(REPO / "src"),
                       "GQT_GODOT_BIN": godot},
                home_root=workspace / "tpl-home")
            manifest = flow.build_case_recording(
                case, workspace, godot, env,
                generated_by=("python3 tests/integration/"
                              "record_c3r6_replay.py "
                              f"--case {case}"))
            manifest = flow.finalize_manifest(manifest)
            dest = flow.rs.write_recording(out_root / case, manifest)
            data = manifest["case_data"]
            print(f"[record] {case}: entries="
                  f"{len(manifest['entries'])} digest="
                  f"{manifest['semantic_digest'][:12]} base="
                  f"{manifest['base_counts']} -> {dest}")
            print(f"[record] {case} case_data={data}")
        finally:
            shutil.rmtree(workspace, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
