#!/usr/bin/env python3
"""§SPEC-047 分类输入声明自动机制与逐目标对照实验核验脚本（Spec 机器命令入口）。

声明结构（零集中手抄输入名单）：
- 类别文件包与载体由 ``tools/lint/gen_repo_filegroups.py`` 生成 ``CAT_SPECS`` 后经
  ``bazel/repo_filegroups.bzl`` 宏自动创建 ``//:cat_<类别>_info`` ``py_library``；
- 读仓测试在自身 ``.py`` 的真实单行 import 行尾写注释 ``# gazelle:include_dep //:cat_<类别>_info``，
  Gazelle 自动生成目标 ``deps``（``py_library data`` 指向该类别文件包）；
- 漏声明机器审计在 ``tools/lint/scan_input_decl_audit.py``，探针表与纯判定在
  ``tools/lint/scan_probe_cases.py``（三者共用，本脚本只做隔离副本与 bazel 编排）。

用法（Spec §SPEC-047 机器命令）：
  PYTHONPATH="$PWD/src" python3 tests/integration/check_see1825_scan_input_decls.py \
      --project-root <gqt 隔离副本目录>
隔离副本须位于 ``/tmp``、无 ``.git``、无硬链接、含两棵 KOL tar。stdout 只输出单个
JSON 报告（进度写 stderr），rc=0 全过、rc=1 判据失败、rc=2 守卫拒绝。
"""

from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import uuid
import warnings

warnings.filterwarnings("ignore", category=SyntaxWarning)

TARBALLS = ("third_party/kol-232a1580.tar.gz", "third_party/kol-fork-cli-tree.tar.gz")


def _load_tool(rel: str, mod_name: str):
    repo_root = Path(__file__).resolve().parents[2]
    spec = importlib.util.spec_from_file_location(mod_name, str(repo_root / rel))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def load_cases():
    return _load_tool("tools/lint/scan_probe_cases.py", "scan_probe_cases_mod")


def load_audit():
    return _load_tool("tools/lint/scan_input_decl_audit.py", "scan_input_decl_audit_mod")


def load_gen():
    return _load_tool("tools/lint/gen_repo_filegroups.py", "gen_repo_filegroups_mod")


def _run(cmd: list[str], cwd: Path, timeout_s: int) -> tuple[int, str, float]:
    t0 = time.monotonic()
    r = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, timeout=timeout_s)
    return r.returncode, (r.stdout or "") + "\n" + (r.stderr or ""), round(time.monotonic() - t0, 2)


def bazel_test(cwd: Path, labels: list[str], timeout_s: int = 400) -> tuple[int, str, float]:
    assert "--nocache_test_results" not in labels
    return _run(["bazel", "test"] + list(labels), cwd, timeout_s)


def bazel_query(cwd: Path, expr: str, timeout_s: int = 120) -> set[str]:
    rc, out, _ = _run(["bazel", "query", expr, "--output=label"], cwd, timeout_s)
    if rc != 0:
        raise RuntimeError(f"bazel query failed rc={rc}: {expr}\n{out[-600:]}")
    return {ln.strip() for ln in out.splitlines() if ln.strip().startswith(("//", "@"))}


def _build_snapshot(root: Path) -> dict:
    snap = {}
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith(".") and not d.startswith("bazel-"))
        for fn in filenames:
            if fn == "BUILD.bazel" or (fn.endswith(".bzl") and os.path.relpath(dirpath, root) == "bazel"):
                p = Path(dirpath) / fn
                snap[str(p.relative_to(root))] = p.read_bytes()
    return snap


def _test_log_path(testlogs: Path, out_label: str) -> Path:
    pkg, _, name = out_label[2:].partition(":")
    return (testlogs / pkg / name / "test.log") if pkg else (testlogs / name / "test.log")


def _file_label(root: Path, rel: str) -> str:
    d = os.path.dirname(rel)
    while d and not (root / d / "BUILD.bazel").is_file():
        nd = os.path.dirname(d)
        if nd == d:
            break
        d = nd
    in_pkg = os.path.relpath(rel, d) if d else rel
    return f"//{d}:{in_pkg}" if d else f"//:{in_pkg}"


