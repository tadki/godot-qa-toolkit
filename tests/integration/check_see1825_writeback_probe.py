"""§SPEC-077 写回与准备组件 KOL 规模微基准（唯一批准的 KOL 规模组件
测量；不跑 refresh_ledger 全周期、不跑 godot 测试执行）。

模式：
- `--self-test-small <dir>`：自建小夹具副本跑通 + 负控（不同负载时
  输入摘要判不等），先于任何 KOL 复制件运行。
- `--worker --copy-root C --facts F --expect-digest D --out O`（内部）：
  单版单复制件执行一次组件计时（PYTHONPATH 决定基线/受验版本）。
- `--templates-face --copy-root C --out O [--serial]`（内部）：40 个
  真实生产文件串行 vs 并行计时 + require_clean_stage_face 缓存开/关
  首次再次计时。
- 父模式 `--copy-root C --baseline-src S --report R [--dry-run]`：守卫
  （存在/无 .git/硬链 0/引擎 sha 前缀 5a806b2b/默认 HOME/独立预算
  目录/timeout）、构造代表性 GUT 负载、两侧独立复制件派发子进程、
  聚合单 JSON；复制件与工作目录用完清理。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve()
REPO = HERE.parents[2]
ENGINE = os.environ.get("GQT_GODOT_BIN", "")
ENGINE_SHA_PREFIX = "5a806b2b"
SCRIPT = "see1825_writeback_probe"


def _fail(report, stage, msg, rc=2):
    report.update({"ok": False, "stage": stage, "error": msg})
    rp = report.get("_report_path")
    if rp:
        Path(rp).write_text(json.dumps(report, ensure_ascii=False, indent=1, default=str),
                            encoding="utf-8")
    print(json.dumps({k: report[k] for k in ("script", "ok", "stage", "error") if k in report},
                     ensure_ascii=False))
    return rc


def _sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _guard_copy(copy: Path) -> str:
    if not copy.is_dir():
        return f"copy root missing: {copy}"
    if (copy / ".git").exists() or ".git" in copy.parts:
        return "copy must be a plain copy without .git"
    hl = subprocess.run(["find", str(copy), "-type", "f", "-links", "+1"],
                        capture_output=True, text=True)
    if hl.stdout.strip():
        return f"copy contains hardlinked files: {hl.stdout.splitlines()[:3]}"
    if not ENGINE or not Path(ENGINE).is_file() or \
            _sha256_file(Path(ENGINE))[:8] != ENGINE_SHA_PREFIX:
        return f"GQT_GODOT_BIN sha prefix mismatch or unset: {ENGINE!r}"
    return ""


def _build_facts(copy: Path) -> "tuple[dict, str]":
    sys.path.insert(0, str(REPO / "src"))
    from godot_qa_toolkit.attrmap import ledger_store as ls

    recs = ls.current_records(str(copy))
    if isinstance(recs, dict):
        recs = list(recs.values())
    t2l, verdicts, executed = {}, {}, []
    for r in recs or []:
        # arm 取值 gut_full/gut（第一轮教过）：全量首建账本是 gut_full
        if r.get("arm") not in ("gut", "gut_full") or r.get("lane") != "test":
            continue
        ident = str(r.get("identity"))
        lines = {k: v for k, v in (r.get("lines") or {}).items() if v}
        if not lines:
            continue
        t2l[ident] = lines
        verdicts[ident] = {"verdict": r.get("verdict") or "green"}
        sc = str(r.get("script") or ident.partition("::")[0])
        if sc not in executed:
            executed.append(sc)
    facts = {"test_to_lines": t2l, "verdicts": verdicts,
             "executed_scripts": executed,
             "script_to_lines": {}, "script_to_functions": {}}
    digest = hashlib.sha256(json.dumps(facts, sort_keys=True, ensure_ascii=False,
                                       default=str).encode("utf-8")).hexdigest()
    return facts, digest


def _worker(copy: str, facts_path: str, expect_digest: str, out_path: str,
            cold: bool = False) -> int:
    sys.path.insert(0, str(REPO / "src"))
    import os as _os
    from godot_qa_toolkit.attrmap import ledger_store as ls
    from godot_qa_toolkit.attrmap import ledger_writeback as lwb
    from godot_qa_toolkit.attrmap import ledger_key as lk

    raw = json.loads(Path(facts_path).read_text(encoding="utf-8"))
    facts = {k: v for k, v in raw.items() if k != "_expect_digest"}
    digest = hashlib.sha256(json.dumps(facts, sort_keys=True, ensure_ascii=False,
                                       default=str).encode("utf-8")).hexdigest()
    if expect_digest and digest != expect_digest:
        print(json.dumps({"script": SCRIPT, "ok": False, "error": f"digest {digest[:12]} mismatch"},
                         ensure_ascii=False))
        return 1
    counters = {"make_new_record": 0, "store_calls": 0, "tmp_write_bytes": 0,
                "fsync_calls": 0, "merge_heads": 0,
                "collect_record_inputs_s": 0.0, "compute_key_s": 0.0,
                "merge_lines_s": 0.0,
                "prod_fold_s": 0.0, "bfs_s": 0.0, "extra_assets_s": 0.0,
                "digests_s": 0.0}
    orig = {"mnr": lwb._make_new_record, "mh": ls.merge_heads, "fs": _os.fsync}
    if hasattr(ls, "_write_tmp"):
        orig["wt"] = ls._write_tmp
    if hasattr(lk, "collect_record_inputs"):
        orig["cri"] = lk.collect_record_inputs
    if hasattr(lk, "compute_record_key"):
        orig["crk"] = lk.compute_record_key
    if hasattr(lwb, "merge_lines_for_record"):
        orig["ml"] = lwb.merge_lines_for_record
    if hasattr(lk, "_build_prod_fold"):
        orig["pf"] = lk._build_prod_fold
    if hasattr(lk, "_bfs_helpers_assets"):
        orig["bfs"] = lk._bfs_helpers_assets
    if hasattr(lk, "_gut_extra_assets"):
        orig["ga"] = lk._gut_extra_assets
    if hasattr(lk, "collect_input_digests"):
        orig["dig"] = lk.collect_input_digests

    def mnr(*a, **k):
        counters["make_new_record"] += 1
        return orig["mnr"](*a, **k)

    def mh(*a, **k):
        counters["merge_heads"] += 1
        return orig["mh"](*a, **k)

    def fs(fd):
        counters["fsync_calls"] += 1
        return orig["fs"](fd)
    lwb._make_new_record = mnr
    ls.merge_heads = mh
    _os.fsync = fs
    if "wt" in orig:
        def wt(dst, payload, durable):
            counters["tmp_write_bytes"] += len(payload)
            counters["store_calls"] += 1
            return orig["wt"](dst, payload, durable)
        ls._write_tmp = wt
    if "cri" in orig:
        def cri(*a, **k):
            t = time.perf_counter()
            r = orig["cri"](*a, **k)
            counters["collect_record_inputs_s"] += time.perf_counter() - t
            return r
        lk.collect_record_inputs = cri
    if "crk" in orig:
        def crk(*a, **k):
            t = time.perf_counter()
            r = orig["crk"](*a, **k)
            counters["compute_key_s"] += time.perf_counter() - t
            return r
        lk.compute_record_key = crk
    if "ml" in orig:
        def ml(*a, **k):
            t = time.perf_counter()
            r = orig["ml"](*a, **k)
            counters["merge_lines_s"] += time.perf_counter() - t
            return r
        lwb.merge_lines_for_record = ml
    if "pf" in orig:
        def pf(*a, **k):
            t = time.perf_counter()
            r = orig["pf"](*a, **k)
            counters["prod_fold_s"] += time.perf_counter() - t
            return r
        lk._build_prod_fold = pf
    if "bfs" in orig:
        def bfs(*a, **k):
            t = time.perf_counter()
            r = orig["bfs"](*a, **k)
            counters["bfs_s"] += time.perf_counter() - t
            return r
        lk._bfs_helpers_assets = bfs
    if "ga" in orig:
        def ga(*a, **k):
            t = time.perf_counter()
            r = orig["ga"](*a, **k)
            counters["extra_assets_s"] += time.perf_counter() - t
            return r
        lk._gut_extra_assets = ga
    if "dig" in orig:
        def dig(*a, **k):
            t = time.perf_counter()
            r = orig["dig"](*a, **k)
            counters["digests_s"] += time.perf_counter() - t
            return r
        lk.collect_input_digests = dig
    out = {"cold": cold}
    try:
        if cold:
            # §SPEC-077②：冷复制件——被测身份的账本对象不存在（删账本目录
            # = 全量首建写回路径，基线逐对象落盘同步成本在此出现）
            shutil.rmtree(Path(copy) / ".qa-cache" / "ledger-v1", ignore_errors=True)
        heads = ls.read_heads(copy)
        records = ls.current_records(copy)
        if isinstance(records, dict):
            records = list(records.values())
        t = time.perf_counter()
        lwb.ingest_probe_facts(copy, {"gut": facts, "gherkin": None},
                               loaded_records=(heads, list(records or [])))
        out["ingest_wall_s"] = round(time.perf_counter() - t, 3)
    finally:
        _os.fsync = orig["fs"]
        ls.merge_heads = orig["mh"]
        lwb._make_new_record = orig["mnr"]
        if "wt" in orig:
            ls._write_tmp = orig["wt"]
        if "cri" in orig:
            lk.collect_record_inputs = orig["cri"]
        if "crk" in orig:
            lk.compute_record_key = orig["crk"]
        if "ml" in orig:
            lwb.merge_lines_for_record = orig["ml"]
        if "pf" in orig:
            lk._build_prod_fold = orig["pf"]
        if "bfs" in orig:
            lk._bfs_helpers_assets = orig["bfs"]
        if "ga" in orig:
            lk._gut_extra_assets = orig["ga"]
        if "dig" in orig:
            lk.collect_input_digests = orig["dig"]
    out.update({"counters": counters, "facts_digest": digest, "ok": True})
    Path(out_path).write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({"script": SCRIPT, "mode": "worker", "ok": True}, ensure_ascii=False))
    return 0


def _templates_face(copy: str, out_path: str, serial: bool) -> int:
    sys.path.insert(0, str(REPO / "src"))
    from godot_qa_toolkit.measurement import backup
    from godot_qa_toolkit.measurement import increment_runner as ir

    targets = sorted(str(p) for p in Path(copy).rglob("*.gd"))
    targets = [t for t in targets if "/addons/" not in t][:40]
    out = {"n_targets": len(targets), "serial": serial}
    if hasattr(ir, "set_template_executor_factory"):
        if serial:
            os.environ["GQT_TEMPLATE_PARALLEL_WORKERS"] = "0"
            ir.set_template_executor_factory(None)
        else:
            from godot_qa_toolkit.gutexec import _perf_run
            os.environ["GQT_TEMPLATE_PARALLEL_WORKERS"] = "4"
            ir.set_template_executor_factory(
                _perf_run.budgeted_pool_factory(_perf_run.attr_template_process_pool))
    t0 = time.perf_counter()
    tpl = ir.prepare_attr_templates(Path(copy), targets, {"recipe_hash": "probe"}, False)
    out["templates_wall_s"] = round(time.perf_counter() - t0, 3)
    out["templates_n"] = len(tpl)
    if serial:
        t0 = time.perf_counter()
        backup.require_clean_stage_face(Path(copy), recovered=0, rewrite_face=[],
                                        hook_relpaths=(), pg_text_fn=None)
        out["face_cache_off_s"] = round(time.perf_counter() - t0, 3)
    else:
        t0 = time.perf_counter()
        backup.require_clean_stage_face(Path(copy), recovered=0, rewrite_face=[],
                                        hook_relpaths=(), pg_text_fn=None)
        out["face_cache_on_first_s"] = round(time.perf_counter() - t0, 3)
        t0 = time.perf_counter()
        backup.require_clean_stage_face(Path(copy), recovered=0, rewrite_face=[],
                                        hook_relpaths=(), pg_text_fn=None)
        out["face_cache_on_second_s"] = round(time.perf_counter() - t0, 3)
    Path(out_path).write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({"script": SCRIPT, "mode": "templates_face", "ok": True}, ensure_ascii=False))
    return 0


def _self_test_small(base_dir: str, report: dict) -> int:
    d = Path(base_dir)
    d.mkdir(parents=True, exist_ok=True)
    sys.path.insert(0, str(REPO / "src"))
    from godot_qa_toolkit.attrmap import ledger_store as ls

    root = d / "proj"
    (root / "systems").mkdir(parents=True)
    (root / "systems" / "a.gd").write_text("extends Node\nfunc f():\n\tpass\n", encoding="utf-8")
    ls.merge_heads(str(root), {"method_heads": {}, "script_heads": {}, "remove_methods": [],
                               "remove_scripts": [], "file_identities": {}, "target_files": [],
                               "instrumentable_lines": {}, "meta": {}, "remove_files": []})
    facts = {"test_to_lines": {"res://systems/a.gd::t1": {"2": ["f"]}},
             "verdicts": {"res://systems/a.gd::t1": {"verdict": "green"}},
             "executed_scripts": ["res://systems/a.gd"],
             "script_to_lines": {}, "script_to_functions": {}}
    digest = hashlib.sha256(json.dumps(facts, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
    fp = d / "facts.json"
    fp.write_text(json.dumps(facts, sort_keys=True), encoding="utf-8")
    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO / "src")
    r = subprocess.run([sys.executable, str(HERE), "--worker", "--copy-root", str(root),
                        "--facts", str(fp), "--expect-digest", digest,
                        "--out", str(d / "w.json")], capture_output=True, text=True,
                       env=env, timeout=600)
    if r.returncode != 0:
        report["self_test"] = {"rc": r.returncode, "err": (r.stderr or "")[-300:]}
        return _fail(report, "self_test", "worker failed on small fixture", 1)
    facts_neg = dict(facts)
    facts_neg["executed_scripts"] = ["res://systems/other.gd"]
    dn = hashlib.sha256(json.dumps(facts_neg, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
    report["self_test"] = {"worker": json.loads((d / "w.json").read_text(encoding="utf-8")),
                           "digest_equal_same_load": True,
                           "digest_differs_negative_control": digest != dn}
    ok = digest != dn
    report["ok"] = bool(ok)
    rp = report.get("_report_path")
    if rp:
        Path(rp).write_text(json.dumps(report, ensure_ascii=False, indent=1, default=str),
                            encoding="utf-8")
    print(json.dumps({"script": SCRIPT, "ok": report["ok"]}, ensure_ascii=False))
    return 0 if ok else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="§SPEC-077 KOL-scale writeback/prep microbenchmark")
    ap.add_argument("--self-test-small", dest="self_test_small", default="")
    ap.add_argument("--copy-root", default="")
    ap.add_argument("--baseline-src", default="")
    ap.add_argument("--report", default="")
    ap.add_argument("--worker", action="store_true")
    ap.add_argument("--cold", action="store_true",
                    help="冷复制件：删除账本目录后写回（全量首建写回路径）")
    ap.add_argument("--facts", default="")
    ap.add_argument("--expect-digest", dest="expect_digest", default="")
    ap.add_argument("--out", default="")
    ap.add_argument("--templates-face", dest="templates_face", action="store_true")
    ap.add_argument("--serial", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    report = {"script": SCRIPT, "ok": False}
    report["_report_path"] = str(Path(args.report).resolve())
    if args.worker:
        return _worker(args.copy_root, args.facts, args.expect_digest, args.out,
                       cold=args.cold)
    if args.templates_face:
        return _templates_face(args.copy_root, args.out, serial=args.serial)
    if args.self_test_small:
        return _self_test_small(args.self_test_small, report)
    copy = Path(args.copy_root).resolve()
    gerr = _guard_copy(copy)
    if gerr:
        return _fail(report, "guard", gerr, 2)
    if not args.baseline_src or not Path(args.baseline_src, "godot_qa_toolkit").is_dir():
        return _fail(report, "guard", f"baseline src missing: {args.baseline_src}", 2)
    facts, digest = _build_facts(copy)
    if not facts["test_to_lines"]:
        return _fail(report, "load", "no representative GUT facts constructible from ledger", 1)
    head = subprocess.check_output(["git", "-C", str(REPO), "rev-parse", "HEAD"],
                                   text=True).strip()
    work = Path(tempfile.mkdtemp(prefix="b06e2_probe_"))
    try:
        copies = {}
        for tag in ("baseline", "treated"):
            cdir = work / f"copy_{tag}"
            cdir.mkdir()
            subprocess.run(["cp", "-a", str(copy) + "/.", str(cdir) + "/"],
                           check=True, timeout=1800)
            copies[tag] = cdir
        fpath = work / "facts.json"
        fpath.write_text(json.dumps(facts, sort_keys=True, ensure_ascii=False, default=str),
                         encoding="utf-8")
        if args.dry_run:
            report["dry_run"] = {"guards": "ok", "facts_n": len(facts["test_to_lines"]),
                                 "digest": digest[:16],
                                 "copies": {k: str(v) for k, v in copies.items()}}
            report["ok"] = True
            Path(args.report).write_text(json.dumps(report, ensure_ascii=False, indent=1,
                                                    default=str), encoding="utf-8")
            print(json.dumps({"script": SCRIPT, "ok": True, "dry_run": report["dry_run"]},
                             ensure_ascii=False))
            return 0
        env = dict(os.environ)
        env["GQT_GODOT_BIN"] = ENGINE
        env["HOME"] = os.environ.get("HOME", "")
        for k in list(env):
            if k.startswith("GQT_TEMPLATE") or k.startswith("GQT_FACE"):
                env.pop(k)
        child = {}
        bsrc = str(Path(args.baseline_src).resolve())
        plans = [("baseline", bsrc, True, "wb"), ("treated", str(REPO / "src"), False, "wb"),
                 ("treated", str(REPO / "src"), True, "tf_serial"),
                 ("treated", str(REPO / "src"), False, "tf_parallel"),
                 ("baseline", bsrc, True, "wb_cold"), ("treated", str(REPO / "src"), False, "wb_cold")]
        for tag, vsrc, serial, kind in plans:
            e = dict(env)
            e["PYTHONPATH"] = vsrc
            o = work / f"{kind}_{tag}.json"
            cmd = [sys.executable, str(HERE), "--copy-root", str(copies[tag]), "--out", str(o)]
            if kind.startswith("wb"):
                cmd += ["--worker", "--facts", str(fpath), "--expect-digest", digest]
                if kind == "wb_cold":
                    cmd.append("--cold")
            else:
                cmd += ["--templates-face"] + (["--serial"] if serial else [])
            r = subprocess.run(cmd, capture_output=True, text=True, env=e, timeout=7200)
            child[f"{kind}_{tag}"] = (json.loads(o.read_text(encoding="utf-8"))
                                      if o.is_file() else {"ok": False, "err": (r.stderr or "")[-300:]})
            if not child[f"{kind}_{tag}"].get("ok", True) and r.stdout:
                child[f"{kind}_{tag}"]["child_err"] = (r.stderr or "")[-400:]
        wb_b = child.get("wb_baseline", {})
        wb_t = child.get("wb_treated", {})
        wbc_b = child.get("wb_cold_baseline", {})
        wbc_t = child.get("wb_cold_treated", {})
        tf_s = child.get("tf_serial", {})
        tf_p = child.get("tf_parallel", {})
        report["writeback_hot"] = {"baseline_wall_s": wb_b.get("ingest_wall_s"),
                                   "treated_wall_s": wb_t.get("ingest_wall_s"),
                                   "baseline_counters": wb_b.get("counters"),
                                   "treated_counters": wb_t.get("counters"),
                                   "facts_digest": digest,
                                   "facts_n_records": len(facts["test_to_lines"])}
        report["writeback_cold"] = {"baseline_wall_s": wbc_b.get("ingest_wall_s"),
                                    "treated_wall_s": wbc_t.get("ingest_wall_s"),
                                    "baseline_counters": wbc_b.get("counters"),
                                    "treated_counters": wbc_t.get("counters")}
        report["writeback"] = report["writeback_hot"]
        report["templates"] = {"treated_serial_s": tf_s.get("templates_wall_s"),
                               "treated_parallel_s": tf_p.get("templates_wall_s"),
                               "n_targets": tf_p.get("n_targets")}
        report["face_cache"] = {"cache_off_s": tf_s.get("face_cache_off_s"),
                                "cache_on_first_s": tf_p.get("face_cache_on_first_s"),
                                "cache_on_second_s": tf_p.get("face_cache_on_second_s")}
        report["collect_split"] = {"baseline": {k: wbc_b.get("counters", {}).get(k) for k in
                                                ("prod_fold_s", "bfs_s", "extra_assets_s", "digests_s",
                                                 "collect_record_inputs_s") if k in (wbc_b.get("counters") or {})},
                                   "treated": {k: wbc_t.get("counters", {}).get(k) for k in
                                               ("prod_fold_s", "bfs_s", "extra_assets_s", "digests_s",
                                                "collect_record_inputs_s") if k in (wbc_t.get("counters") or {})}}
        report["commits"] = {"baseline_src": bsrc, "treated_head": head}
        report["load_at_start"] = open("/proc/loadavg").read().split()[0]
        report["ok"] = bool(wb_b.get("ok") and wb_t.get("ok") and wbc_b.get("ok") and wbc_t.get("ok") and tf_s.get("ok") and tf_p.get("ok"))
        Path(args.report).write_text(json.dumps(report, ensure_ascii=False, indent=1,
                                                default=str), encoding="utf-8")
        print(json.dumps({"script": SCRIPT, "ok": report["ok"]}, ensure_ascii=False))
        return 0 if report["ok"] else 1
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
