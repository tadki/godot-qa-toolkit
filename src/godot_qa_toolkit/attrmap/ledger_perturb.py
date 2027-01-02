"""SEE-1807 B06b：§SPEC-009 扰动回放核心（13 项固定锚点、恢复、差集与覆盖判定）。

与 CLI 包装分离以便秒级合成单测（不跑真引擎）：
- `PERTURBATIONS`：13 项固定扰动定义（与 issue description《真机回放清单》一致）；
  每项 `old` 锚点在基线 `anchor_file` 中必须恰好命中 1 次（第 5 项以末行作唯一插入锚点，
  末尾追加 `probe_new_key,5,probe row`，并核原文件以 `\n` 结尾且该键原本不存在；第 13 项复制
  `like_heart.tscn` 改节点名并去场景头 `uid` 写新文件，基线须不存在目标文件）。
- 每项流程：恢复基线文件与 `ledger-v1` 快照 → 跑基线全量 → 施加扰动 → 选测 → 跑扰动后全量 →
  新增变红脚本 = 扰动失败脚本集 − 基线失败脚本集 → 断言 `选测 scripts ⊇ 新增变红脚本`。
- 防假绿口径（与 Spec 第 8/12/13 项「新增变红为 0」兼容）：
  - 「空集判失败」指**全量执行证据为空集**（`tests_ran` 为 0/None 或 `executed_scripts` 为空）或
    分片出现基础设施异常（`timeout`/`launch_error`/`not_run`/`run_error`/`gate_wait_timeout`），
    判该项失败 `rc=1`；新增变红集合本身允许为空（此时差集为空且执行证据充分即覆盖通过）。
  - 有失败测试名但无法归属到脚本的条目，若为新增（基线未出现的失败测试名）导致无法确认脚本
    覆盖，则具名 fail-loud 判失败，绝不按「脚本差集小」假报通过。
"""

from __future__ import annotations

import shutil
import tempfile
import time
from pathlib import Path

from godot_qa_toolkit.attrmap import ledger_replay
from godot_qa_toolkit.gutexec import parse as gut_parse

__all__ = [
    "PERTURBATIONS",
    "apply_perturbation_text",
    "build_perturbation_contents",
    "compute_new_red_scripts",
    "evaluate_coverage",
    "restore_baseline_state",
    "run_perturbation_replay",
    "save_ledger_snapshot",
    "summarize_full_gut_output",
    "validate_anchors",
    "validate_project_root",
]

_DT_ECO = "resources/economy/DT_Economy.csv"
_LIKE_HEART = "scenes/ui/like_heart/like_heart.tscn"
_LIKE_HEART_V2 = "scenes/ui/like_heart/like_heart_v2.tscn"