def _apply_ops(root: Path, ops: list[dict]) -> None:
    for op in ops:
        p = root / op["rel"]
        kind = op["op"]
        if kind == "append":
            txt = p.read_text(encoding="utf-8")
            if txt and not txt.endswith("\n"):
                txt += "\n"
            p.write_text(txt + op["text"], encoding="utf-8")
        elif kind == "replace":
            txt = p.read_text(encoding="utf-8")
            if op["old"] not in txt:
                raise RuntimeError(f"probe replace anchor not found in {op['rel']}: {op['old'][:60]!r}")
            p.write_text(txt.replace(op["old"], op["new"]), encoding="utf-8")
        elif kind == "new":
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(op["text"], encoding="utf-8")
        elif kind == "delete":
            p.unlink()


def _restore_snap(root: Path, snap: dict) -> bool:
    ok = True
    for rel, data in snap.items():
        p = root / rel
        if data is None:
            if p.exists():
                p.unlink()
            if p.exists():
                ok = False
        else:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data)
            if p.read_bytes() != data:
                ok = False
    return ok


def _tag_sets(cwd: Path, labels: list[str]) -> dict[str, set[str]]:
    result = {l: set() for l in labels}
    tag_names = ("fast", "real_godot", "no-cache", "no-remote-exec", "local", "external", "manual")
    for i in range(0, len(labels), 20):
        chunk = labels[i:i + 20]
        expr_set = "set(" + " ".join(chunk) + ")"
        for t in tag_names:
            got = bazel_query(cwd, f'attr("tags", "{t}", {expr_set})')
            for l in chunk:
                if l in got:
                    result[l].add(t)
    return result


def _batch_test(cwd: Path, labels: list[str], chunk_size: int = 12) -> list[tuple[int, str, float]]:
    return [bazel_test(cwd, labels[i:i + chunk_size], timeout_s=600)
            for i in range(0, len(labels), chunk_size)]


def _guard_reject(root: Path, script_repo: Path) -> str | None:
    if not str(root).startswith("/tmp/"):
        return f"project-root must be under /tmp: {root}"
    if root == script_repo or root.is_relative_to(script_repo):
        return f"refuse non-isolated path overlapping live repo: {root}"
    if (root / ".git").exists():
        return f"isolated copy must not contain .git: {root}"
    for t in TARBALLS:
        if not (root / t).is_file():
            return f"missing KOL tar premise: {t}"
    return None


def _check_static_and_hardlinks(root: Path) -> dict:
    audit = load_audit()
    gen = load_gen()
    hardlinked = 0
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = [d for d in dirnames if not d.startswith("bazel-") and d != "__pycache__"]
        for fn in filenames:
            if fn.endswith(".py"):
                p = Path(dirpath) / fn
                if p.is_file() and not p.is_symlink() and os.stat(p).st_nlink != 1:
                    hardlinked += 1
    st = audit.audit_declarations(root)
    stale = gen.check_stale(root)
    return {"hardlinked_py_files": hardlinked,
            "audit_ok": st["ok"], "audit_checked_count": st["checked_count"],
            "audit_violations": st["violations"][:20],
            "gen_stale": stale, "gen_stale_ok": not stale}


def _gazelle_and_tags_checks(root: Path, script_repo: Path, labels_sorted: list[str]) -> dict:
    base_deps = bazel_query(script_repo, "deps(//tests:conftest)")
    base_tags = _tag_sets(script_repo, labels_sorted)
    snap_before = _build_snapshot(root)
    gz_rc, gz_out, gz_wall = _run(["bazel", "run", "//:gazelle"], root, 300)
    snap_after = _build_snapshot(root)
    changed_b = sorted(k for k in set(snap_before) | set(snap_after)
                       if snap_before.get(k) != snap_after.get(k))
    copy_deps = bazel_query(root, "deps(//tests:conftest)")
    copy_tags = _tag_sets(root, labels_sorted)
    external_added = sorted(l for l in labels_sorted
                            if (copy_tags[l] - base_tags.get(l, set())) == {"external"})
    tags_ok = all((copy_tags[l] - base_tags.get(l, set())) <= {"external"}
                  and (base_tags.get(l, set()) - copy_tags[l]) == set() for l in labels_sorted)
    return {
        "gazelle": {"rc": gz_rc, "wall_s": gz_wall, "changed_files": changed_b,
                    "zero_diff": gz_rc == 0 and not changed_b,
                    **({"stderr_tail": gz_out[-500:]} if gz_rc != 0 else {})},
        "closure_and_tags": {"conftest_deps_unchanged": base_deps == copy_deps,
                             "tags_unchanged_except_external": tags_ok,
                             "external_tag_added_targets": external_added},
    }


