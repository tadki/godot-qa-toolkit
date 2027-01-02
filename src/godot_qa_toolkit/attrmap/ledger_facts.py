"""SEE-1840 B08-1：单目标选面事实包查询单源（自 ledger_query 物理迁出，
保持该文件 L3 <800；实体计算仍全仓仅此一处，`ledger_entry` 门面薄委托
本模块）。"""

from __future__ import annotations

from pathlib import Path

from godot_qa_toolkit.attrmap import ledger_store as ls


def tests_face_snapshot(project_root) -> dict:
    """续新前 tests_face 足迹（B08-3a：face-events 对账单源；薄读
    `heads.meta.tests_face`）。无账本/缺键 `{}`。只读零写盘。"""
    heads = ls.read_heads(project_root)
    meta = (heads or {}).get("meta") or {}
    tf = meta.get("tests_face")
    return dict(tf) if isinstance(tf, dict) else {}


def tests_for_target(project_root, rel) -> "tuple[list[str], list[str]]":
    """目标 → (test scripts, ambiguous)（B08-3a：`MapView.tests_for` 与
    旧图 `tests_for_target` 同一中介语义的账本单源）。

    事实包（`target_selection_facts`）行事实候选（line_scripts ∪
    script_rows）取 basename，经盘上 tests 树注册表（`verdict_facts`
    的 `scripts_by_name`，与旧 `_test_scripts_by_name` 同一口径）展开：
    缺失名跳过、多路径记歧义，不猜。只读零写盘。"""
    facts = target_selection_facts(project_root, rel)
    pack = facts.get("pack") or {}
    candidates = ({s for ss in (pack.get("line_scripts") or {}).values()
                   for s in ss}
                  | set(pack.get("script_rows") or {}))
    names = {Path(s.partition("::")[0]).name for s in candidates}
    from godot_qa_toolkit.attrmap.ledger_entry import verdict_facts

    by_name = verdict_facts(project_root).get("scripts_by_name") or {}
    scripts: "list[str]" = []
    ambiguous: "list[str]" = []
    for name in sorted(names):
        paths = by_name.get(name)
        if not paths:
            continue
        if len(paths) > 1:
            ambiguous.append(name)
        scripts.extend(paths)
    return scripts, ambiguous


def target_selection_facts(project_root, rel) -> dict:
    """单目标选面事实包（SEE-1840 B08-1 查询单源）：一次装载（heads +
    当前指针记录）同时给出统一新鲜状态（R+M+T，全量评估恰一次）与该
    rel 的探针覆盖包、宇宙在场、文件绑定与 GUT 测试身份的函数面——
    `truth_select` 文件级/行级/函数级选面共用，目标内零二次装载（显式
    返回给各解析层复用，无模块级缓存）。

    返回 `{present, fresh, mismatches, pack, in_universe,
    file_sha256_bound, test_functions}`；无账本 `present=False`、pack 为
    None。`file_sha256_bound` = 注册层绑定（heads.meta.file_sha256[rel]）
    与当前盘上 sha 一致（任一漂移即 False——宁严不宽）。`test_functions`
    = 当前 GUT 臂 test 车道探针记录（行事实覆盖该 rel）的
    `{identity: 排序函数面}`。只读零写盘。"""
    from godot_qa_toolkit.attrmap import ledger_gate
    from godot_qa_toolkit.attrmap import ledger_query as lq
    from godot_qa_toolkit.attrmap import ledger_key as lk
    from godot_qa_toolkit.digest import sha256_file

    root = str(Path(project_root).resolve())
    heads = ls.read_heads(root)
    if heads is None:
        return {"present": False, "fresh": False, "mismatches": [],
                "pack": None, "in_universe": False,
                "file_sha256_bound": False, "test_functions": {}}
    rel_n = lq._normalize_rel_arg(root, rel)
    records = lk.load_ledger_records(root, heads)
    state = ledger_gate.records_state(root, heads=heads, records=records)
    pack = lq.file_probe_coverage_batch(root, [rel_n], heads=heads,
                                        records=records)[rel_n]
    universe = {str(r).removeprefix("res://")
                for r in lq._seq(heads, "target_files")}
    test_functions: dict = {}
    for rec in records:
        if rel_n not in lq._of(rec, "lines"):
            continue
        if (rec.get("lane") == ls.LANE_TEST
                and rec.get("arm") == ls.ARM_GUT
                and rec.get("source") == ls.PROBE_SOURCE):
            test_functions[str(rec.get("identity"))] = sorted(
                set(rec.get("functions") or ()))
    # file_sha256_bound：注册层绑定（heads.meta.file_sha256[rel] 与当前
    # 盘上 sha 一致——与旧图 doc.file_sha256 同概念；零引用文件同样经
    # 注册绑定，T 差集漂移在 R+M+T 内具名）。
    meta_sha = ((lq._of(heads, "meta") or {}).get("file_sha256")
                or {}).get(rel_n)
    try:
        disk_sha = sha256_file(Path(root) / rel_n)
    except OSError:
        disk_sha = None
    bound = isinstance(meta_sha, str) and bool(meta_sha) \
        and disk_sha is not None and meta_sha == disk_sha
    return {"present": True, "fresh": bool(state["fresh"]),
            "mismatches": list(state["mismatches"]), "pack": pack,
            "in_universe": rel_n in universe,
            "file_sha256_bound": bool(bound),
            "test_functions": test_functions}