_PERTURBATION_ROWS = [
    (1, "replace", _DT_ECO, _DT_ECO, "like_per_epd,10,", "like_per_epd,13,", "like_per_epd 10->13"),
    (2, "replace", _DT_ECO, _DT_ECO, "base_click_value,1.0,", "base_click_value,2.0,", "base_click_value 1.0->2.0"),
    (3, "replace", "resources/cyberdomain/DT_CyberDomain.csv", "resources/cyberdomain/DT_CyberDomain.csv",
     "cell_price_base,2,", "cell_price_base,5,", "cell_price_base 2->5"),
    (4, "replace", _DT_ECO, _DT_ECO, "key,value,note", "key,val,note", "表头 key,value,note -> key,val,note"),
    (5, "append", _DT_ECO, _DT_ECO, "base_click_value,1.0,基础点击值（现行取值原样迁入）",
     "probe_new_key,5,probe row\n", "DT_Economy.csv 末尾追加 probe_new_key 行"),
    (6, "replace", _DT_ECO, _DT_ECO, "base_click_value,1.0,", "base_click_value,-5.0,", "base_click_value 1.0->-5.0"),
    (7, "replace", "resources/hardware/DT_Hardware.csv", "resources/hardware/DT_Hardware.csv",
     ",262,", ",500,", "DT_Hardware.csv 解锁价 262->500"),
    (8, "replace", "resources/items/DT_AffixPool.csv", "resources/items/DT_AffixPool.csv",
     "lcps_pct,prefix,pct,1,3,", "lcps_pct,prefix,pct,2,3,", "DT_AffixPool.csv lcps_pct 权重 1->2"),
    (9, "replace", "resources/vendor/DT_VendorPricing.csv", "resources/vendor/DT_VendorPricing.csv",
     "2,1.25,1.5,0.15,", "2,2.0,1.5,0.15,", "DT_VendorPricing.csv 价格倍率 1.25->2.0"),
    (10, "replace", _LIKE_HEART, _LIKE_HEART, 'name="HeartIcon"', 'name="HeartIconRenamed"', "like_heart.tscn 节点 HeartIcon 改名"),
    (11, "replace", "scenes/ui/title_screen/title_screen.tscn", "scenes/ui/title_screen/title_screen.tscn",
     'text = "新游戏"', 'text = "开始新游戏"', 'title_screen.tscn text 新游戏 -> 开始新游戏'),
    (12, "replace", _LIKE_HEART, _LIKE_HEART, "Vector2(64, 64)", "Vector2(96, 96)", "like_heart.tscn 最小尺寸 64->96"),
    (13, "copy_new", _LIKE_HEART_V2, _LIKE_HEART, '[node name="LikeHeart"', '[node name="LikeHeartV2"',
     "新增 like_heart_v2.tscn（复制改节点名去 uid）"),
]

PERTURBATIONS = [
    {"index": idx, "mode": mode, "file": f_rel, "anchor_file": a_rel,
     "old": old, "new": new, "title": title}
    for (idx, mode, f_rel, a_rel, old, new, title) in _PERTURBATION_ROWS
]

# ───────────────── 基线文件与 `ledger-v1` 快照保存/恢复 ─────────────────


# ───────────────── 纯函数：守卫、锚点校验与文本变换 ─────────────────


def _d(v) -> dict:
    return v if isinstance(v, dict) else {}


def _l(v) -> list:
    return list(v) if v else []


def _s(v) -> str:
    return "" if v is None else str(v)


def _as_res(v) -> str:
    s = _s(v)
    return s if s.startswith("res://") else "res://" + s


def validate_project_root(project_root) -> Path:
    """复用 `ledger_replay` 单源 `/tmp` 隔离守卫（非 `/tmp` 或含 `.git` 等抛 `ValueError`）。"""
    return ledger_replay.validate_isolated_project_root(project_root)


def _apply_replace(base_text: str, spec: dict) -> str:
    return base_text.replace(spec["old"], spec["new"], 1)


def _apply_append(base_text: str, spec: dict) -> str:
    if not base_text.endswith("\n"):
        raise ValueError(f"perturbation {spec.get('index')} baseline lacks trailing newline")
    return base_text + spec["new"]


def _apply_copy_new(base_text: str, spec: dict) -> str:
    return _scene_copy_without_uid(base_text.replace(spec["old"], spec["new"], 1))


_MODE_FUNCS = {"replace": _apply_replace, "append": _apply_append, "copy_new": _apply_copy_new}


def apply_perturbation_text(spec: dict, base_text: str) -> str:
    """按 `spec` 把扰动施加到基线文本（纯函数；锚点非恰 1 次抛 `ValueError`）。"""
    cnt = base_text.count(spec["old"])
    if cnt != 1:
        raise ValueError(f"perturbation {spec.get('index')} anchor count {cnt} != 1 in {spec.get('anchor_file')}")
    fn = _MODE_FUNCS.get(spec.get("mode"))
    if fn is None:
        raise ValueError(f"unknown perturbation mode: {spec.get('mode')}")
    return fn(base_text, spec)


