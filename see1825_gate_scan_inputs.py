"""根级门 wrapper（§SPEC-052，实现在 //tools/lint:scan_decl_root_gate.py）。"""

import os
import runpy


def main() -> int:
    root = os.environ.get("RUNFILES_DIR") or os.environ.get("TEST_SRCDIR") or ""
    p = os.path.join(root, "_main", "tools/lint/scan_decl_root_gate.py")
    if not os.path.isfile(p):
        raise SystemExit(f"runfiles miss: {p}")
    try:
        runpy.run_path(p, run_name="__main__")
    except SystemExit as exc:
        return int(exc.code or 0)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
