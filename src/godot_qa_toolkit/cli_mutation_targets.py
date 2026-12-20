"""SEE-1772 §SPEC-007 I12：mutation 目标推导（薄包装层）。

实现已下沉至 ``mutation.target_derivation``（公开名）；本模块保留旧
私有名别名供 cli.py 再导出链与既有测试 patch 点继续生效。"""

from __future__ import annotations

from .mutation.target_derivation import (
    FILE_LINES_RE as _FILE_LINES_RE,
    MutationTargetsUnavailable,
    dry_run_no_targets_plan as _dry_run_no_targets_plan,
    git_diff_changed_names as _git_diff_changed_names,
    git_diff_targets as _git_diff_targets,
    mutation_target_hint as _mutation_target_hint,
    normalize_mutation_targets as _normalize_mutation_targets,
    scope_universe_or_fail as _scope_universe_or_fail,
)