def _scene_copy_without_uid(text: str) -> str:
    lines = text.splitlines(keepends=True)
    if lines and lines[0].startswith("[gd_scene") and ' uid="' in lines[0]:
        head = lines[0]
        i = head.find(' uid="')
        j = head.find('"', i + 6)
        if j > i:
            lines[0] = head[:i] + head[j + 1:]
    return "".join(lines)


def build_perturbation_contents(spec: dict, base_texts: dict) -> dict:
    """返回本次扰动应写入 `{rel_path: text}`（不写盘，纯计算便于单测）。"""
    src = base_texts[spec["anchor_file"]]
    return {spec["file"]: apply_perturbation_text(spec, src)}


def _cnt_errors(sp: dict, txt) -> list:
    if txt is None:
        return [{"index": sp.get("index"), "reason": "anchor_file_missing", "file": sp.get("anchor_file")}]
    cnt = txt.count(sp.get("old") or "")
    return [] if cnt == 1 else [{"index": sp.get("index"), "reason": f"anchor_count_{cnt}_not_1", "file": sp.get("anchor_file")}]


def _append_errors(sp: dict, txt) -> list:
    if sp.get("mode") != "append" or txt is None:
        return []
    out = []
    if not txt.endswith("\n"):
        out.append({"index": sp.get("index"), "reason": "append_missing_trailing_newline"})
    if "probe_new_key" in txt:
        out.append({"index": sp.get("index"), "reason": "append_key_already_present"})
    return out


def _target_errors(sp: dict, target_exists: dict) -> list:
    if sp.get("mode") != "copy_new":
        return []
    f_rel = _s(sp.get("file"))
    if target_exists.get(f_rel) or target_exists.get(f_rel + ".uid"):
        return [{"index": sp.get("index"), "reason": "new_target_already_exists", "file": f_rel}]
    return []


def _one_anchor_errors(sp: dict, base_texts: dict, target_exists: dict) -> list:
    txt = base_texts.get(sp.get("anchor_file"))
    return _cnt_errors(sp, txt) + _append_errors(sp, txt) + _target_errors(sp, target_exists)


def validate_anchors(specs, base_texts: dict, target_exists: dict) -> tuple:
    """校验每项 `old` 在 `anchor_file` 中恰命中 1 次、换行/前缀前提与新增文件不存在。"""
    errors: list = []
    for sp in specs:
        errors.extend(_one_anchor_errors(_d(sp), base_texts, target_exists))
    return (not errors, errors)


# ───────────────── 纯函数：差集、覆盖判定与 `gut run` 信封归一 ─────────────────


def compute_new_red_scripts(baseline_failed, perturbed_failed) -> list:
    """新增变红脚本集合 = 扰动失败脚本集 − 基线失败脚本集（排序列表输出）。"""
    b = {_as_res(x) for x in _l(baseline_failed)}
    p = {_as_res(x) for x in _l(perturbed_failed)}
    return sorted(p - b)


def evaluate_coverage(new_red_scripts, selected_scripts) -> tuple:
    """计算覆盖明细，返回 `(covered_list, missing_list, ok)`（`选测集 ⊇ 新增变红`）。"""
    want = {_as_res(x) for x in _l(new_red_scripts)}
    have = {_as_res(x) for x in _l(selected_scripts)}
    missing = sorted(want - have)
    return sorted(want & have), missing, not missing


def _is_concrete_script(s) -> bool:
    return bool(s) and s != "*"


def _concrete_pairs(pairs) -> list:
    return [(s, n) for (s, n) in pairs if _is_concrete_script(s) and n]


def _wild_only_names(pairs, concrete_names: set) -> list:
    out = set()
    for s, n in pairs:
        if n and not _is_concrete_script(s) and n not in concrete_names:
            out.add(_s(n))
    return sorted(out)


