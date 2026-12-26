"""§SPEC-A18 结构面：bazel/kol_targets_see1819.txt 与 bazel/defs.bzl 的
KOL_TARGET_LABELS 名单一致（两份同源、双向差为空）。"""

from __future__ import annotations

import re
import sys
from pathlib import Path

from python.runfiles import runfiles


def _rloc(path: str) -> Path:
    r = runfiles.Create()
    p = r.Rlocation(path)
    if not p:
        raise SystemExit(f"rlocation miss: {path}")
    return Path(p)


def main() -> int:
    txt = _rloc("_main/bazel/kol_targets_see1819.txt").read_text(encoding="utf-8")
    from_txt = sorted(x.strip() for x in txt.splitlines()
                      if x.strip() and not x.startswith("#"))
    bzl = _rloc("_main/bazel/defs.bzl").read_text(encoding="utf-8")
    m = re.search(r"KOL_TARGET_LABELS\s*=\s*\[(.*?)\]", bzl, re.S)
    if not m:
        print("KOL_TARGET_LABELS not found in defs.bzl")
        return 1
    from_bzl = sorted(re.findall(r'"([^"]+)"', m.group(1)))
    if from_txt != from_bzl:
        print("MISMATCH")
        print(" txt-only:", sorted(set(from_txt) - set(from_bzl)))
        print(" bzl-only:", sorted(set(from_bzl) - set(from_txt)))
        return 1
    print(f"kol_targets: {len(from_txt)} entries PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
