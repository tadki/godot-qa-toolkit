"""SEE-1807 D18：统一账本公开接口门面（`<域>_entry.py` 运行时委托）。

所有公开入口只做函数体内惰性导入定义模块、调用时读取模块当前属性再调用的
薄委托（保测试在定义模块公开函数上的 `monkeypatch.setattr` 补丁缝），不导入
旧三门面（`map_contract`/`map_status`/`map_read`）与 `verdict_source`，不持有
模块级缓存/可变状态，不直接做文件 IO、不做旧图投影。
`freshness_state` 调 `ledger_gate.records_state`/`rerun_plan` 单源组装 §2 状态键；
`select_and_renew` 用门面内 `select_tests` 与 `refresh_ledger` 薄组合。
"""

from __future__ import annotations

__all__ = [
    "execution_evidence",
    "file_identities_of",
    "file_probe_coverage",
    "freshness_state",
    "gherkin_face_for",
    "instrumentable_lines_of",
    "line_to_features",
    "record_query",
    "refresh_ledger",
    "select_and_renew",
    "select_tests",
    "target_universe",
    "verdict_baseline_snapshots",
    "verdict_facts",
]


def _lst(value) -> list:
    return list(value) if value is not None else []


def _empty_targets() -> dict:
    return {"added": [], "removed": [], "recheck": []}


def _targets_or_empty(targets) -> dict:
    return dict(targets) if isinstance(targets, dict) else _empty_targets()


def _factor_text(m: dict) -> str:
    tail = m.get("file")
    if tail is None:
        tail = m.get("field")
    if tail is None:
        tail = m.get("kind")
    return f"ledger_record:{m.get('identity')}:{m.get('reason')}:{tail}"


def _last_cost(heads: dict) -> "float | str":
    inc = (heads.get("meta") or {}).get("increment") or {}
    parts = (inc.get("arm_exec_s"), inc.get("gherkin_leg_exec_s"))
    vals = [v for v in parts if isinstance(v, (int, float))]
    if not vals:
        return "unknown"
    return round(sum(vals), 3)


def _missing_freshness() -> dict:
    return {
        "present": False, "fresh": False, "factors": [],
        "would_refresh": "create", "scope": [], "reason": "ledger_missing",
        "last_cost": "unknown", "mismatches": [], "stale_records": [],
        "missing": [], "targets": _empty_targets(),
    }


def _plan_brief(fresh: bool, plan) -> tuple:
    if fresh:
        return None, None
    would = plan.would_refresh if plan.would_refresh is not None else "increment"
    reason = plan.reason if plan.reason is not None else "ledger_records_stale"
    return would, reason


def _assemble_freshness(heads: dict, state: dict, plan) -> dict:
    fresh = bool(state.get("fresh"))
    mismatches = _lst(state.get("mismatches"))
    factors = [_factor_text(m) for m in mismatches]
    would, reason = _plan_brief(fresh, plan)
    return {
        "present": True, "fresh": fresh, "factors": factors,
        "would_refresh": would,
        "scope": sorted({f.split(":", 1)[0] for f in factors}),
        "reason": reason, "last_cost": _last_cost(heads),
        "mismatches": mismatches,
        "stale_records": _lst(state.get("stale_records")),
        "missing": _lst(state.get("missing")),
        "targets": _targets_or_empty(state.get("targets")),
    }


def freshness_state(project_root, files=None, *, provider=None, sha_cache=None) -> dict:
    """统一新鲜度只读查询：无账本 `present=False/fresh=False/would_refresh=create`；
    有账本新鲜度与失配严格取自 `ledger_gate.records_state`，动作与原因取自
    `rerun_plan`。`view` 可选键在 `MapView` 账本支撑切换（B08）后附带。"""
    from godot_qa_toolkit.attrmap import ledger_gate

    heads, records = ledger_gate.load_inputs(project_root)
    state = ledger_gate.records_state(
        project_root, provider=provider, sha_cache=sha_cache,
        heads=heads, records=records)
    if heads is None:
        return _missing_freshness()
    plan = ledger_gate.rerun_plan(
        project_root, state=state, provider=provider,
        sha_cache=sha_cache, heads=heads, records=records)
    return _assemble_freshness(heads, state, plan)


def line_to_features(project_root, rel, line) -> dict:
    """按行查覆盖它的测试与 feature（薄委托 `ledger_query.line_to_features`）。"""
    from godot_qa_toolkit.attrmap import ledger_query

    return ledger_query.line_to_features(project_root, rel, line)


