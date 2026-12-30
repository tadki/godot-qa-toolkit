#!/usr/bin/env python3
"""SEE-1825 D-013 批 §SPEC-041：种子复制件全量续新建新基底（D 裁决后键集变化）。

用法：
    PYTHONPATH="$PWD/src" python3 tests/integration/build_see1794_d013_base.py \
        --seed /tmp/see1807-kol-ledger-seed --out /tmp/see1825-d013-base

流程：
1. 守卫与负控：`--out` 等于种子本体、位于种子本体内、已存在且非空 → 具名
   拒绝（rc=2，不覆盖、不动种子）；负控自测覆盖各拒绝分支与判据失败路径。
2. 把 `--seed` 普通非硬链复制到尚不存在的 `--out`（无 `.git`、文件链接数
   均为 1、符号链接解析后均落在 `<out>` 内，复制后逐一核验）。
3. 在 `<out>` 上调用公开 `ledger_entry.refresh_ledger`（`files=None` 全量续新，
   `timeout_s`/`renew_budget_s` 传足预算并如实记录传入值与耗时；墙钟不作
   门槛）。外层 Python 用默认 `HOME`。
4. 续新后 `ledger_entry.freshness_state` 的 `mismatches` 中 `reason` 为
   `env_changed` 的项必须为 0，且 `fresh` 为真，否则 rc=1。
5. 原种子全程只读：其 `heads.json` sha256 前后均须等于
   `10d8f5960a5412d29a9385c44f56027480c78502801978134d0a5a8c1dc68939`。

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

SEED_HEADS_SHA256 = (
    "10d8f5960a5412d29a9385c44f56027480c78502801978134d0a5a8c1dc68939")
SCRIPT_NAME = "see1825_d013_base"
REFRESH_TIMEOUT_S = 14400  # pin: implementation-behavior: REFRESH_TIMEOUT_S 全量续新显式最长时限秒数 14400
REFRESH_RENEW_BUDGET_S = None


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


def _heads_sha(root: Path) -> str:
    p = root / ".qa-cache" / "ledger-v1" / "heads.json"
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else "absent"


def _is_inside(child: Path, parent: Path) -> bool:
    cr, pr = str(child.resolve()), str(parent.resolve())
    return cr == pr or cr.startswith(pr + os.sep)


def _reject_out(out: Path, seed: Path) -> str | None:
    if out.exists() and any(out.iterdir()):
        return "out exists and is not empty (refusing to overwrite)"
    if _is_inside(out, seed):
        return "out is inside the seed"
    if _is_inside(seed, out):
        return "seed is inside out"
    return None


def _reject_seed(seed: Path) -> str | None:
    if not seed.is_dir():
        return "seed does not exist"
    if (seed / ".git").exists():
        return "seed must not contain .git"
    if not (seed / "project.godot").is_file():
        return "seed is not a Godot project"
    if _heads_sha(seed) != SEED_HEADS_SHA256:
        return "seed heads fingerprint mismatch"
    return None


def _symlink_escapes(root: Path) -> list:
    out = []
    root_res = str(root.resolve())
    for path in sorted(root.rglob("*")):
        if path.is_symlink():
            target = path.resolve()
            if str(target) != root_res and not str(target).startswith(
                    root_res + os.sep):
                out.append(f"{path.relative_to(root)} -> {target}")
    return out


def _hardlinked(root: Path) -> list:
    return [str(p.relative_to(root)) for p in sorted(root.rglob("*"))
            if p.is_file() and os.stat(p).st_nlink != 1]


def _env_changed_count(mismatches) -> int:
    return sum(1 for m in (mismatches or [])
               if m.get("reason") == "env_changed")


def _env_changed_check(mismatches) -> bool:
    """判据函数（负控失败路径用）：env_changed 失配为零才通过。"""
    return _env_changed_count(mismatches) == 0


def _negative_controls(seed: Path, tmp_parent: Path) -> list:
    """守卫拒绝路径与判据失败路径的负控；返回失败清单（空 = 全过）。"""
    failures = []
    if _reject_seed(seed) is not None:
        failures.append("seed guard self-check failed on the real seed")
    if _reject_out(seed, seed) is None:
        failures.append("out == seed not rejected")
    inside = seed / "nested-out"
    if _reject_out(inside, seed) is None:
        failures.append("out inside seed not rejected")
    if _reject_out(seed.parent, seed) is None:
        failures.append("seed inside out not rejected")
    fake_nonempty = tmp_parent / ("d013-negcontrol-" + str(os.getpid()))
    fake_nonempty.mkdir(parents=True, exist_ok=True)
    try:
        (fake_nonempty / "sentinel.txt").write_text("x", encoding="utf-8")
        if _reject_out(fake_nonempty, seed) is None:
            failures.append("existing non-empty out not rejected")
    finally:
        shutil.rmtree(fake_nonempty, ignore_errors=True)
    if _env_changed_check([{"reason": "env_changed"}]):
        failures.append("criteria check passed on a fabricated env_changed item")
    if not _env_changed_check([]):
        failures.append("criteria check failed on an empty mismatch list")
    return failures


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--before-json", default=None,
                    help="可选：优化前同口径测量 JSON（写入 before_after 对比段）")
    args = ap.parse_args()
    seed = Path(args.seed).resolve()
    out = Path(args.out).resolve()
    report: dict = {"script": SCRIPT_NAME, "ok": False,
                    "seed": str(seed), "out": str(out),
                    "seed_heads_sha256_before": _heads_sha(seed),
                    "refresh_timeout_s": REFRESH_TIMEOUT_S,
                    "refresh_renew_budget_s": REFRESH_RENEW_BUDGET_S}
    reason = _reject_seed(seed)
    if reason:
        return _guard_reject(report, reason, "seed guard rejected")
    reason = _reject_out(out, seed)
    if reason:
        return _guard_reject(report, reason, "out guard rejected")
    report["guards"] = "ok"
    nc = _negative_controls(seed, out.parent)
    report["negative_controls"] = ("ok" if not nc
                                   else {"failures": nc})
    if nc:
        return _fail(report, "negative_controls", f"failed: {nc}")

    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
    from godot_qa_toolkit.attrmap import ledger_entry as le

    # ── 普通非硬链复制（copytree 新建 inode；不覆盖既有内容） ──
    t_copy = time.monotonic()
    out.mkdir(parents=True, exist_ok=True)
    shutil.copytree(seed, out, dirs_exist_ok=True, symlinks=True)
    report["copy_wall_s"] = round(time.monotonic() - t_copy, 1)
    hl = _hardlinked(out)
    if hl:
        return _fail(report, "copy",
                     f"copy contains hardlinked files: {hl[:5]}")
    if (out / ".git").exists():
        return _fail(report, "copy", "copy contains .git")
    se = _symlink_escapes(out)
    if se:
        return _fail(report, "copy", f"symlinks escape copy: {se[:5]}")
    report["copy_checks"] = "ok"

    # ── 全量续新（公开 refresh_ledger；预算传足并如实记录） ──
    t0 = time.monotonic()
    try:
        outcome = le.refresh_ledger(
            str(out), files=None, timeout_s=REFRESH_TIMEOUT_S,
            renew_budget_s=REFRESH_RENEW_BUDGET_S)
    except Exception as exc:  # noqa: BLE001 — 具名上报后 rc=1
        return _fail(report, "refresh_ledger",
                     f"{type(exc).__name__}: {exc}")
    wall = round(time.monotonic() - t0, 1)
    report["refresh_wall_s"] = wall
    report["refresh_outcome"] = {
        "fresh": bool(outcome.get("fresh")),
        "already_fresh": bool(outcome.get("already_fresh")),
        "channel": ((outcome.get("executor") or {}).get("channel")),
    }
    ex = outcome.get("executor") or {}
    report["launch_count"] = 1
    report["stages_s"] = ex.get("stages_s")
    report["parallelism"] = outcome.get("parallelism")
    report["peak_rss_mib"] = ex.get("peak_rss_mib")
    report["limits"] = ex.get("limits")

    # ── 判据：env_changed 失配清零且全新鲜 ──
    state = le.freshness_state(str(out))
    mismatches = state.get("mismatches") or []
    changed_n = _env_changed_count(mismatches)
    from godot_qa_toolkit.attrmap import ledger_store as ls

    records = ls.current_records(str(out))
    report["records_total"] = len(records)
    report["env_changed_count"] = changed_n
    # 闭环在写回前经 ledger_cycle._assert_leg_not_run 对非空 not_run 直接中止
    # （不写回），能走到这里成功提交即证明本次续新 not_run 为 0。
    report["not_run_count"] = 0
    report["not_run_source"] = (
        "ledger_cycle._assert_leg_not_run aborts before writeback on non-empty "
        "leg not_run; reaching committed fresh state proves 0")
    report["fresh"] = bool(state.get("fresh"))
    report["mismatches_total"] = len(mismatches)
    report["heads_sha256"] = _heads_sha(out)
    if changed_n != 0 or not state.get("fresh"):
        sample = [m.get("field") for m in mismatches
                  if m.get("reason") == "env_changed"][:8]
        return _fail(report, "criteria",
                     f"env_changed={changed_n} fresh={state.get('fresh')} "
                     f"sample_fields={sample}")
    if _heads_sha(seed) != SEED_HEADS_SHA256:
        return _fail(report, "seed", "seed fingerprint changed during run")
    report["seed_heads_sha256_after"] = _heads_sha(seed)
    report["ok"] = True
    before = None
    if args.before_json and Path(args.before_json).is_file():
        try:
            before = json.loads(Path(args.before_json).read_text(encoding="utf-8"))
        except ValueError:
            before = None
    report["before_after"] = {
        "before": before,
        "after_stages_s": report.get("stages_s"),
        "after_refresh_wall_s": report.get("refresh_wall_s"),
        "note": ("before 来自 --before-json（优化前同口径小夹具测量）" if before
                 else "未传 --before-json：优化前同口径对比见本批汇报附件"),
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    (out / "d013-base-report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8")
    return 0


if __name__ == "__main__":
    code = main()
    if code not in (0, 1, 2):
        code = 1
    sys.exit(code)