def _cold_has_evidence(timed_out: bool, tests_ran, executed: list) -> bool:
    if timed_out:
        return False
    if not isinstance(tests_ran, int) or tests_ran <= 0:
        return False
    return bool(executed)


def summarize_full_gut_output(rc: int, output_text: str, *, timed_out: bool = False) -> dict:
    """解析单进程全量 GUT（`gut_cmdln.gd -gexit`）输出为回放判定视图（gqt 单源 `gutexec.parse`）。

    失败脚本集取运行流中具体脚本头归属的失败对（Run Summary 的 `*` 通配项在同名已有具体归属时
    去重让位，与 gqt `D2` 口径一致）；无具体脚本归属的失败名归 `unattributed_tests`。
    `has_evidence` 要求未超时、权威 `Totals` 块 `tests_ran > 0` 且运行流 `res://` 执行脚本头非空——
    基线有红 `rc!=0` 属正常测试红，不以 `rc` 颜色判通过。
    """
    text = _s(output_text)
    totals = gut_parse.parse_gut_totals(text)
    pairs = list(gut_parse.parse_failures_with_scripts(text))
    c_pairs = _concrete_pairs(pairs)
    failed_scripts = sorted({_as_res(s) for (s, _n) in c_pairs})
    concrete_names = {n for (_sname, n) in c_pairs}
    unattr = _wild_only_names(pairs, concrete_names)
    executed = sorted(gut_parse.executed_script_headers(text))
    tests_ran = totals.get("tests_ran")
    has_ev = _cold_has_evidence(timed_out, tests_ran, executed)
    infra = [{"status": "timeout", "reason": "timeout"}] if timed_out else []
    return {
        "has_evidence": has_ev, "tests_ran": tests_ran,
        "pass_count": totals.get("pass_count"), "fail_count": totals.get("fail_count"),
        "executed_scripts": executed, "executed_count": len(executed),
        "failed_scripts": failed_scripts, "unattributed_tests": unattr,
        "non_test_failure_reasons": [], "infra_errors": infra, "shard_count": 1,
        "channels": ["cold_single_process"], "totals": dict(totals),
        "rc": int(rc), "timed_out": bool(timed_out),
    }


# ───────────────── 基线文件与 `ledger-v1` 快照保存/恢复 ─────────────────


def _ledger_v1_dir(root: Path) -> Path:
    return root / ".qa-cache" / "ledger-v1"


def _copy_tree_clean(src: Path, dst: Path) -> None:
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(src, dst, symlinks=False)


def _tree_files(d: Path) -> dict:
    if not d.is_dir():
        return {}
    return {str(p.relative_to(d)): p.read_bytes() for p in sorted(d.rglob("*")) if p.is_file()}


def save_ledger_snapshot(project_root, dest_dir) -> dict:
    """把 `.qa-cache/ledger-v1` 完整复制到独立快照目录（普通文件复制，非硬链接），返回统计。"""
    src = _ledger_v1_dir(Path(project_root))
    if not src.is_dir():
        raise ValueError(f"ledger-v1 directory missing at {src}")
    dst = Path(dest_dir)
    _copy_tree_clean(src, dst)
    files = sorted(str(p.relative_to(dst)) for p in dst.rglob("*") if p.is_file())
    return {"files_count": len(files), "snapshot_dir": str(dst)}


def _write_if_diff(p: Path, data: bytes) -> None:
    if not p.exists() or p.read_bytes() != data:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)


def _unlink_if_exists(p: Path) -> None:
    if p.exists():
        p.unlink()


def _remove_one_new(root: Path, rel) -> None:
    _unlink_if_exists(root / rel)
    _unlink_if_exists(root / (str(rel) + ".uid"))