def _run_one_probe(root: Path, testlogs: Path, row: tuple, idx: int, cases) -> dict:
    label = row[0]
    out_label = label if label != "//:gazelle_python_manifest_test" else "//:gazelle_python_manifest.test"
    ops = cases.probe_ops(row, f"{uuid.uuid4().hex[:10]}_{idx}")
    rels = sorted({op["rel"] for op in ops})
    t0 = time.monotonic()
    snap: dict = {op["rel"]: ((root / op["rel"]).read_bytes() if (root / op["rel"]).exists() else None)
                  for op in ops}
    graph_ok, dep_ok = False, True
    src_inputs: set[str] = set()
    ev = {"ok": False, "is_cached": False, "mtime_advanced": False,
          "reasons": ["probe_not_completed"], "line": None}
    rc, wall = -1, 0.0
    try:
        flabels = {_file_label(root, r) for r in rels}
        src_pre = bazel_query(root, f'kind("source file", deps({label}))')
        _apply_ops(root, ops)
        src_post = bazel_query(root, f'kind("source file", deps({label}))')
        src_inputs = src_pre | src_post
        graph_ok = flabels <= src_inputs
        if label.startswith("//tests/"):
            # 全闭包 deps() 包含规则自身 data 与经 py_library data 传递的类别载体
            dep_labels = bazel_query(root, f"deps({label})")
            dep_ok = any(d.startswith("//:cat_") and d.endswith("_info") for d in dep_labels)
        tlog = _test_log_path(testlogs, out_label)
        m_before = tlog.stat().st_mtime_ns if tlog.exists() else None
        rc, out, wall = bazel_test(root, [label], timeout_s=300)
        m_after = tlog.stat().st_mtime_ns if tlog.exists() else None
        ev = cases.eval_red_probe(rc, out, out_label, m_before, m_after, tlog.exists())
    except Exception as exc:
        ev = {"ok": False, "is_cached": False, "mtime_advanced": False,
              "reasons": [f"probe_exception: {type(exc).__name__}: {exc}"], "line": None}
    finally:
        restored_exact = _restore_snap(root, snap)
    rrc, _, rwall = bazel_test(root, [label], timeout_s=300)
    restore_ok = (rrc == 0) and restored_exact
    return {
        "label": label, "out_label": out_label, "probe_files": rels,
        "bazel_input_files_total": len(src_inputs), "graph_input_ok": graph_ok,
        "category_dep_label_ok": dep_ok,
        "bazel_rc_red": rc, "wall_red_s": wall, "result_line": ev.get("line"),
        "is_cached_line": ev.get("is_cached"), "test_log_mtime_advanced": ev.get("mtime_advanced"),
        "red_probe_ok": ev["ok"], "red_fail_reasons": ev.get("reasons", []),
        "restore_rc": rrc, "restore_wall_s": rwall, "restore_ok": restore_ok,
        "restored_bytes_exact": restored_exact, "item_ok": graph_ok and dep_ok and ev["ok"] and restore_ok,
        "wall_total_s": round(time.monotonic() - t0, 2),
    }


