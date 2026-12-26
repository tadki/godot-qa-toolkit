"""SEE-1819 根级门 wrapper（实现见 //tools；gazelle 不接受根包 scr 跨包）。"""

import os


def main() -> int:
    root = os.environ.get("RUNFILES_DIR") or os.environ.get("TEST_SRCDIR") or ""
    p = os.path.join(root, "_main", "tools/lint/kol_targets_manifest_check.py")
    if not os.path.isfile(p):
        raise SystemExit(f"runfiles miss: {p}")
    import runpy
    try:
        runpy.run_path(p, run_name="__main__")
    except SystemExit as exc:
        return int(exc.code or 0)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