def select_tests(project_root, changed_files=None, *,
                 include_declared=True, include_static=True,
                 env_subkey_provider=None) -> dict:
    """按变更选测（B01 薄委托 `ledger_query.select_tests`，B03 切统一选测单源）。"""
    from godot_qa_toolkit.attrmap import ledger_query

    return ledger_query.select_tests(
        project_root, changed_files, include_declared=include_declared,
        include_static=include_static, env_subkey_provider=env_subkey_provider)


def file_probe_coverage(project_root, rel, *, tests_glob=None, scripts=None) -> dict:
    """单文件 GUT 探针实测行覆盖（薄委托 `ledger_query.file_probe_coverage`）。"""
    from godot_qa_toolkit.attrmap import ledger_query

    return ledger_query.file_probe_coverage(
        project_root, rel, tests_glob=tests_glob, scripts=scripts)


def verdict_facts(project_root, *, tests_glob=None) -> dict:
    """GUT 判定事实与账本新鲜度（薄委托 `ledger_query.verdict_facts`）。"""
    from godot_qa_toolkit.attrmap import ledger_query

    return ledger_query.verdict_facts(project_root, tests_glob=tests_glob)


def verdict_baseline_snapshots(files, project_root, tests_glob=None,
                               select_mode="full") -> "tuple[dict, dict]":
    """由账本 verdict 合成判定基线快照（薄委托 `ledger_query`；不新鲜抛
    `BaselineSourceError`）。"""
    from godot_qa_toolkit.attrmap import ledger_query

    return ledger_query.verdict_baseline_snapshots(
        files, project_root, tests_glob, select_mode)


def record_query(project_root, identity=None, *, file_rel=None) -> dict:
    """按 identity 或覆盖文件查询当前指针记录元数据与行表。"""
    from godot_qa_toolkit.attrmap import ledger_query

    return ledger_query.record_query(project_root, identity, file_rel=file_rel)


def file_identities_of(project_root) -> dict:
    """`heads.file_identities` 拷贝（无账本返回 `{}`）。"""
    from godot_qa_toolkit.attrmap import ledger_query

    return ledger_query.file_identities_of(project_root)


def target_universe(project_root) -> "list[str]":
    """`heads.target_files` 排序仓相对路径表（无账本返回 `[]`）。"""
    from godot_qa_toolkit.attrmap import ledger_query

    return ledger_query.target_universe(project_root)


def instrumentable_lines_of(project_root, rel) -> "list[int]":
    """指定文件可插桩行号排序表（无账本/未登记返回 `[]`）。"""
    from godot_qa_toolkit.attrmap import ledger_query

    return ledger_query.instrumentable_lines_of(project_root, rel)


def execution_evidence(project_root) -> dict:
    """臂执行证据（源 `heads.meta.arms_state`，薄委托 `ledger_query`）。"""
    from godot_qa_toolkit.attrmap import ledger_query

    return ledger_query.execution_evidence(project_root)


def gherkin_face_for(project_root, rel) -> "dict | None":
    """目标文件 Gherkin 命中披露（同 `gherkin_disclosure` 形状，薄委托）。"""
    from godot_qa_toolkit.attrmap import ledger_query

    return ledger_query.gherkin_face_for(project_root, rel)


def refresh_ledger(project_root, files=None, timeout_s=600, renew_budget_s=None, *,
                   shard_width=None, gherkin_shards=None) -> dict:
    """账本续新写回触发（薄委托 `ledger_renew.refresh_ledger_round`，`MapContractError`
    族原样上抛不救场）。"""
    from godot_qa_toolkit.attrmap import ledger_renew

    width = 6 if shard_width is None else shard_width
    gh_width = 4 if gherkin_shards is None else gherkin_shards
    file_list = [] if files is None else list(files)
    return ledger_renew.refresh_ledger_round(
        project_root, file_list, timeout_s,
        renew_budget_s=renew_budget_s, shard_width=width,
        gherkin_shards=gh_width)


def select_and_renew(project_root, changed_files, *, timeout_s=600,
                     renew_budget_s=None) -> dict:
    """选测与续新薄组合：返回 `{"selection": ..., "refresh": ...}`（复用门面内
    `select_tests` 与 `refresh_ledger`，失败不吞）。"""
    selection = select_tests(project_root, changed_files)
    refresh = refresh_ledger(project_root, files=changed_files,
                             timeout_s=timeout_s, renew_budget_s=renew_budget_s)
    return {"selection": selection, "refresh": refresh}