def run_full(root: Path) -> dict:
    t_all = time.monotonic()
    report: dict = {"script": "see1825_scan_input_decls", "ok": False, "project_root": str(root)}
    script_repo = Path(__file__).resolve().parents[2]
    reason = _guard_reject(root, script_repo)
    if reason:
        report.update({"guard_error": reason, "guard_rc": 2})
        return report
    cases = load_cases()
    pnc = cases.pure_negative_selftest()
    anc = load_audit().synthetic_audit_selftest()
    report["negative_controls"] = {"pure_eval": pnc, "synthetic_audit": anc}

    labels_sorted = sorted({r[0] for r in cases.PROBE_ROWS})
    report.update(_gazelle_and_tags_checks(root, script_repo, labels_sorted))

    w1 = _batch_test(root, labels_sorted)
    w2 = _batch_test(root, labels_sorted)
    w1_rc = all(rc == 0 for rc, _, _ in w1)
    w2_rc = all(rc == 0 for rc, _, _ in w2)
    cached_hits = sum(1 for _, out, _ in w2 for ln in out.splitlines()
                      if ln.strip().startswith("//") and "(cached)" in ln)
    report["warm_cache"] = {"pass1_all_green": w1_rc, "pass2_all_green": w2_rc,
                            "pass2_cached_lines_count": cached_hits}
    if not (w1_rc and w2_rc):
        report["warm_errors"] = [(rc, out[-500:]) for rc, out, _ in (w1 + w2) if rc != 0][:8]
        report["ok"] = False
        report["total_wall_s"] = round(time.monotonic() - t_all, 2)
        return report

    tl_p = subprocess.run(["bazel", "info", "bazel-testlogs"], cwd=str(root),
                          capture_output=True, text=True, timeout=60, check=True)
    testlogs = Path(tl_p.stdout.strip().splitlines()[-1])
    fake_lbl = "//tests/unit:zz_d014_target_does_not_exist_ever"
    frc, fout, _ = bazel_test(root, [fake_lbl], timeout_s=60)
    fake_log = _test_log_path(testlogs, fake_lbl)
    f_eval = cases.eval_red_probe(frc, fout, fake_lbl, None, None, fake_log.exists())
    report["live_nonexistent_target_control"] = {
        "bazel_rc": frc, "evaluator_accepted_as_valid_red": f_eval["ok"],
        "ok": (frc != 0 and not f_eval["ok"])}

    report["static_guards"] = _check_static_and_hardlinks(root)

    results: list[dict] = []
    rows = cases.PROBE_ROWS
    for idx, row in enumerate(rows, start=1):
        entry = _run_one_probe(root, testlogs, row, idx, cases)
        results.append(entry)
        print(f"[{idx}/{len(rows)}] {entry['label']} ok={entry['item_ok']} "
              f"red={entry['red_probe_ok']} restore={entry['restore_ok']} "
              f"cached={entry['is_cached_line']} wall={entry['wall_total_s']}s", file=sys.stderr, flush=True)

    failed_items = [r for r in results if not r["item_ok"]]
    audit_end = load_audit().audit_declarations(root)
    probed_set = {r["label"] for r in results}
    non_real_expected = {e["target"] for e in audit_end["checked"] if not e["real_godot"]}
    real_expected = [e["target"] for e in audit_end["checked"] if e["real_godot"]]
    report["probe_coverage"] = {
        "non_real_machine_readers_count": len(non_real_expected),
        "probed_labels_count": len(probed_set),
        "non_real_readers_missing_from_probes": sorted(non_real_expected - probed_set),
        "probe_labels_beyond_machine_readers": sorted(probed_set - non_real_expected),
        "real_godot_readers_declared_category_labels": sorted(real_expected),
    }
    c = report["closure_and_tags"]
    top_checks = {
        "pure_negative_selftest": pnc["ok"],
        "synthetic_audit_selftest": anc["ok"],
        "gazelle_zero_diff": report["gazelle"]["zero_diff"],
        "conftest_deps_unchanged": c["conftest_deps_unchanged"],
        "tags_unchanged_except_external": c["tags_unchanged_except_external"],
        "warm_cache_primed_and_green": report["warm_cache"]["pass1_all_green"] and cached_hits >= 1,
        "live_nonexistent_target_control": report["live_nonexistent_target_control"]["ok"],
        "static_audit_ok": report["static_guards"]["audit_ok"],
        "generator_fresh_ok": report["static_guards"]["gen_stale_ok"],
        "no_hardlinked_py": report["static_guards"]["hardlinked_py_files"] == 0,
        "machine_non_real_reader_coverage_complete": not report["probe_coverage"]["non_real_readers_missing_from_probes"],
        "all_target_probes_ok": not failed_items,
    }
    report.update({
        "top_checks": top_checks,
        "summary": {"probed_targets": len(results),
                    "probes_ok": len(results) - len(failed_items),
                    "failed_targets": [r["label"] for r in failed_items]},
        "targets": results,
        "total_wall_s": round(time.monotonic() - t_all, 2),
        "ok": all(top_checks.values()),
    })
    return report


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="SPEC-047 scan input declarations verifier")
    ap.add_argument("--project-root", default="")
    ap.add_argument("--audit-only", action="store_true")
    args = ap.parse_args(argv)
    if args.audit_only:
        root = Path(args.project_root or Path(__file__).resolve().parents[2]).resolve()
        out = load_audit().audit_declarations(root)
        out["gen_stale"] = load_gen().check_stale(root)
        out["ok"] = bool(out["ok"]) and not out["gen_stale"]
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0 if out["ok"] else 1
    if not args.project_root:
        print(json.dumps({"ok": False, "error": "--project-root required"}))
        return 2
    root = Path(args.project_root).resolve()
    if str(root).startswith("/tmp/"):
        reason = _guard_reject(root, Path(__file__).resolve().parents[2])
        if reason:
            print(json.dumps({"ok": False, "guard_error": reason}, ensure_ascii=False))
            return 2
    rep = run_full(root)
    print(json.dumps(rep, ensure_ascii=False, indent=2))
    if rep.get("guard_error"):
        return 2
    return 0 if rep.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
