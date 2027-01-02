"""SEE-1807 D18：统一账本公开接口门面（`<域>_entry.py` 运行时委托）。

所有公开入口只做函数体内惰性导入定义模块、调用时读取模块当前属性再调用的
薄委托（保测试在定义模块公开函数上的 `monkeypatch.setattr` 补丁缝），不导入
旧三门面（`map_contract`/`map_status`/`map_read`）与 `verdict_source`，不持有
模块级缓存/可变状态，不直接做文件 IO、不做旧图投影。状态组装单源在
`ledger_gate.ledger_status_dict`；`select_and_renew` 用门面内 `select_tests`
与 `refresh_ledger` 薄组合。
"""

from __future__ import annotations

__all__ = [
    "execution_evidence",
    "file_identities_of",
    "file_probe_coverage",
    "file_probe_coverage_batch",
    "freshness_state",
    "ledger_fingerprint",
    "gherkin_face_for",
    "instrumentable_lines_of",
    "line_to_features",
    "record_query",
    "refresh_ledger",
    "select_and_renew",
    "select_face_covered_lines",
    "select_face_covered_lines_from_pack",
    "select_tests",
    "target_selection_facts",
    "tests_face_snapshot",
    "target_universe",
    "tests_for_target",
    "verdict_baseline_snapshots",
    "verdict_facts",
]


def freshness_state(project_root, files=None, *, provider=None, sha_cache=None) -> dict:
    """统一新鲜度只读查询（薄委托 `ledger_gate.ledger_status_dict` 组装单源）。"""
    from godot_qa_toolkit.attrmap import ledger_gate

    return ledger_gate.ledger_status_dict(project_root, files, provider, sha_cache)


def line_to_features(project_root, rel, line) -> dict:
    """按行查覆盖它的测试与 feature（薄委托 `ledger_query.line_to_features`）。"""
    from godot_qa_toolkit.attrmap import ledger_query

    return ledger_query.line_to_features(project_root, rel, line)


def select_tests(project_root, changed_files=None, *,
                 include_declared=True, include_static=True,
                 env_subkey_provider=None) -> dict:
    """按变更选测（薄委托唯一选测单源 `ledger_select.select_tests`）。"""
    from godot_qa_toolkit.attrmap import ledger_select

    return ledger_select.select_tests(
        project_root, changed_files, include_declared=include_declared,
        include_static=include_static, env_subkey_provider=env_subkey_provider)


def file_probe_coverage(project_root, rel, *, tests_glob=None, scripts=None) -> dict:
    """单文件 GUT 探针实测行覆盖（薄委托 `ledger_query.file_probe_coverage`）。"""
    from godot_qa_toolkit.attrmap import ledger_query

    return ledger_query.file_probe_coverage(
        project_root, rel, tests_glob=tests_glob, scripts=scripts)


def file_probe_coverage_batch(project_root, rels, *, tests_glob=None,
                              scripts=None, heads=None, records=None) -> dict:
    """多文件批量 GUT 探针覆盖（B07a 批量查询能力；薄委托
    `ledger_query.file_probe_coverage_batch` 单源）。逐 rel 返回与
    `file_probe_coverage` 同 13 键包（另披露 `target_sha256`/`gherkin_lines`
    两个批量专用键）；`heads`/`records` 可传外部装载结果复用。"""
    from godot_qa_toolkit.attrmap import ledger_query

    return ledger_query.file_probe_coverage_batch(
        project_root, rels, tests_glob=tests_glob, scripts=scripts,
        heads=heads, records=records)


def select_face_covered_lines(project_root, rel, *, tests_glob=None,
                              scripts=None) -> dict:
    """按选面求覆盖行（B07b 三消费入口共用单源；薄委托
    `ledger_query.select_face_covered_lines`）。返回 `{"scripts",
    "covered_lines", "instrumentable_lines", "empty_face"}`——`empty_face`
    为给了 `tests_glob` 且候选过滤后为空，消费方按各自域语义处置。"""
    from godot_qa_toolkit.attrmap import ledger_query

    return ledger_query.select_face_covered_lines(
        project_root, rel, tests_glob=tests_glob, scripts=scripts)


