#!/usr/bin/env python3
"""SEE-1807 §SPEC-039：KOL 种子复制件选测缓存真机验证（B06d-2）。

用法：
    PYTHONPATH="$PWD/src" python3 tests/integration/check_see1794_select_cache.py \
        --project-root <KOL 种子复制件（/tmp 下普通非硬链复制、无 .git）>

检查项：
1. 守卫与负控：拒绝种子本体路径、含硬链接副本、符号链接逃逸、非 /tmp 路径
   （负控自测覆盖拒绝分支）；全程不建账（复制件 heads 已存在即满足）。
2. A/B 等价：对不少于 12 个有覆盖的生产文件逐个比较「默认路径（不复用、含
   全库 expired_unfilled）」与「复用上下文并省略 expired_unfilled」的
   `scripts` 与 `sources` 逐项相等；账本含相应记录时另各取一个 CSV 文件、
   一个 feature 文件与一个场景（.tscn）文件做同样比较（无场景覆盖记录时
   如实标注「无场景样本」）。
3. 回放：真图回放原入口（不建账）rc=0 且零漏选，全量回放总墙钟不超过
   600 秒并如实记录。
4. 回放中途改动一个有覆盖的生产文件后再选测（同一上下文），结果与不复用
   路径逐项相等（失效自动重建判别）。
5. 种子本体 heads.json sha256 前后一致。

退出码：`0` 全部通过；`1` 判据失败（stdout 输出完整 JSON 报告）；`2` 参数或
路径守卫拒绝。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import time

SEED_PATH = Path("/tmp/see1807-kol-ledger-seed").resolve()
SEED_HEADS_SHA256 = "10d8f5960a5412d29a9385c44f56027480c78502801978134d0a5a8c1dc68939"
SCRIPT_NAME = "see1794_select_cache"
MIN_AB_FILES = 12  # pin: implementation-behavior: MIN_AB_FILES 选测 A/B 对照最少文件数阈值 12


def _fail(report: dict, stage: str, msg: str) -> int:
    report["ok"] = False
    report.setdefault("errors", []).append({"stage": stage, "detail": msg})
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 1


def _guard_reject(report: dict, code: str, detail: str) -> int:
    report["reason_code"] = code
    report["detail"] = detail
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 2


def _seed_heads_sha() -> str:
    p = SEED_PATH / ".qa-cache" / "ledger-v1" / "heads.json"
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else "absent"


def _reject_reason(project_root: Path) -> str | None:
    rp = project_root.resolve()
    if not str(rp).startswith("/tmp/"):
        return "not under /tmp"
    if rp == SEED_PATH or SEED_PATH in rp.parents:
        return "inside seed"
    if (rp / ".git").exists():
        return "copy must not contain .git"
    if not (rp / "project.godot").is_file():
        return "missing project.godot"
    return None


def _hardlinked(root: Path) -> list:
    return [str(p.relative_to(root)) for p in sorted(root.rglob("*"))
            if p.is_file() and os.stat(p).st_nlink != 1]


def _symlink_escapes(root: Path) -> list:
    out = []
    root_res = str(root.resolve())
    for path in sorted(root.rglob("*")):
        if path.is_symlink():
            target = path.resolve()
            if str(target) != root_res and not str(target).startswith(root_res + os.sep):
                out.append(f"{path.relative_to(root)} -> {target}")
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--project-root", required=True)
    args = ap.parse_args()
    report: dict = {"script": SCRIPT_NAME, "ok": False,
                    "project_root": args.project_root,
                    "seed_heads_sha256_before": _seed_heads_sha()}
    if _seed_heads_sha() != SEED_HEADS_SHA256:
        return _fail(report, "guard", "seed fingerprint mismatch before run")
    root_arg = Path(args.project_root)
    reason = _reject_reason(root_arg)
    if reason:
        return _guard_reject(report, reason, "path guard rejected")
    hl = _hardlinked(root_arg)
    if hl:
        return _guard_reject(report, "hardlinked_copy",
                             f"copy contains hardlinked files: {hl[:5]}")
    se = _symlink_escapes(root_arg)
    if se:
        return _guard_reject(report, "symlink_escape",
                             f"symlinks escape copy: {se[:5]}")
    root = str(root_arg)
    report["guards"] = "ok"
    if _negative_controls(root_arg):
        return _fail(report, "negative_controls", "guard negative controls failed")
    report["negative_controls"] = "ok"

    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
    from godot_qa_toolkit.attrmap import ledger_cache as lc
    from godot_qa_toolkit.attrmap import ledger_entry as le
    from godot_qa_toolkit.attrmap import ledger_select as lsel
    from godot_qa_toolkit.attrmap import ledger_replay as lr

    # ── A/B 等价（≥12 个有覆盖生产文件） ──
    from godot_qa_toolkit.attrmap import ledger_store as ls

    cover: dict = {}
    for rec in ls.current_records(root):
        rel = str(rec.get("script") or "").removeprefix("res://")
        if rel.endswith(".gd"):
            for prod_rel, hits in (rec.get("lines") or {}).items():
                if hits:
                    cover.setdefault(str(prod_rel), 0)
                    cover[str(prod_rel)] += 1
    candidates = sorted(cover, key=lambda k: -cover[k])
    if len(candidates) < MIN_AB_FILES:
        return _fail(report, "ab_samples",
                     f"only {len(candidates)} covered prod files (<{MIN_AB_FILES})")
    ctx = lc.build_select_context(root)
    ab = []
    for rel in candidates[:MIN_AB_FILES]:
        default = lsel.select_tests_for_changes(root, changed_files=[rel])
        shared = lsel.select_tests_for_changes(root, changed_files=[rel],
                                               context=ctx,
                                               include_expired_unfilled=False)
        row = {"file": rel,
               "scripts_equal": shared["scripts"] == default["scripts"],
               "sources_equal": shared["sources"] == default["sources"],
               "scripts_n": len(default["scripts"])}
        ab.append(row)
        if not (row["scripts_equal"] and row["sources_equal"]):
            report["ab_samples"] = ab
            return _fail(report, "ab_equivalence",
                         f"A/B mismatch on {rel}: default={default['scripts']} "
                         f"shared={shared['scripts']}")
    report["ab_samples"] = ab
    report["ab_n"] = len(ab)

    # ── CSV / feature 变更样本（账本存在相应记录时） ──
    extra = _extra_samples(root, ctx, lsel, ls)
    if extra.get("errors"):
        return _fail(report, "extra_samples", extra.pop("errors"))
    if extra:
        report["extra_samples"] = extra

    # ── 回放中途改动一个有覆盖文件 → 同一上下文自动重建后与不复用一致 ──
    # L3：`rebuilt_and_equal` 名副其实——用注入计数器证明静态索引确实重建。
    import godot_qa_toolkit.gdself as gdself

    mid_rel = candidates[0]
    (root_arg / mid_rel).write_text(
        (root_arg / mid_rel).read_text(encoding="utf-8") + "# u2 touch\n",
        encoding="utf-8")
    rebuilds = {"n": 0}
    real_build = gdself.build_index

    def _counting_build(r):
        rebuilds["n"] += 1
        return real_build(r)

    gdself.build_index = _counting_build
    try:
        shared_mid = lsel.select_tests_for_changes(root, changed_files=[mid_rel],
                                                   context=ctx,
                                                   include_expired_unfilled=False)
    finally:
        gdself.build_index = real_build
    default_mid = lsel.select_tests_for_changes(root, changed_files=[mid_rel])
    rebuilt = rebuilds["n"] >= 1
    equal = (shared_mid["scripts"] == default_mid["scripts"]
             and shared_mid["sources"] == default_mid["sources"])
    if not (rebuilt and equal):
        return _fail(report, "mid_change",
                     f"on {mid_rel}: rebuilt={rebuilt} "
                     f"(index_builds={rebuilds['n']}) equal={equal}")
    report["mid_change"] = {"file": mid_rel,
                            "rebuilt_and_equal": True,
                            "index_builds": rebuilds["n"]}

    # ── 真图回放原入口（不建账） ──
    t0 = time.monotonic()
    rep, rc = lr.run_select_replay(root, build_if_missing=False, timeout_s=1800)
    wall = round(time.monotonic() - t0, 1)
    report["replay"] = {"rc": rc, "wall_s": wall,
                        "files_passed": (rep.get("stats") or {}).get("files_passed"),
                        "missing_total": (rep.get("stats") or {}).get("missing_items_total")}
    if rc != 0:
        report["replay"]["failure_reason"] = rep.get("failure_reason")
        return _fail(report, "replay", f"replay rc={rc}")
    # K3：全程不建账——回放报告必须 built_ledger=False
    if rep.get("built_ledger") is not False:
        return _fail(report, "replay",
                     f"built_ledger must be false (no build allowed): {rep.get('built_ledger')}")
    if rep.get("stats", {}).get("missing_items_total") != 0:
        return _fail(report, "replay", "replay reported missing items")
    if wall > 600:
        return _fail(report, "replay", f"replay wall {wall}s > 600s cap")

    after = _seed_heads_sha()
    report["seed_heads_sha256_after"] = after
    if after != SEED_HEADS_SHA256:
        return _fail(report, "seed", "seed fingerprint changed during run")
    report["ok"] = True
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


def _extra_samples(root: str, ctx: dict, lsel, ls) -> dict:
    """账本含 CSV 读表记录/场景覆盖记录时，各取一个变更文件做 A/B 比较。"""
    out: dict = {}
    from godot_qa_toolkit.attrmap import ledger_csv as lcsv

    csv_doc = lcsv.load_csv_reads(root)
    csv_rels = sorted((csv_doc.get("tables") or {}).keys())
    if csv_rels:
        rel = csv_rels[0]
        default = lsel.select_tests_for_changes(root, changed_files=[rel])
        shared = lsel.select_tests_for_changes(root, changed_files=[rel],
                                               context=ctx,
                                               include_expired_unfilled=False)
        out["csv_sample"] = {"file": rel,
                             "equal": shared["scripts"] == default["scripts"]
                             and shared["sources"] == default["sources"]}
    feat_rels = sorted({str(r.get("feature_path") or "").removeprefix("res://")
                        for r in ls.current_records(root)
                        if str(r.get("identity") or "").startswith("gherkin://")
                        and r.get("feature_path")})
    if feat_rels:
        rel = feat_rels[0]
        default = lsel.select_tests_for_changes(root, changed_files=[rel])
        shared = lsel.select_tests_for_changes(root, changed_files=[rel],
                                               context=ctx,
                                               include_expired_unfilled=False)
        out["feature_sample"] = {"file": rel,
                                 "equal": shared["scripts"] == default["scripts"]
                                 and shared["sources"] == default["sources"]}
    # K3：场景（.tscn）样本按判据原文取账本记录里出现过的 .tscn；没有场景
    # 覆盖记录时如实写「无场景样本」，不拿 feature 顶替。
    scene_rels = set()
    for rec in ls.current_records(root):
        for k in (str(rec.get("script") or ""), ):
            if k.endswith(".tscn"):
                scene_rels.add(k.removeprefix("res://"))
        for prod_rel in (rec.get("lines") or {}):
            if str(prod_rel).endswith(".tscn"):
                scene_rels.add(str(prod_rel))
        for k in (rec.get("input_files") or {}):
            if str(k).endswith(".tscn"):
                scene_rels.add(str(k).removeprefix("res://"))
    scene_rels = sorted(r for r in scene_rels if (Path(root) / r).is_file())
    if scene_rels:
        rel = scene_rels[0]
        default = lsel.select_tests_for_changes(root, changed_files=[rel])
        shared = lsel.select_tests_for_changes(root, changed_files=[rel],
                                               context=ctx,
                                               include_expired_unfilled=False)
        out["scene_sample"] = {"file": rel,
                               "equal": shared["scripts"] == default["scripts"]
                               and shared["sources"] == default["sources"]}
    else:
        out["scene_sample"] = {"file": None, "note": "无场景覆盖记录，无场景样本"}
    for k in ("csv_sample", "feature_sample", "scene_sample"):
        if k in out and out[k].get("equal") is False:
            out["errors"] = f"{k} A/B mismatch"
            break
    return out


def _negative_controls(root: Path) -> str:
    if _reject_reason(SEED_PATH) is None:
        return "seed path not rejected"
    if _reject_reason(Path.home() / "x") is None:
        return "non-/tmp path not rejected"
    hl_dir = Path(__import__("tempfile").mkdtemp(prefix="gqt-sc-hl-"))
    try:
        (hl_dir / "project.godot").write_text(
            (root / "project.godot").read_text(encoding="utf-8"), encoding="utf-8")
        os.link(root / "addons" / "gut" / "gut_cmdln.gd",
                hl_dir / "hl_target.gd")
        if not _hardlinked(hl_dir):
            return "hardlink not detected"
        (hl_dir / "escape_link").symlink_to(SEED_PATH, target_is_directory=True)
        if not _symlink_escapes(hl_dir):
            return "symlink escape not detected"
    finally:
        shutil.rmtree(hl_dir, ignore_errors=True)
    return ""


if __name__ == "__main__":
    code = main()
    if code not in (0, 1, 2):
        code = 1
    sys.exit(code)
