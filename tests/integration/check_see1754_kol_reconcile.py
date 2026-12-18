#!/usr/bin/env python3
"""§SPEC-030 H1：KOL `res://tests/unit/` 零引擎对账。

独立按 GUT 语义（根 `.gutconfig.json` 的 include_subdirs/prefix/tests.exclude）
重枚举 `res://tests/unit/`，与产品 `selection_scripts_for_gate`（经
`_enumerable_dir_scripts` → `collect_test_scripts`）逐集合对账：

- missing = extra = 0（两个枚举集合一致）；
- 目录形态与显式完整清单的 face digest 同键；
- 附两侧计数与差异明细（应全空）。

用法：python3 tests/integration/check_see1754_kol_reconcile.py <KOL 项目根>
退出码：0 = 一致；1 = 有差异。零引擎、只读。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from godot_qa_toolkit.mutation import planner  # noqa: E402


def gut_semantics_scripts(root: Path, face_dir: str) -> list:
    """独立实现 GUT 的目录收集语义（不从 gqt 产品枚举路径取数）。"""
    cfg_path = root / ".gutconfig.json"
    data: dict = {}
    if cfg_path.is_file():
        try:
            loaded = json.loads(cfg_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = loaded
        except (ValueError, OSError):
            data = {}
    prefix = str(data.get("prefix") or "test_")
    include_subdirs = bool(data.get("include_subdirs"))
    exclude = [str(x) for x in
               ((data.get("tests") or {}).get("exclude") or [])]
    base = root / face_dir[len("res://"):]
    it = (base.rglob("*.gd") if include_subdirs else base.glob("*.gd"))
    found = []
    for path in it:
        if not path.is_file():
            continue
        rel = path.relative_to(root).as_posix()
        res = "res://" + rel
        if any(res == x or rel == x[len("res://"):] for x in exclude
               if x.startswith("res://")):
            continue
        if path.name.startswith(prefix):
            found.append(res)
    return sorted(found)


def main(argv: list) -> int:
    root = Path(argv[1]).resolve() if len(argv) > 1 else None
    if root is None or not (root / "project.godot").is_file():
        print("usage: check_see1754_kol_reconcile.py <KOL 项目根>",
              file=sys.stderr)
        return 2
    face_dir = "res://tests/unit/"
    product = planner.selection_scripts_for_gate(str(root), face_dir, None)
    independent = gut_semantics_scripts(root, face_dir)
    ps, ins = set(product), set(independent)
    missing = sorted(ins - ps)   # GUT 语义里有、产品枚举漏掉
    extra = sorted(ps - ins)     # 产品枚举有、GUT 语义里没有
    digest_dir = planner.store_face_digest(face_dir, None,
                                           project_root=str(root))
    digest_explicit = planner.store_face_digest(None, independent)
    print(json.dumps({
        "face_dir": face_dir,
        "product_count": len(product),
        "independent_gut_semantics_count": len(independent),
        "missing": missing,
        "extra": extra,
        "missing_count": len(missing),
        "extra_count": len(extra),
        "digest_dir_equals_explicit": (digest_dir is not None
                                       and digest_dir == digest_explicit),
        "digest_dir": digest_dir,
    }, ensure_ascii=False, indent=1))
    ok = (not missing and not extra
          and digest_dir is not None and digest_dir == digest_explicit)
    print("RECONCILE_VERDICT:", "passed" if ok else "failed",
          file=sys.stderr)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
