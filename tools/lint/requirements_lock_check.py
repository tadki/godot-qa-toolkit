"""§SPEC-A7 过期二：requirements.in ↔ requirements_lock.txt 一致性。

判据：requirements.in 每条 `name[extras]==ver` 在锁里存在同版本条目、
锁内核全部带 `--hash=sha256:`、锁包集合与 requirements.in 包集合一致
（锁即 CI 实装清单的 fully-pinned 形态，无额外解析）。不一致 → rc=1。
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

from python.runfiles import runfiles

_RX = re.compile(r"^([A-Za-z0-9_.\-]+)(\[[^\]]+\])?==([^\s]+)$")


def _rloc(path: str) -> Path:
    r = runfiles.Create()
    p = r.Rlocation(path)
    if not p:
        raise SystemExit(f"rlocation miss: {path}")
    return Path(p)


def _parse_in(text: str) -> "dict[str, str]":
    out = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        m = _RX.match(line)
        if not m:
            raise ValueError(f"requirements.in bad line: {raw!r}")
        out[m.group(1).lower()] = m.group(3)
    return out


def _parse_lock(text: str):
    pins = {}
    hashed = set()
    cur = None
    for raw in text.splitlines():
        line = raw.rstrip()
        if not line or line.lstrip().startswith("#"):
            continue
        if line.lstrip().startswith("--hash"):
            if cur and line.startswith("    --hash=sha256:"):
                hashed.add(cur)
            continue
        m = _RX.match(line.rstrip(" \\"))
        if m:
            cur = m.group(1).lower()
            pins[cur] = m.group(3)
    return pins, hashed


def main() -> int:
    src = _rloc("_main/requirements.in").read_text(encoding="utf-8")
    lock = _rloc("_main/requirements_lock.txt").read_text(encoding="utf-8")
    want = _parse_in(src)
    pins, hashed = _parse_lock(lock)
    errors = []
    for name, ver in sorted(want.items()):
        if name not in pins:
            errors.append(f"MISSING_IN_LOCK {name}=={ver}")
        elif pins[name] != ver:
            errors.append(
                f"VERSION_DRIFT {name}: .in={ver} lock={pins[name]}")
        elif name not in hashed:
            errors.append(f"UNHASHED {name}=={ver}")
    extra = sorted(set(pins) - set(want))
    if extra:
        errors.append(f"LOCK_ONLY_PACKAGES {extra}")
    for e in errors:
        print(e)
    print(f"requirements: .in={len(want)} lock={len(pins)} "
          f"{'PASS' if not errors else 'FAIL'}")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