def restore_baseline_state(project_root, file_snapshots: dict, snapshot_ledger_dir,
                           remove_new_rels=()) -> dict:
    """恢复基线文件字节、移除新增文件与恢复 `ledger-v1` 快照，返回恢复校验结果。"""
    root = Path(project_root)
    for rel, data in file_snapshots.items():
        _write_if_diff(root / rel, data)
    for rel in remove_new_rels:
        _remove_one_new(root, rel)
    _copy_tree_clean(Path(snapshot_ledger_dir), _ledger_v1_dir(root))
    mismatches = _verify_restored(root, file_snapshots, remove_new_rels, Path(snapshot_ledger_dir))
    return {"ok": not mismatches, "mismatches": mismatches}


def _snap_file_bad(root: Path, rel, data: bytes) -> list:
    p = root / rel
    if not p.is_file() or p.read_bytes() != data:
        return ["file_differs:" + str(rel)]
    return []


def _removed_still_bad(root: Path, rel) -> list:
    return ["new_file_still_present:" + str(rel)] if (root / rel).exists() else []


def _ledger_tree_bad(root: Path, snap_ledger: Path) -> list:
    return ["ledger_v1_tree_differs"] if _tree_files(snap_ledger) != _tree_files(_ledger_v1_dir(root)) else []


def _verify_restored(root: Path, snaps: dict, remove_rels, snap_ledger: Path) -> list:
    bad = []
    for rel, data in snaps.items():
        bad.extend(_snap_file_bad(root, rel, data))
    for rel in remove_rels:
        bad.extend(_removed_still_bad(root, rel))
    bad.extend(_ledger_tree_bad(root, snap_ledger))
    return bad


# ───────────────── 默认 `ledger_entry` 委托（可注入假函数替换） ─────────────────


def _default_build(root: str, timeout_s):
    from godot_qa_toolkit.attrmap import ledger_entry as le

    return le.refresh_ledger(root, files=None, timeout_s=int(timeout_s), renew_budget_s=None)


def _default_select(root: str, files):
    from godot_qa_toolkit.attrmap import ledger_entry as le

    return le.select_tests(root, files)


def _default_freshness(root: str) -> dict:
    from godot_qa_toolkit.attrmap import ledger_entry as le

    return le.freshness_state(root)


# ───────────────── 回放主流程（分小步便于覆盖与保持低 cc） ─────────────────


def _apply_item_to_disk(root: Path, spec: dict, base_texts: dict) -> None:
    contents = build_perturbation_contents(spec, base_texts)
    for rel, text in contents.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")


def _new_failures_unattributed(base_run: dict, pert_run: dict) -> list:
    b_names = {_s(x) for x in _l(base_run.get("unattributed_tests"))}
    p_names = {_s(x) for x in _l(pert_run.get("unattributed_tests"))}
    return sorted(p_names - b_names)


def _run_brief(run: dict) -> dict:
    r = _d(run)
    return {
        "has_evidence": bool(r.get("has_evidence")), "rc": r.get("rc"),
        "tests_ran": r.get("tests_ran"), "pass_count": r.get("pass_count"),
        "fail_count": r.get("fail_count"), "executed_count": r.get("executed_count"),
        "shard_count": r.get("shard_count"), "channels": _l(r.get("channels")),
        "infra_errors": _l(r.get("infra_errors")),
        "unattributed_tests_count": len(_l(r.get("unattributed_tests"))),
        "non_test_failure_reasons": _l(r.get("non_test_failure_reasons")),
    }


def _item_fail_reason(p_run: dict, cov_ok: bool, unattr_new: list) -> str:
    if not p_run.get("has_evidence"):
        return "perturbed_run_no_evidence_or_infra_error"
    if not cov_ok:
        return "selected_scripts_miss_new_red_scripts"
    if unattr_new:
        return "new_failed_tests_without_script_attribution"
    return ""