def select_face_covered_lines_from_pack(pack, *, tests_glob=None,
                                        scripts=None) -> dict:
    """按选面求覆盖行——纯推导层（薄委托
    `ledger_query.select_face_covered_lines_from_pack`）：直接吃已装载
    覆盖包（`file_probe_coverage(_batch)` 系列包）零二次装载，热路径
    消费方与单文件接口共用同一实体。返回形状与
    `select_face_covered_lines` 一致。"""
    from godot_qa_toolkit.attrmap import ledger_query

    return ledger_query.select_face_covered_lines_from_pack(
        pack, tests_glob=tests_glob, scripts=scripts)


def target_selection_facts(project_root, rel) -> dict:
    """单目标选面事实包（B08-1 查询单源；薄委托
    `ledger_facts.target_selection_facts`）：一次装载同时给出统一新鲜
    状态（R+M+T 恰一次）与该 rel 探针覆盖包/宇宙在场/文件绑定/GUT 函数
    面——mutation 选面三入口共用，目标内零二次装载。"""
    from godot_qa_toolkit.attrmap import ledger_facts

    return ledger_facts.target_selection_facts(project_root, rel)


def tests_for_target(project_root, rel) -> "tuple[list[str], list[str]]":
    """目标 → (test scripts, ambiguous)（B08-3a 新增；薄委托
    `ledger_facts.tests_for_target`）：行事实候选 basename 经盘上注册表
    展开，缺失跳过、多路径歧义。"""
    from godot_qa_toolkit.attrmap import ledger_facts

    return ledger_facts.tests_for_target(project_root, rel)


def tests_face_snapshot(project_root) -> dict:
    """续新前 tests_face 足迹（B08-3a 新增；薄委托
    `ledger_facts.tests_face_snapshot`）：face-events 对账单源，无账本
    `{}`。只读零写盘。"""
    from godot_qa_toolkit.attrmap import ledger_facts

    return ledger_facts.tests_face_snapshot(project_root)


def ledger_fingerprint(project_root) -> str:
    """账本绑定指纹（B07b 派生缓存绑定单源；薄委托
    `ledger_query.ledger_fingerprint`）：账本读门组装单源结果的排序稳定
    sha256——任一记录/目标/环境漂移即变，派生缓存读回时比对，不匹配即
    按未命中回退（宁 miss 不假过滤）。"""
    from godot_qa_toolkit.attrmap import ledger_query

    return ledger_query.ledger_fingerprint(project_root)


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


def refresh_ledger(project_root, files=None, timeout_s=None, renew_budget_s=None, *,
                   shard_width=None, gherkin_shards=None) -> dict:
    """账本原生续新闭环入口（薄委托 `ledger_cycle.refresh_cycle`，`MapContractError`
    族原样上抛不救场）。`timeout_s`/`renew_budget_s` 默认 None（不设默认上限，显式传入才生效）。"""
    from godot_qa_toolkit.attrmap import ledger_cycle

    return ledger_cycle.refresh_cycle(
        project_root, files, timeout_s, renew_budget_s=renew_budget_s,
        shard_width=shard_width, gherkin_shards=gherkin_shards)


def select_and_renew(project_root, changed_files, *, timeout_s=600,
                     renew_budget_s=None) -> dict:
    """一次选测驱动的续新闭环薄委托（`ledger_cycle.select_and_renew_cycle`，
    返回 `{"selection", "refresh"}`）。"""
    from godot_qa_toolkit.attrmap import ledger_cycle

    return ledger_cycle.select_and_renew_cycle(
        project_root, changed_files, timeout_s=timeout_s, renew_budget_s=renew_budget_s)
