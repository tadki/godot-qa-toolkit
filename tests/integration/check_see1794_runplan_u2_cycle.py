#!/usr/bin/env python3
"""SEE-1807 §SPEC-036：KOL 种子复制件增量续新真机验证（账本闭环接 runplan，B06d-1）。

用法：
    PYTHONPATH="$PWD/src" python3 tests/integration/check_see1794_runplan_u2_cycle.py \
        --project-root <KOL 种子复制件（/tmp 下普通非硬链复制、无 .git）>

检查项：
1. 路径与隔离守卫：`--project-root` resolve 后严格在 `/tmp` 内、非种子目录、无 `.git`、
   有 `project.godot` 与 `.godot` 导入缓存；目标脚本文件 `st_nlink == 1`（非硬链接）；
   拒绝种子本体路径与含硬链接的副本（负控自测覆盖两个拒绝分支）。
2. GUT 轮：改动一个选测集只含 GUT 脚本且覆盖较多的生产文件后 `select_and_renew_cycle`
   增量续新 `fresh=True`；实际执行集等于独立重算的选测集；GUT 腿业务测试进程拉起数等于
   计划批数（生效并发宽与入选脚本数取小，经 `GQT_G6_LEDGER` 计数）；续新后本轮执行的
   测试记录 `duration_s` 非空；墙钟如实记录不作门槛。
3. Gherkin 轮：改动一个 feature 的非场景文本（注释行）后续新 `fresh=True`。
4. 种子本体 `/tmp/see1807-kol-ledger-seed/.qa-cache/ledger-v1/heads.json` sha256 前后一致。
5. 负控自测：守卫拒绝种子本体路径、拒绝含硬链接文件的副本、结果核对函数拒绝执行集与
   选测集不等的样本（负控未被拦截判脚本失败，exit 1）。

退出码：`0` 全部通过；`1` 判据/探针/负控失败（stdout 输出完整 JSON 报告）；`2` 参数或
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
import tempfile
import time

SEED_PATH = Path("/tmp/see1807-kol-ledger-seed").resolve()
SEED_HEADS_SHA256 = "10d8f5960a5412d29a9385c44f56027480c78502801978134d0a5a8c1dc68939"
GHERKIN_FEATURE_REL = "addons/gqt_gherkin/features/affix_tables.feature"
SCRIPT_NAME = "see1794_runplan_u2_cycle"


def _fail(report: dict, stage: str, msg: str) -> int:
    report["ok"] = False
    report.setdefault("errors", []).append({"stage": stage, "detail": msg})
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 1


def _reject_reason(project_root: Path) -> str | None:
    """路径与隔离守卫（§SPEC-036）：不在 /tmp、即种子本体、含 .git 或缺缓存 → 拒绝。"""
    try:
        rp = project_root.resolve()
    except OSError:
        return "unresolvable path"
    if rp != project_root:
        return "not fully resolved"
    if str(rp) != "/tmp" and not str(rp).startswith("/tmp/"):
        return "not under /tmp"
    if rp == SEED_PATH or rp == SEED_PATH.parent:
        return "refusing seed itself"
    if (rp / ".git").exists():
        return "copy must not contain .git"
    if not (rp / "project.godot").is_file():
        return "missing project.godot"
    if not (rp / ".godot").is_dir():
        return "missing .godot import cache"
    return None


def _symlink_escapes(root: Path) -> list:
    """C5.4：符号链接解析到复制件之外（尤其指向种子）的路径清单。"""
    out = []
    root_res = str(root.resolve())
    for path in sorted(root.rglob("*")):
        if path.is_symlink():
            target = path.resolve()
            if str(target) != root_res and not str(target).startswith(root_res + os.sep):
                out.append(f"{path.relative_to(root)} -> {target}")
    return out


def _hardlink_violations(root: Path, rels) -> list:
    """扫 nlink != 1 的文件；``rels=None`` 时全树扫描（Q5.1 守卫真实复制件）。"""
    out = []
    if rels is None:
        for path in sorted(root.rglob("*")):
            if path.is_file() and os.stat(path).st_nlink != 1:
                out.append(str(path.relative_to(root)))
        return out
    for rel in rels:
        p = root / rel
        if p.is_file() and os.stat(p).st_nlink != 1:
            out.append(rel)
    return out


def _seed_heads_sha() -> str:
    p = SEED_PATH / ".qa-cache" / "ledger-v1" / "heads.json"
    if not p.is_file():
        return ""
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _result_ok(report: dict) -> int:
    report["ok"] = True
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--project-root", required=True)
    args = ap.parse_args()
    report: dict = {"script": SCRIPT_NAME, "ok": False, "project_root": args.project_root,
                    "seed_heads_sha256_before": _seed_heads_sha()}
    root_arg = Path(args.project_root)
    if _seed_heads_sha() != SEED_HEADS_SHA256:
        return _fail(report, "guard", "seed heads fingerprint mismatch before run")
    reason = _reject_reason(root_arg)
    if reason:
        report["reason_code"] = reason
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 2
    root = str(root_arg)
    report["guards"] = "ok"

    # Q5.1/Q5.4：硬链接与符号链接逃逸守卫作用于真实复制件全树
    hl = _hardlink_violations(root_arg, None)
    if hl:
        report["reason_code"] = "hardlinked_copy"
        report["detail"] = f"copy contains hardlinked files: {hl[:5]}"
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 2
    se = _symlink_escapes(root_arg)
    if se:
        report["reason_code"] = "symlink_escape"
        report["detail"] = f"symlinks resolve outside copy: {se[:5]}"
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 2
    report["hardlink_scan"] = "ok"
    report["symlink_scan"] = "ok"

    neg = _negative_controls(root_arg)
    if neg:
        return _fail(report, "negative_controls", neg)
    report["negative_controls"] = "ok"

    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
    from godot_qa_toolkit.attrmap import ledger_cycle as lcyc
    from godot_qa_toolkit.attrmap import ledger_entry as le
    from godot_qa_toolkit.attrmap import ledger_select as lsel

    pre = le.freshness_state(root)
    if not pre.get("fresh"):
        return _fail(report, "precondition",
                     f"seed copy ledger not all fresh: {pre.get('stale_n', '?')} stale")
    report["precondition_fresh"] = True

    gut_rel, gut_sel = _pick_gut_target(root, lsel)
    if not gut_rel:
        return _fail(report, "select_target",
                     "no candidate with GUT-only selection within 5 tries")
    expect_scripts = gut_sel
    report["gut_target"] = gut_rel
    report["gut_selected_n"] = len(expect_scripts)
    ledger_path = str(Path(tempfile.mkdtemp(prefix="gqt-u2-g6-")) / "g6.jsonl")
    os.environ["GQT_G6_LEDGER"] = ledger_path
    t0 = time.monotonic()
    (root_arg / gut_rel).write_text(
        (root_arg / gut_rel).read_text(encoding="utf-8") + "# u2 touch\n",
        encoding="utf-8")
    ran_cap = _ran_capturing_runner(le)
    try:
        # 公开缝 select_and_renew_cycle 原生支持 runner 注入（薄委托 le.select_and_renew 不透传）
        out = lcyc.select_and_renew_cycle(root, [gut_rel], timeout_s=600, runner=ran_cap)
    except Exception as e:  # noqa: BLE001 — 探针如实上报
        return _fail(report, "gut_renew", f"{type(e).__name__}: {e}")
    wall = round(time.monotonic() - t0, 1)
    refresh = out.get("refresh") or {}
    if not refresh.get("fresh"):
        return _fail(report, "gut_renew", f"fresh != True: {refresh}")
    executed = sorted(set(refresh.get("selected_scripts") or []))
    mism = _set_mismatch(executed, expect_scripts)
    if mism:
        return _fail(report, "gut_renew", f"executed != selection: {mism}")
    launches = len(_business_gut_launches(ledger_path))
    eff_w = int((refresh.get("parallelism") or {}).get("gut_parallelism") or 1)
    expect_batches = max(1, min(eff_w, len(expect_scripts)))
    if launches != expect_batches:
        return _fail(report, "gut_renew",
                     f"business gut launches {launches} != planned batches {expect_batches}")
    post = le.freshness_state(root)
    if not post.get("fresh"):
        return _fail(report, "gut_renew", "post state not fresh")
    if not _durations_present(root, ran_cap.last_ran_idents):
        return _fail(report, "gut_renew",
                     f"ran test records have empty duration_s "
                     f"(ran_n={len(ran_cap.last_ran_idents)})")
    report["gut_round"] = {"wall_s": wall, "executed_n": len(executed),
                           "effective_width": eff_w, "planned_batches": expect_batches,
                           "business_gut_launches": launches,
                           "fresh": True, "duration_s_present": True}

    # ── Gherkin 轮 ──
    feat = root_arg / GHERKIN_FEATURE_REL
    if not feat.is_file():
        return _fail(report, "gherkin_round", f"feature missing: {GHERKIN_FEATURE_REL}")
    t1 = time.monotonic()
    feat.write_text(feat.read_text(encoding="utf-8") + "# u2 touch\n", encoding="utf-8")
    try:
        out2 = le.refresh_ledger(root, files=[GHERKIN_FEATURE_REL], timeout_s=600)
    except Exception as e:  # noqa: BLE001
        return _fail(report, "gherkin_round", f"{type(e).__name__}: {e}")
    if not out2.get("fresh"):
        return _fail(report, "gherkin_round", f"fresh != True: {out2}")
    report["gherkin_round"] = {"wall_s": round(time.monotonic() - t1, 1),
                               "fresh": True,
                               "feature": GHERKIN_FEATURE_REL}

    after = _seed_heads_sha()
    report["seed_heads_sha256_after"] = after
    if after != SEED_HEADS_SHA256:
        return _fail(report, "seed", "seed fingerprint changed during run")
    shutil.rmtree(str(Path(ledger_path).parent), ignore_errors=True)
    return _result_ok(report)


def _as_res(v) -> str:
    s = str(v)
    return s if s.startswith("res://") else "res://" + s


def _business_gut_launches(ledger_path: str) -> list:
    """G6 拉起账 → 业务 gut_cmdln 引擎拉起 argv 列表（进程计数单源）。"""
    p = Path(ledger_path)
    if not p.is_file():
        return []
    attempts: dict = {}
    launched: list = []
    for line in p.read_text(encoding="utf-8").splitlines():
        text = line.strip()
        if not text:
            continue
        doc = json.loads(text)
        if doc.get("event") == "attempt":
            attempts[str(doc.get("id"))] = [str(a) for a in (doc.get("argv") or [])]
        elif doc.get("event") == "result" and doc.get("launched") is True:
            launched.append(str(doc.get("id")))
    out = []
    for i in launched:
        argv = attempts.get(i)
        if argv and "-s" in argv and argv.index("-s") + 1 < len(argv) \
                and argv[argv.index("-s") + 1].endswith("gut_cmdln.gd"):
            out.append(argv)
    return out


def _set_mismatch(actual: list, expected: list) -> str:
    extra = sorted(set(actual) - set(expected))
    missing = sorted(set(expected) - set(actual))
    if extra or missing:
        return f"extra={extra} missing={missing}"
    return ""


def _durations_present(root: str, ran_idents: list) -> bool:
    """C5.2：只对「本轮真正执行」的测试身份判 ``duration_s`` 非空（被跳过或
    未执行的测试记录不纳入，避免 KOL 上误红）。"""
    from godot_qa_toolkit.attrmap import ledger_store as ls

    if not ran_idents:
        return False
    recs = ls.current_records(root, lane="test", arm=ls.ARM_GUT)
    by_ident = {str(r.get("identity")): r for r in recs}
    touched = [by_ident[i] for i in ran_idents if i in by_ident]
    return bool(touched) and all(r.get("duration_s") is not None for r in touched)


def _ran_capturing_runner(le):
    """包装默认 runner，捕获本轮 gut facts 的 ``ran_idents``（C5.2）。"""
    from godot_qa_toolkit.measurement import ledger_legs

    class _Cap(ledger_legs.LedgerLegRunner):
        last_ran_idents: list = []

        def measure_gut_instrumented(self, *a, **kw):
            facts = super().measure_gut_instrumented(*a, **kw)
            self.last_ran_idents = list(facts.get("ran_idents") or [])
            return facts

    return _Cap()

def _pick_gut_target(root: str, lsel, max_tries: int = 60):
    """C5.1/C5.3：挑「改动后选测集只含 GUT 脚本」且覆盖较多的生产文件。

    先从 `gherkin://` 记录的行表预筛出被 feature 执行链覆盖过的生产文件（这些
    文件一改就会把 feature 拉进选测集，KOL 上高覆盖候选几乎全是 autoload/系统
    层），再对剩余候选按覆盖数从高到低逐个做一次真实选测核对，取第一个选测集
    只含 GUT 脚本的；全部不行才失败。"""
    from godot_qa_toolkit.attrmap import ledger_store as ls

    feature_cover: set = set()
    gut_cover: dict = {}
    for rec in ls.current_records(root):
        ident = str(rec.get("identity") or "")
        rel = str(rec.get("script") or "").removeprefix("res://")
        lines = rec.get("lines") or {}
        if ident.startswith("gherkin://"):
            for prod_rel, hits in lines.items():
                if hits:
                    feature_cover.add(str(prod_rel))
            continue
        if not rel.endswith(".gd"):
            continue
        for prod_rel, hits in lines.items():
            if hits:
                gut_cover.setdefault(str(prod_rel), set()).add(rel)
    candidates = sorted(
        (k for k in gut_cover if k not in feature_cover),
        key=lambda k: -len(gut_cover[k]))
    tried = 0
    for rel in candidates:
        sel = lsel.select_tests_for_changes(root, changed_files=[rel])
        items = {_as_res(s) for s in (sel.get("scripts") or [])}
        tried += 1
        if items and not any(str(s).endswith(".feature") for s in items):
            return rel, sorted(items)
        if tried >= max(1, max_tries) and max_tries > 0:
            break
    return "", []


def _negative_controls(root: Path) -> str:
    """守卫与核对函数的负控自测：两个拒绝分支 + 执行集核对函数。"""
    if not _reject_reason(SEED_PATH):
        return "negative control failed: seed path not rejected"
    hl_dir = Path(tempfile.mkdtemp(prefix="gqt-u2-hl-"))
    try:
        src = root / "project.godot"
        (hl_dir / "project.godot").write_text(src.read_text(encoding="utf-8"),
                                              encoding="utf-8")
        dst = hl_dir / "hl_target.gd"
        os.link(root / "addons" / "gut" / "gut_cmdln.gd", dst)
        if not _hardlink_violations(hl_dir, ["hl_target.gd"]):
            return "negative control failed: hardlink not detected"
        (hl_dir / "escape_link").symlink_to(SEED_PATH, target_is_directory=True)
        if not _symlink_escapes(hl_dir):
            return "negative control failed: symlink escape not detected"
        if _set_mismatch(["res://a.gd"], ["res://a.gd", "res://b.gd"]) == "":
            return "negative control failed: set mismatch not detected"
    finally:
        shutil.rmtree(hl_dir, ignore_errors=True)
    return ""


if __name__ == "__main__":
    code = main()
    if code not in (0, 1, 2):
        code = 1
    sys.exit(code)
