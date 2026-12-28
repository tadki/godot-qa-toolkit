#!/usr/bin/env python3
"""SEE-1695 §SPEC-008 + SEE-1823 D-002：c3r6 录制件生成驱动（真实引擎）。

    python3 tests/integration/record_c3r6_replay.py --case all

模板流程只走一次；每 case 产出 `case_X/manifest.json`（带
`replay_contract` 契约版本）。SEE-1823 D-002：正式重录自动产出三段差异账
（条目数变化 / 字段增删与签名差异 / 判定数字差异）并追加到
`PROVENANCE.md`（可用 `--diff-account` 指定差异账文件）。
"""


from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from tests.support import r6_replay_flow as flow  # noqa: E402
from tests.support import replay_seam as rs  # noqa: E402
from tests.support.real_godot import engine_subprocess_env, require_real_godot  # noqa: E402

CASES = ("case_b", "case_d", "case_e")


def _write_json(path: Path, doc: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=1),
                    encoding="utf-8")


def _load_old(out_root: Path, case: str) -> dict:
    p = out_root / case / "manifest.json"
    if not p.is_file():
        return {}
    return json.loads(p.read_text(encoding="utf-8"))


def _append_diff_account(diff_path: Path, text: str) -> None:
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    diff_path.parent.mkdir(parents=True, exist_ok=True)
    with diff_path.open("a", encoding="utf-8") as f:
        f.write(f"\n## 自动差异账（{stamp}，record_c3r6_replay.py）\n\n")
        f.write(text + "\n")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--case", choices=("all",), default="all")
    ap.add_argument("--out", default=str(flow.RECORDINGS_DIR))
    ap.add_argument("--diff-account", default=None,
                    help="差异账追加文件（默认 <out>/PROVENANCE.md）")
    args = ap.parse_args()

    godot = require_real_godot()
    cases = list(CASES)
    out_root = Path(args.out)
    diff_path = Path(args.diff_account) if args.diff_account \
        else out_root / "PROVENANCE.md"

    workspace = Path(tempfile.mkdtemp(
        prefix="gqt-record-c3r6-",
        dir=os.environ.get("GQT_REALMACHINE_TMP", tempfile.gettempdir())))
    accounts: list = []
    try:
        env = engine_subprocess_env(
            extra={"PYTHONPATH": str(REPO / "src"),
                   "GQT_GODOT_BIN": godot},
            home_root=workspace / "tpl-home")
        proj, base, snapshot, tpl = flow.build_serial_template_state(
            workspace, godot, env)
        template_manifest = flow.build_template_manifest(
            snapshot, str(proj), str(workspace))
        template_manifest["replay_contract"] = rs.REPLAY_FINGERPRINT_CONTRACT
        template_manifest["provenance"] = {
            **rs.capture_provenance(godot, flow.gut_addon_src()),
            "generated_by": "python3 tests/integration/"
                            "record_c3r6_replay.py --case all",
        }
        template_manifest = flow.finalize_template_manifest(template_manifest)
        try:
            for case in cases:
                old = _load_old(out_root, case)
                manifest = flow.record_case_on_template(
                    case, workspace, godot, proj, snapshot, base, tpl,
                    generated_by="python3 tests/integration/"
                                 "record_c3r6_replay.py --case all")
                manifest = flow.finalize_manifest(manifest)
                _write_json(out_root / case / "manifest.json", manifest)
                accounts.append(flow.diff_account(old, manifest, case))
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
        _append_diff_account(diff_path, "\n".join(accounts))
        print(f"[record] diff account -> {diff_path}")
        return 0
    finally:
        shutil.rmtree(workspace, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
