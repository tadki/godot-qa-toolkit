#!/usr/bin/env python3
"""SEE-1695 §SPEC-008：c3r6 录制件生成驱动（真实引擎，来源三件齐全）。

生成命令（GQT_GODOT_BIN 指向真引擎、GQT_FORMS_GUT_DIR 指向 GUT addon
时）：

    python3 tests/integration/record_c3r6_replay.py --case all

模板流程只走一次、三条用例共享（R4）；模板快照仓内只存一份
（R5：`tests/unit/recordings/c3r6/template.json`）；每 case 产出
`case_X/manifest.json`（不携带快照，语义摘要绑定模板指纹）。生成过程
零 commit、零 push。
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "src"))
sys.path.insert(0, str(REPO))

from tests.support import r6_replay_flow as flow  # noqa: E402
from tests.support import replay_seam as rs  # noqa: E402
from tests.support.real_godot import engine_subprocess_env, require_real_godot  # noqa: E402

CASES = ("case_b", "case_d", "case_e")


def _write_json(path: Path, doc: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=1),
                    encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    # 只允许全量重录：三条用例件共享同一模板件，逐条模式会产出与其余
    # 用例件/仓内模板不配套的半套录制件（加载侧按 case↔template 指纹
    # 具名拒绝）。
    ap.add_argument("--case", choices=("all",), default="all")
    ap.add_argument("--out", default=str(flow.RECORDINGS_DIR))
    args = ap.parse_args()

    godot = require_real_godot()
    cases = list(CASES)
    out_root = Path(args.out)

    workspace = Path(tempfile.mkdtemp(
        prefix="gqt-record-c3r6-",
        dir=os.environ.get("GQT_REALMACHINE_TMP", tempfile.gettempdir())))
    try:
        env = engine_subprocess_env(
            extra={"PYTHONPATH": str(REPO / "src"),
                   "GQT_GODOT_BIN": godot},
            home_root=workspace / "tpl-home")
        proj, base, snapshot, tpl = flow.build_serial_template_state(
            workspace, godot, env)
        template_manifest = flow.build_template_manifest(
            snapshot, str(proj), str(workspace))
        template_manifest["provenance"] = {
            **rs.capture_provenance(godot, flow.gut_addon_src()),
            "generated_by": "python3 tests/integration/"
                            "record_c3r6_replay.py --case all",
        }
        template_manifest = flow.finalize_template_manifest(template_manifest)
        try:
            for case in cases:
                manifest = flow.record_case_on_template(
                    case, workspace, godot, proj, snapshot, base, tpl,
                    generated_by="python3 tests/integration/"
                                 "record_c3r6_replay.py --case all")
                manifest = flow.finalize_manifest(manifest)
                _write_json(out_root / case / "manifest.json", manifest)
                print(f"[record] {case}: entries="
                      f"{len(manifest['entries'])} digest="
                      f"{manifest['semantic_digest'][:12]} base="
                      f"{manifest['base_counts']}")
                print(f"[record] {case} case_data={manifest['case_data']}")
        finally:
            tpl.release()
        _write_json(out_root / "template.json", template_manifest)
        print(f"[record] template: fingerprint entries="
              f"{len(template_manifest['template_fingerprint'])} "
              f"snapshot files={len(template_manifest['template_snapshot'])}")
        return 0
    finally:
        shutil.rmtree(workspace, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