def _item_baseline_run(root: Path, ctx: dict, run_full, spec: dict, t0: float) -> tuple:
    restore_baseline_state(root, ctx["file_snapshots"], ctx["ledger_snap_dir"], ctx["remove_new_rels"])
    b_run = _d(run_full(str(root)))
    item = {"index": spec["index"], "title": spec["title"], "file": spec["file"],
            "changed_files": [spec["file"]], "mode": spec["mode"]}
    if b_run.get("has_evidence"):
        return item, b_run
    item.update({"ok": False, "covered": False,
                 "failure_reason": "baseline_run_no_evidence_or_infra_error",
                 "baseline_run": _run_brief(b_run), "elapsed_s": round(time.monotonic() - t0, 3)})
    return item, None


def _clean_selected_scripts(sel: dict) -> list:
    return sorted({_as_res(s) for s in _l(sel.get("scripts")) if _s(s)})


def _item_all_ok(p_run: dict, cov_ok: bool, unattr_new: list) -> bool:
    return all((bool(p_run.get("has_evidence")), bool(cov_ok), not unattr_new))


def _item_perturbed_part(root: Path, spec: dict, ctx: dict, run_full, sel_fn, b_run: dict) -> dict:
    _apply_item_to_disk(root, spec, ctx["base_texts"])
    sel = _d(sel_fn(str(root), [spec["file"]]))
    selected = _clean_selected_scripts(sel)
    p_run = _d(run_full(str(root)))
    new_red = compute_new_red_scripts(b_run["failed_scripts"], p_run["failed_scripts"])
    covered, missing, cov_ok = evaluate_coverage(new_red, selected)
    unattr_new = _new_failures_unattributed(b_run, p_run)
    ok = _item_all_ok(p_run, cov_ok, unattr_new)
    out = {
        "baseline_failed_scripts": _l(b_run["failed_scripts"]),
        "baseline_failed_count": len(_l(b_run["failed_scripts"])),
        "perturbed_failed_scripts": _l(p_run["failed_scripts"]),
        "perturbed_failed_count": len(_l(p_run["failed_scripts"])),
        "new_red_scripts": new_red, "new_red_count": len(new_red),
        "selected_scripts": selected, "selected_count": len(selected),
        "covered_scripts": covered, "missing_scripts": missing,
        "unattributed_new_failed_tests": unattr_new,
        "covered": ok, "ok": ok, "coverage": cov_ok,
        "baseline_run": _run_brief(b_run), "perturbed_run": _run_brief(p_run),
        "sources_count": len(_d(sel.get("sources"))),
    }
    reason = _item_fail_reason(p_run, cov_ok, unattr_new)
    if reason:
        out["failure_reason"] = reason
    return out


def _run_one_item(root: Path, spec: dict, ctx: dict, run_full, sel_fn) -> dict:
    t0 = time.monotonic()
    item, b_run = _item_baseline_run(root, ctx, run_full, spec, t0)
    if b_run is not None:
        item.update(_item_perturbed_part(root, spec, ctx, run_full, sel_fn, b_run))
        item["elapsed_s"] = round(time.monotonic() - t0, 3)
    return item


def _ensure_baseline_ledger(root: str, timeout_s, bfn, ffn) -> tuple:
    fs = _d(ffn(root))
    if fs.get("present") and fs.get("fresh"):
        return False, {"action": "reused_fresh"}, None
    t0 = time.monotonic()
    try:
        outcome = _d(bfn(root, timeout_s))
    except Exception as e:  # noqa: BLE001 — 具名失败写入报告后 rc=1
        return True, None, {"failure_reason": f"ledger_build_failed:{type(e).__name__}", "error": _s(e)[:2000]}
    build_info = {
        "action": "built", "elapsed_s": round(time.monotonic() - t0, 3),
        "fresh": bool(outcome.get("fresh")), "channel": _d(outcome.get("executor")).get("channel"),
        "selected_scripts_count": len(_l(outcome.get("selected_scripts"))),
        "instrumented_files_count": len(_l(outcome.get("instrumented_files"))),
    }
    post = _d(ffn(root))
    if not post.get("fresh"):
        return True, build_info, {"failure_reason": "ledger_not_fresh_after_build"}
    return True, build_info, None


