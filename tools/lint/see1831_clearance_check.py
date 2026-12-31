#!/usr/bin/env python3
"""SEE-1831 §SPEC-008 起点清零核对脚本（只读、零子进程）。

用法：`python3 tools/lint/see1831_clearance_check.py [--frozen 清零快照.json]`

- 用 lint_rules_see1831.clearance_predicate 在当前树上逐键判「在清零范围内」；
- 输出在清零范围内的现存键与处数（第④批改写逐批缩减到此 0 即清零完成）；
- `--frozen` 提供冻结键清单快照时，与当前在范围内集合做差集对照（审计参照）。
退出码恒 0（核对脚本本身是报告器；「清零完成」由第④批收官判据判）。
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from tests.unit.lint_rules_see1773 import src_files  # noqa: E402
from tests.unit.lint_rules_see1773_seam import tests_files  # noqa: E402
from tests.unit import lint_parse_cache as CACHE  # noqa: E402
from tests.unit.lint_rules_see1831 import (  # noqa: E402
    _src_import_binds, _src_top_defs, clearance_predicate, load_patch_baseline,
    origin_definition_names, bearer_modules)


def main(argv):
    frozen_path = None
    if "--frozen" in argv:
        frozen_path = argv[argv.index("--frozen") + 1]
    files_s = src_files()
    texts = {rel: CACHE.tree_text(tree) or "" for rel, tree in files_s}
    origin_names = origin_definition_names(texts)
    files_t = tests_files()
    bearers = bearer_modules(files_t, origin_names)
    src_defs = _src_top_defs(texts)
    src_imports = _src_import_binds(texts)

    baseline = load_patch_baseline()
    in_scope = {}
    for k, n in sorted(baseline.items()):
        tier, test_rel, src_mod, sym = k
        if clearance_predicate(tier, src_mod, sym, origin_names, bearers,
                               src_defs):
            in_scope[k] = n
    print(f"清零范围现存键: {len(in_scope)}（处数 {sum(in_scope.values())}）")
    for k in sorted(in_scope):
        print(f"  {k}: {in_scope[k]}")
    if frozen_path:
        frozen = set(json.loads(open(frozen_path, encoding="utf-8").read()))
        cur = set(in_scope)
        for k in sorted(frozen - cur):
            print(f"  [已清] {k}")
        for k in sorted(cur - frozen):
            print(f"  [新增（不在清零范围的键不应入冻结清单）] {k}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
