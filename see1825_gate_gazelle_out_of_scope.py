"""根级门 wrapper（§SPEC-056，实现在 //tools/lint:gazelle_scope_lint.py）。"""

import os
import runpy
import sys


def main() -> int:
    root = os.environ.get("RUNFILES_DIR") or os.environ.get("TEST_SRCDIR") or ""
    p = os.path.join(root, "_main", "tools/lint/gazelle_scope_lint.py")
    if not os.path.isfile(p):
        raise SystemExit(f"runfiles miss: {p}")
    old_argv = sys.argv[:]
    try:
        sys.argv = [p]
        runpy.run_path(p, run_name="__main__")
    except SystemExit as exc:
        return int(exc.code or 0)
    finally:
        sys.argv = old_argv
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