def _int_or_none(tok: str):
    try:
        return int(tok)
    except ValueError:
        return None


def _absorb_only_part(tok: str, valid_ids: set, ids: list, bad: list) -> None:
    if not tok:
        return
    v = _int_or_none(tok)
    if v is None or v not in valid_ids:
        bad.append(tok)
        return
    if v in ids:
        bad.append(tok)
        return
    ids.append(v)


def _parse_only_indices(only, specs: list) -> tuple:
    valid_ids = {s["index"] for s in specs}
    if only is None:
        return sorted(valid_ids), []
    ids, bad = [], []
    for part in str(only).split(","):
        _absorb_only_part(part.strip(), valid_ids, ids, bad)
    return sorted(ids), bad


def _existing_files_bytes(root_path: Path, rels: list) -> dict:
    out = {}
    for rel in rels:
        p = root_path / rel
        if p.is_file():
            out[rel] = p.read_bytes()
    return out


def _baseline_file_maps(root_path: Path, specs: list) -> tuple:
    rel_files = sorted({s["anchor_file"] for s in specs} | {s["file"] for s in specs})
    snaps = _existing_files_bytes(root_path, rel_files)
    texts = {rel: data.decode("utf-8") for rel, data in snaps.items()}
    exists_map = {rel: (root_path / rel).exists() for rel in rel_files}
    exists_map[_LIKE_HEART_V2 + ".uid"] = (root_path / (_LIKE_HEART_V2 + ".uid")).exists()
    return snaps, texts, exists_map


def _execute_items(root_path: Path, chosen: list, ctx: dict, run_full_fn, sfn) -> tuple:
    items = []
    snap_info = save_ledger_snapshot(root_path, Path(ctx["snap_tmp"]) / "ledger-v1")
    ctx["ledger_snap_dir"] = str(Path(ctx["snap_tmp"]) / "ledger-v1")
    for sp in chosen:
        try:
            it = _run_one_item(root_path, sp, ctx, run_full_fn, sfn)
        finally:
            restored = restore_baseline_state(
                root_path, ctx["file_snapshots"], ctx["ledger_snap_dir"], ctx["remove_new_rels"])
        it["restored_ok"] = bool(restored.get("ok"))
        if not it["restored_ok"]:
            it["ok"] = False
            it["covered"] = False
            it["failure_reason"] = "baseline_restore_failed"
        items.append(it)
    return items, snap_info


def _or_default(v, default_fn):
    return default_fn if v is None else v


def _expected_count_ok(items: list, indices: list, full_mode: bool) -> bool:
    if full_mode:
        return len(items) == len(PERTURBATIONS)
    return len(items) == len(indices)


def _totals_of_items(items: list) -> dict:
    out = {"selected_sum": 0, "new_red_sum": 0, "missing_sum": 0}
    for it in items:
        out["selected_sum"] += int(it.get("selected_count", 0))
        out["new_red_sum"] += int(it.get("new_red_count", 0))
        out["missing_sum"] += len(it.get("missing_scripts") or [])
    return out


def _ok_items_count(items: list) -> int:
    return sum(1 for it in items if it["ok"])


def _restored_all_ok(items: list) -> bool:
    return all(bool(it.get("restored_ok")) for it in items)


def _mode_label(full_mode: bool) -> str:
    return "full_13" if full_mode else "subset"


def _final_report(base: dict, items: list, indices: list, full_mode: bool,
                  snap_info: dict, built: bool, build_info: dict,
                  t_start: float) -> tuple:
    ok_items = _ok_items_count(items)
    count_ok = _expected_count_ok(items, indices, full_mode)
    restored_ok = _restored_all_ok(items)
    ok = all((count_ok, ok_items == len(items), restored_ok))
    report = dict(base)
    report.update({
        "ok": ok, "built_ledger": built, "build": build_info,
        "ledger_snapshot": snap_info, "ledger_action": build_info.get("action"),
        "mode": _mode_label(full_mode),
        "requested_indices": indices, "items_count": len(items),
        "items_ok": ok_items, "items_failed": len(items) - ok_items,
        "items": items, "totals": _totals_of_items(items),
        "total_elapsed_s": round(time.monotonic() - t_start, 3),
    })
    if not ok:
        report["failure_reason"] = "perturbation_items_failed_or_count_mismatch"
    return report, (0 if ok else 1)


def _run_stage_ledger(root_path: Path, timeout_s: int, build_fn, freshness_fn) -> tuple:
    bfn = _or_default(build_fn, _default_build)
    ffn = _or_default(freshness_fn, _default_freshness)
    return _ensure_baseline_ledger(str(root_path), timeout_s, bfn, ffn)


def _indices_valid(bad_only: list, indices: list) -> bool:
    return all((not bad_only, bool(indices)))


def _copy_new_files() -> list:
    return sorted({s["file"] for s in PERTURBATIONS if s["mode"] == "copy_new"})


def _chosen_specs(indices: list) -> list:
    by_idx = {s["index"]: s for s in PERTURBATIONS}
    return [by_idx[i] for i in indices]


def run_perturbation_replay(project_root, *, run_full_fn, select_fn=None, build_fn=None,
                           freshness_fn=None, only=None, ledger_timeout_s=5400) -> tuple:
    """执行扰动回放，返回 `(report_dict, rc)`。`run_full_fn(root)` 返回 `summarize_full_gut_output` 形 dict。

    无参默认选全部 13 项并要求 `items_count == 13`；`only`（如 `"2,10"`）仅跑指定序号子集，
    仍先做全部 13 项锚点唯一性预检。每项前后均恢复基线文件与 `ledger-v1` 快照。
    """
    root_path = validate_project_root(project_root)
    t_start = time.monotonic()
    base = {"script_name": "see1794_perturbation_replay", "project_root": str(root_path),
            "anchor_count": len(PERTURBATIONS),
            "runner_mode": "cold_single_process_gut_cmdln",
            "full_gut_command": "godot --headless --path <project_root> -s res://addons/gut/gut_cmdln.gd -gexit"}
    file_snapshots, base_texts, target_exists = _baseline_file_maps(root_path, PERTURBATIONS)
    anchor_ok, anchor_errors = validate_anchors(PERTURBATIONS, base_texts, target_exists)
    base["anchors_ok"] = anchor_ok
    if not anchor_ok:
        return {**base, "ok": False, "built_ledger": False,
                "failure_reason": "anchor_uniqueness_failed", "anchor_errors": anchor_errors}, 1

    indices, bad_only = _parse_only_indices(only, PERTURBATIONS)
    if not _indices_valid(bad_only, indices):
        return {**base, "ok": False, "built_ledger": False, "failure_reason": "invalid_only_indices",
                "bad_only": bad_only}, 2

    built, build_info, build_err = _run_stage_ledger(root_path, ledger_timeout_s, build_fn, freshness_fn)
    if build_err is not None:
        return {**base, "ok": False, "built_ledger": built, "build": build_info, **build_err}, 1

    sfn = _or_default(select_fn, _default_select)
    snap_tmp = tempfile.mkdtemp(prefix="gqt-perturb-snap-")
    ctx = {"file_snapshots": file_snapshots, "base_texts": base_texts,
           "remove_new_rels": _copy_new_files(), "snap_tmp": snap_tmp}
    try:
        items, snap_info = _execute_items(root_path, _chosen_specs(indices), ctx, run_full_fn, sfn)
    finally:
        shutil.rmtree(snap_tmp, ignore_errors=True)
    return _final_report(base, items, indices, only is None, snap_info, built, build_info, t_start)
