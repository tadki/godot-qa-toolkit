#!/usr/bin/env python3
"""SEE-1656 C3-R33b 冒烟矩阵 v5（§SPEC-050 / 051 / 054 / 055 + v4 全部
34 行按 C3-R33b 语义改判）。

v4 相对 v3 的变化（只改判据与新增行，不改夹具基座）：
- O-6 改判：本夹具 feature 臂自 R01 起就是 invalid（预检必红），凡本次
  run 执行了续新/创建的 map-update 都报失败（ok=false、exit 1，summary
  写明臂 gherkin / 步骤 / 原因 / 地图已更新）——R01、R12（r3）、R12d、
  R13、R14、R14b、R13b、R13c、R15 相应改判；already_fresh（本次什么都没
  做）保持既有契约（R05、R12 的 r2、R09）。
- §SPEC-048：增量后 `arms_state.gut_full` 与 `arms.gut_full` 的 pairs
  逐位相等（G6 钉）。
- 新增行：G1（§SPEC-046a 新增非脚本生产内容 → content_new → 两臂全量
  `new_prod_file_fallback`）、G2（046b 删除无测试触达的生产 .gd →
  prod_removed 增量、零 GUT 进程）、G3（046d 真·归不了类 →
  would_refresh="error"、refresh 具名失败、零 Godot、地图字节不变）、
  G4（047 GUT 没跑成 → 续新作废：具名失败、地图字节不变、判定不出红
  行；修好后自动重做成功）、G5（047 超时 → 按名排除 partial/excluded、
  命令成功）、G6（048 两臂 pairs 相等）、G7（049 O-1 坏地图按创建重建、
  不留底）。
- KOL 治理契约相（--phase kol，真副本）：K0 建图（feature 臂 valid）→
  K1 未登记新 feature → feature 臂 invalid + map-update 报失败 →
  K2 登记后有 feature 改动 → 恢复 valid、map-update 成功。
  两个 phase 各自一次前台调用（真机单次 ≤9 分钟）；rows.json 跨 phase
  合并，最后一次运行的末行 `SMOKE PASS` 才算通过。

用法：
  python3 map-contract-smoke-v4.py --gqt <gqt 仓库根> --kol <KOL 检出根> \
      --godot <godot 可执行文件> --work <空目录> [--ref HEAD] \
      [--phase fixture|kol|all]
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROWS = []
P = None          # fixture project
TREE = None       # exported gqt tree
PY = None
ENV = {}
LOGS = None
MAP_REL = Path(".qa-cache") / "attribution-map.json"
CALLS = None
GH_RUN_GLOB = "gherkin/generated/.gqt-run-*"
ROWS_FILE = None


def row(rid, title, ok, detail=""):
    ok = bool(ok)
    ROWS.append((rid, title, ok, detail))
    print(f"{rid} {'PASS' if ok else 'FAIL'}  {title}" + ("" if ok or not detail else f"\n      └ {str(detail)[:400]}"), flush=True)


def save_rows(work):
    doc = {rid: {"title": t, "ok": bool(o), "detail": str(d)[:200]}
           for rid, t, o, d in ROWS}
    path = work / "rows.json"
    merged = {}
    if path.exists():
        try:
            merged = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            merged = {}
    merged.update(doc)
    path.write_text(json.dumps(merged, ensure_ascii=False, indent=1),
                    encoding="utf-8")


def git_archive(repo, ref, dest, paths=()):
    cmd = ["git", "-C", str(repo), "archive", ref, *paths]
    data = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if data.returncode != 0:
        sys.exit(f"git archive failed for {repo}@{ref}: {data.stderr.decode(errors='replace')[:300]}")
    dest.mkdir(parents=True, exist_ok=True)
    subprocess.run(["tar", "-x", "-C", str(dest)], input=data.stdout, check=True)


def build_fixture(work, kol):
    global P
    P = work / "fx" / "proj"
    P.parent.mkdir(parents=True)
    shutil.copytree(TREE / "tests" / "fixtures" / "see1550_forms", P)
    shutil.rmtree(P / "tests", ignore_errors=True)
    shutil.copytree(kol / "addons" / "gut", P / "addons" / "gut")
    shutil.copytree(kol / "addons" / "gqt_gherkin", P / "addons" / "gqt_gherkin")
    shutil.rmtree(P / "addons" / "gqt_gherkin" / "features", ignore_errors=True)
    (P / "addons" / "gqt_gherkin" / "features").mkdir(parents=True)
    (P / "addons" / "gqt_gherkin" / "features" / "demo.feature").write_text(
        "Feature: F\n  Scenario Outline: s\n    Then hp is <left>\n"
        "    # types: <hp>:int, <left>:numeric\n    Examples:\n      | hp | left |\n      | 10 | 7    |\n",
        encoding="utf-8")
    for d in ("src", "data", "tests/a", "tests/b", "tests/fill"):
        (P / d).mkdir(parents=True)
    (P / "src" / "calc_sign.gd").write_text(
        'extends RefCounted\n\n\nfunc sign(x: int) -> int:\n\tif x > 0:\n\t\treturn 1\n\treturn -1\n\n\n'
        'func gate(y: int) -> bool:\n\treturn y > 10\n', encoding="utf-8")
    (P / "data" / "table.csv").write_text("k,v\n1,2\n", encoding="utf-8")
    (P / "tests" / "a" / "test_green.gd").write_text(
        'extends GutTest\n\nconst C = preload("res://src/calc_sign.gd")\n\n\nfunc test_sign_positive():\n'
        '\tassert_eq(C.new().sign(5), 1)\n\n\nfunc test_sign_negative():\n\tassert_eq(C.new().sign(-5), -1)\n\n\n'
        'func test_gate_touch_only():\n\tvar _r = C.new().gate(11)\n', encoding="utf-8")
    (P / "tests" / "b" / "test_red_always.gd").write_text(
        'extends GutTest\n\nconst C = preload("res://src/calc_sign.gd")\n\n\nfunc test_red_always():\n'
        '\tvar _r = C.new().gate(11)\n\tfail_test("always red")\n', encoding="utf-8")
    for i in range(20):
        (P / "tests" / "fill" / f"test_fill_{i:02d}.gd").write_text(
            "extends GutTest\n\n\nfunc test_fill():\n\tassert_eq(1, 1)\n", encoding="utf-8")
    (P / ".gutconfig.json").write_text(json.dumps({
        "dirs": ["res://tests/a/", "res://tests/b/", "res://tests/fill/"],
        "include_subdirs": False, "prefix": "test_"}), encoding="utf-8")
    (P / ".gqt-scope.json").write_text(json.dumps({
        "production": {"include": [{"kind": "dir", "value": "src"}, {"kind": "dir", "value": "data"}]}}),
        encoding="utf-8")
    imp = subprocess.run([args.godot, "--headless", "--import", "--path", str(P)], env=ENV,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=400)
    (LOGS / "fx-import.log").write_bytes(imp.stdout)
    if imp.returncode != 0:
        sys.exit(f"fixture import failed rc={imp.returncode}; see {LOGS / 'fx-import.log'}")


def cli(name, args_, timeout=500, extra_env=None):
    env = dict(ENV)
    env.update(extra_env or {})
    t0 = time.monotonic()
    p = subprocess.run([PY, "-m", "godot_qa_toolkit.cli", *args_], env=env, cwd=str(TREE),
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=timeout)
    (LOGS / f"{name}.stdout").write_text(p.stdout, encoding="utf-8")
    (LOGS / f"{name}.stderr").write_text(p.stderr, encoding="utf-8")
    try:
        doc = json.loads(p.stdout) if p.stdout.strip() else None
    except ValueError:
        doc = None
    s = (doc or {}).get("summary") or {}
    return {"rc": p.returncode, "doc": doc, "s": s, "ok": (doc or {}).get("ok"), "err": s.get("error"),
            "tb": "Traceback" in p.stderr, "wall": time.monotonic() - t0}


def api(code, *argv):
    p = subprocess.run([PY, "-c", code, *argv], env=ENV, cwd=str(TREE), stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE, text=True, timeout=200)
    try:
        return json.loads(p.stdout)
    except ValueError:
        return {"_error": (p.stderr or p.stdout)[-400:]}


def mark():
    return CALLS.stat().st_size if CALLS.exists() else 0


def godot_counts(since):
    if not CALLS.exists() or CALLS.stat().st_size <= since:
        return 0, 0, 0
    with open(CALLS, "rb") as fh:
        fh.seek(since)
        lines = fh.read().decode("utf-8", "replace").splitlines()
    gut = sum(1 for ln in lines if "gut_cmdln.gd" in ln)
    nonbiz = sum(1 for ln in lines if "validator.gd" in ln or "--version" in ln)
    return len(lines), gut, nonbiz


def gut_verdicts(doc):
    return {k: v for k, v in (doc.get("test_verdicts") or {}).items()
            if not k.startswith("gherkin://")}


def invalid_arm_shape(doc, base):
    """决策 25 的地图形态核对（§SPEC-048 起 arms_state.gut_full 允许
    pairs 重算——本夹具零 GUT 重跑的轮次两值相等，逐位相等判据保持）。"""
    bad = []
    gh_state = ((doc.get("arms_state") or {}).get("gherkin") or {})
    if gh_state.get("state") != "invalid" or not gh_state.get("invalid_reason"):
        bad.append(f"arms_state.gherkin={gh_state}")
    if "gherkin" in (doc.get("arms") or {}):
        bad.append("arms.gherkin 仍出场")
    gh_rows = [k for k in (doc.get("test_verdicts") or {}) if k.startswith("gherkin://")]
    if gh_rows:
        bad.append(f"test_verdicts 残留 gherkin 行 {len(gh_rows)} 条")
    if gut_verdicts(doc) != gut_verdicts(base):
        bad.append("GUT 判定行被改动")
    if (doc.get("arms_state") or {}).get("gut_full") != \
            (base.get("arms_state") or {}).get("gut_full"):
        bad.append("arms_state.gut_full 被改动")
    residue = sorted(p.name for p in P.glob(GH_RUN_GLOB))
    if residue:
        bad.append(f"私有 suite 残留 {residue}")
    return bad


def o6_failed(r, expect_mode=None):
    """O-6 失败形态核对：ok=false、exit 1、具名 gherkin 臂 + 地图已更新。"""
    s = r["s"]
    good = (r["ok"] is False and r["rc"] == 1 and not r["tb"]
            and s.get("invalid_arm") == "gherkin"
            and s.get("map_updated") is True
            and bool(s.get("invalid_step")))
    if expect_mode is not None:
        good &= s.get("mode") == expect_mode
    return good


def status():
    return api("import json,sys\nfrom godot_qa_toolkit.mutation.map_contract import status\n"
               "s=status(sys.argv[1], ['src/calc_sign.gd'])\n"
               "print(json.dumps({k:s.get(k) for k in ('present','fresh','would_refresh','reason','factors')}, ensure_ascii=False))",
               str(P))


def read_map():
    return json.loads((P / MAP_REL).read_text(encoding="utf-8"))


def write_map(doc):
    (P / MAP_REL).write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")


def map_bytes():
    return (P / MAP_REL).read_bytes()


def clean_state():
    for rel in (".qa-cache", ".gqt-attr-select", ".gqt-worker"):
        shutil.rmtree(P / rel, ignore_errors=True)
    (P / ".qa-cache").mkdir(parents=True)
    shutil.rmtree(Path(ENV["HOME"]) / ".cache" / "gdtoolkit", ignore_errors=True)


def short(r):
    return f"rc={r['rc']} ok={r['ok']} traceback={r['tb']} err={str(r['err'])[:160]}"


ap = argparse.ArgumentParser()
ap.add_argument("--gqt", required=True)
ap.add_argument("--kol", required=True)
ap.add_argument("--godot", required=True)
ap.add_argument("--work", required=True)
ap.add_argument("--ref", default="HEAD")
ap.add_argument("--phase", default="all", choices=("fixture", "kol", "all"))
args = ap.parse_args()

work = Path(args.work).resolve()
if args.phase == "fixture" or args.phase == "all":
    if work.exists() and any(work.iterdir()):
        sys.exit("--work must not exist or must be empty")
work.mkdir(parents=True, exist_ok=True)
ROWS_FILE = work / "rows.json"
PY = str(Path(sys.executable).resolve())
usersite = subprocess.run([PY, "-m", "site", "--user-site"], stdout=subprocess.PIPE, text=True).stdout.strip()
kol = Path(args.kol).resolve()
for need in ("addons/gut", "addons/gqt_gherkin"):
    if not (kol / need).is_dir():
        sys.exit(f"--kol has no {need}: {kol}")
TREE = work / "tree"
GQT = Path(args.gqt).resolve()
if (GQT / ".git").exists():
    git_archive(GQT, args.ref, TREE)
else:
    (TREE / "src").mkdir(parents=True)
    shutil.copytree(GQT / "src" / "godot_qa_toolkit", TREE / "src" / "godot_qa_toolkit",
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    shutil.copytree(GQT / "tests" / "fixtures" / "see1550_forms", TREE / "tests" / "fixtures" / "see1550_forms")
if not (TREE / "tests" / "fixtures" / "see1550_forms").is_dir():
    sys.exit("exported gqt tree has no tests/fixtures/see1550_forms")
LOGS = work / "logs"
LOGS.mkdir(exist_ok=True)
ENV = {"PATH": "/usr/bin:/bin", "HOME": str(work / "home"), "PYTHONUSERBASE": str(work / "home" / ".local"),
       "XDG_DATA_HOME": str(work / "xdg" / "data"), "XDG_CACHE_HOME": str(work / "xdg" / "cache"),
       "XDG_CONFIG_HOME": str(work / "xdg" / "config"), "XDG_STATE_HOME": str(work / "xdg" / "state"),
       "TMPDIR": str(work / "tmp"), "PYTHONDONTWRITEBYTECODE": "1",
       "PYTHONPATH": os.pathsep.join(x for x in (str(TREE / "src"), usersite) if x),
       "GQT_GODOT_BIN": str(Path(args.godot).resolve())}
for d in ("home", "tmp", "xdg/data", "xdg/cache", "xdg/config", "xdg/state"):
    (work / d).mkdir(parents=True, exist_ok=True)
CALLS = LOGS / "godot-calls.log"
shim = work / "godot-count.sh"
shim.write_text('#!/bin/sh\nprintf \'%s\\n\' "$*" >> "' + str(CALLS) + '"\nexec "'
                + str(Path(args.godot).resolve()) + '" "$@"\n', encoding="utf-8")
shim.chmod(0o755)
ENV["GQT_GODOT_BIN"] = str(shim)
head = subprocess.run(["git", "-C", str(GQT), "rev-parse", "--short", args.ref],
                      stdout=subprocess.PIPE, text=True).stdout.strip() if (GQT / ".git").exists() else "(no git metadata)"
print(f"SMOKE matrix v5 [{args.phase}] — gqt {args.gqt}@{head} | godot {args.godot} | work {work}", flush=True)

if args.phase in ("fixture", "all"):
    kolx = work / "kolx"
    if not kolx.exists():
        kolx.mkdir()
        for need in ("addons/gut", "addons/gqt_gherkin"):
            shutil.copytree(kol / need, kolx / need)
    build_fixture(work, kolx)
    ROOT = ["--project-root", str(P)]
    MU = ["measure", "map-update", *ROOT]
    COV = ["measure", "coverage", "src/calc_sign.gd", *ROOT]
    RISK = ["measure", "risk", "src/calc_sign.gd", *ROOT]
    MUT = ["mutation", "src/calc_sign.gd", *ROOT, "--budget", "2"]

    # ---- A. 冷启动 + 已有新鲜地图时的四个入口 ----
    clean_state()
    r = cli("r01-map-update-cold", MU)
    # O-6 改判：create 产出的地图 feature 臂 invalid（夹具预检必红）→ 报失败
    row("R01", "无地图时 map-update 创建地图（mode=create、O-6 报失败具名 gherkin 臂）、地图文件在场",
        o6_failed(r, "create") and (P / MAP_REL).is_file(), short(r))
    for rid, title, cmd, extra in (("R02", "地图已新鲜：measure coverage 直接成功", COV, lambda r: r["s"].get("attribution_map") == str(P / MAP_REL)),
                                   ("R03", "地图已新鲜：measure risk 直接成功", RISK, lambda r: True),
                                   ("R04", "地图已新鲜：mutation 输出 JSON、mutants=2（退出码不限：夹具有必然存活的变异体）", MUT, lambda r: r["s"].get("mutants") == 2)):
        r = cli(rid.lower() + "-warm", cmd)
        row(rid, title, r["doc"] is not None and r["ok"] is not None and not r["tb"] and (r["ok"] is True if rid != "R04" else r["doc"].get("tool") == "mutation") and extra(r), short(r))
    r = cli("r05-map-update-warm", MU)
    row("R05", "地图已新鲜：map-update 报 mode=fresh、already_fresh=true（本次未续新 → 不触发 O-6）", r["ok"] is True and r["s"].get("mode") == "fresh" and r["s"].get("already_fresh") is True and not r["tb"], short(r))

    # ---- B. 产品改动 → 续新一次 → 各入口直接可用 ----
    prod = P / "src" / "calc_sign.gd"
    keep = prod.read_text(encoding="utf-8")
    prod.write_text(keep + "\n\nfunc probe_add(a: int) -> int:\n\treturn a + 1\n", encoding="utf-8")
    st = status()
    row("B0", "产品文件改动后：status 判不新鲜、给出动作", st.get("fresh") is False and st.get("would_refresh") in ("increment", "full"), st)
    r = cli("r06-mutation-renew", MUT)
    st2 = status()
    row("R06", "mutation 的准备阶段续新一次后照常出 JSON，地图回到新鲜",
        r["doc"] is not None and r["s"].get("mutants") == 2 and not r["tb"] and st2.get("fresh") is True, f"{short(r)} | status after: {st2}")
    for rid, name, cmd in (("R07", "续新后：measure coverage 直接成功", COV), ("R08", "续新后：measure risk 直接成功", RISK)):
        r = cli(name.split("：")[1].split()[0].lower() + "-after-renew", cmd)
        row(rid, name, r["ok"] is True and not r["tb"], short(r))
    r = cli("map-update-after-renew", MU)
    row("R09", "续新后：map-update 报 mode=fresh（不会再续新一次）", r["ok"] is True and r["s"].get("mode") == "fresh" and not r["tb"], short(r))
    prod.write_text(keep, encoding="utf-8")
    r = cli("r10-mutation-restore", MUT)
    row("R10", "产品文件改回：mutation 再续新一次后照常成功", r["doc"] is not None and r["s"].get("mutants") == 2 and not r["tb"] and status().get("fresh") is True, short(r))

    # ---- C. feature 改动：预言与出口形态 ----
    feat = P / "addons" / "gqt_gherkin" / "features" / "demo.feature"
    fkeep = feat.read_text(encoding="utf-8")
    feat.write_text(fkeep.replace("| 10 | 7    |", "| 10 | 8    |"), encoding="utf-8")
    st = status()
    row("R11", "feature 内容改动：本夹具 feature 臂为 invalid → 预言 feature 臂级全量（would_refresh=full），因素以 feature_sha256: changed 开头并带 gherkin_arm_full:",
        st.get("fresh") is False and st.get("would_refresh") == "full"
        and any(str(f).startswith("feature_sha256: changed") for f in st.get("factors") or [])
        and any(str(f).startswith("gherkin_arm_full:") for f in st.get("factors") or []), st)
    pre_c = read_map()
    residue0 = sorted(p.name for p in P.glob(GH_RUN_GLOB))
    mk = mark()
    r = cli("r12-mutation-feature-leg", MUT)
    n_a, g_a, p_a = godot_counts(mk)
    map_a = read_map()
    r2 = cli("r12-map-update-feature-leg", MU)
    feat.write_text(fkeep.replace("| 10 | 7    |", "| 10 | 9    |"), encoding="utf-8")
    mk = mark()
    r3 = cli("r12b-map-update-feature-renew", MU)
    n_b, g_b, p_b = godot_counts(mk)
    map_b = read_map()
    mk = mark()
    rc = cli("r12c-mutation-control", MUT)
    n_c, g_c, p_c = godot_counts(mk)
    shape_a, shape_b = invalid_arm_shape(map_a, pre_c), invalid_arm_shape(map_b, pre_c)
    fresh_c = status().get("fresh")
    row("R12", "feature 改动触发续新（feature 臂级全量、预检红）：feature 臂记 invalid、其行事实与判定不出场；GUT 臂原样继承、续新零业务 Godot 进程；"
              "mutation 照常出结果（mutants=2）；map-update 已新鲜时报 ok=true（R12 的 r2），本次续新的 map-update 按 O-6 报失败且地图已更新（r3）；地图回到新鲜",
        not residue0
        and r["doc"] is not None and not r["tb"] and r["s"].get("mutants") == 2
        and r2["doc"] is not None and not r2["tb"] and r2["ok"] is True and r2["s"].get("already_fresh") is True
        and o6_failed(r3, "full")
        and g_b == 0 and n_b == p_b and (n_a - p_a) == (n_c - p_c)
        and not shape_a and not shape_b and fresh_c is True,
        f"起点残留 {residue0} | mutation: {short(r)} | map-update(已新鲜): {short(r2)} | map-update(续新): {short(r3)} s={r3['s']} | "
        f"godot mutation={n_a}/{p_a} 续新={n_b}(gut={g_b})/{p_b} 对照={n_c}/{p_c} | 形态① {shape_a} 形态② {shape_b}")
    feat.write_text(fkeep, encoding="utf-8")

    # ---- D. 契约自洽：判不新鲜的任何原因，prepare 都必须自己修好 ----
    restore = cli("d-map-update-restore", MU)
    row("R12d", "feature 改回原文后再续新一次：O-6 报失败（本次产物 feature 臂 invalid）、地图已更新并回到新鲜（heal 往返方向也自洽）",
        o6_failed(restore) and status().get("fresh") is True, f"{short(restore)} | status: {status()}")
    keepmap = read_map()
    doc = dict(keepmap); doc.pop("feature_sha256", None); write_map(doc)
    st = status()
    mk = mark()
    r = cli("r13-map-update-missing-feature-key", MU)
    n_d, g_d, p_d = godot_counts(mk)
    after = read_map()
    shape_d = invalid_arm_shape(after, keepmap)
    row("R13", "地图缺 feature_sha256 键：status 报 would_refresh=full；map-update 只重建 feature 臂（业务 Godot 进程 0）——臂记 invalid（O-6 报失败）、GUT 臂原样继承；地图已更新并回到新鲜、键补上",
        st.get("fresh") is False and st.get("would_refresh") == "full" and o6_failed(r, "full")
        and status().get("fresh") is True and "feature_sha256" in after
        and g_d == 0 and n_d == p_d and not shape_d,
        f"status: {st} | {short(r)} s={r['s']} | godot 调用={n_d}(gut={g_d})/非业务={p_d} | 形态 {shape_d}")
    write_map(keepmap); doc = dict(keepmap); doc.pop("test_verdicts", None); write_map(doc)
    st = status()
    r = cli("r14-map-update-no-verdict-table", MU)
    after = read_map()
    row("R14", "地图新鲜但缺 test_verdicts：status 判不新鲜、报 full；map-update 全量重建（O-6 报失败、地图已更新）后回到新鲜、表在场",
        st.get("fresh") is False and st.get("would_refresh") == "full" and o6_failed(r) and status().get("fresh") is True and "test_verdicts" in after and not r["tb"], f"status: {st} | {short(r)}")
    feat.write_text(fkeep.replace("| 10 | 7    |", "| 10 | 8    |"), encoding="utf-8")
    doc = dict(keepmap); doc.pop("test_verdicts", None); write_map(doc)
    st = status()
    r = cli("r14b-map-update-missing-table-and-feature-drift", MU)
    after = read_map()
    row("R14b", "缺判定表且 feature 同时有漂移：status 报 would_refresh=full；map-update 按预言全量自愈（O-6 报失败、地图已更新）——表在场、地图回到新鲜",
        st.get("fresh") is False and st.get("would_refresh") == "full" and any(str(f).startswith("feature_sha256: changed") for f in st.get("factors") or [])
        and o6_failed(r, "full") and "test_verdicts" in after and status().get("fresh") is True and not r["tb"],
        f"status: {st} | {short(r)}")
    feat.write_text(fkeep, encoding="utf-8")
    plugin_cfg = P / "addons" / "gut" / "plugin.cfg"
    plugin_keep = plugin_cfg.read_text(encoding="utf-8")
    doc = dict(keepmap); doc.pop("feature_sha256", None); write_map(doc)
    assert "version=" in plugin_keep, plugin_keep
    plugin_cfg.write_text(plugin_keep.replace("version=", "version=0.", 1), encoding="utf-8")
    st = status()
    mk = mark()
    rb = cli("r13b-map-update-missing-key-gut-version", MU)
    nb, gb, pb = godot_counts(mk)
    after_b = read_map()
    plugin_cfg.write_text(plugin_keep, encoding="utf-8")
    row("R13b", "地图缺 feature_sha256 键 + GUT 插件版本变化：status 报 full；map-update 做两臂全量（GUT 进程 > 0，O-6 报失败、地图已更新），不降级为只重建 feature 臂；地图回到新鲜、键补上",
        st.get("fresh") is False and st.get("would_refresh") == "full" and o6_failed(rb) and not rb["tb"]
        and gb > 0 and nb > pb and "feature_sha256" in after_b
        and (after_b.get("report_recipe_hash") != keepmap.get("report_recipe_hash")),
        f"status: {st} | {short(rb)} s={rb['s']} | godot 调用={nb}(gut={gb})/非业务={pb}")
    doc = dict(keepmap); doc.pop("feature_sha256", None); write_map(doc)
    new_prod = P / "src" / "probe_added.gd"
    new_prod.write_text("extends RefCounted\n\n\nfunc added(x: int) -> int:\n\treturn x * 2\n", encoding="utf-8")
    st = status()
    mk = mark()
    rc_ = cli("r13c-map-update-missing-key-new-prod-file", MU)
    nc, gc, pc = godot_counts(mk)
    after_c = read_map()
    new_prod.unlink()
    row("R13c", "地图缺 feature_sha256 键 + 新增生产文件：status 报 full；map-update 做两臂全量（GUT 进程 > 0，O-6 报失败、地图已更新），新文件进目标面被测量；地图回到新鲜",
        st.get("fresh") is False and st.get("would_refresh") == "full" and o6_failed(rc_) and not rc_["tb"]
        and gc > 0 and nc > pc and "src/probe_added.gd" in (after_c.get("target_files") or [])
        and "src/probe_added.gd" in (after_c.get("file_sha256") or {}),
        f"status: {st} | {short(rc_)} s={rc_['s']} | godot 调用={nc}(gut={gc})/非业务={pc} | target_files={after_c.get('target_files')}")
    write_map(keepmap)
    doc = json.loads(json.dumps(keepmap))
    inc = dict(doc.get("increment") or {}); inc["gherkin_dropped_features"] = sorted(set((inc.get("gherkin_dropped_features") or []) + ["zz_probe"])); doc["increment"] = inc
    tv = dict(doc.get("test_verdicts") or {}); tv["gherkin://feature/zz_probe::s::1"] = {"verdict": "green", "classification": "pre_existing"}; doc["test_verdicts"] = tv
    write_map(doc)
    st = status()
    r = cli("r15-map-update-dropped-residue", MU)
    after = read_map()
    row("R15", "视图构造失败（已删 feature 的判定残留）：status 判不新鲜；map-update 重建（O-6 报失败、地图已更新）后回到新鲜、残留消失",
        st.get("fresh") is False and o6_failed(r) and status().get("fresh") is True and not any("zz_probe" in k for k in (after.get("test_verdicts") or {})) and not r["tb"], f"status: {st} | {short(r)}")

    # ---- G. C3-R33a 新判据行（自包含：各自还原触达的文件与状态） ----
    # G1（§SPEC-046a）：新增非脚本生产内容 → content_new → 两臂全量
    new_csv = P / "data" / "probe_new.csv"
    new_csv.write_text("k,v\n9,9\n", encoding="utf-8")
    st = status()
    row("G1", "§SPEC-046a 新增非脚本生产内容：status 预言 full、reason=new_prod_file_fallback（不再落 increment_not_eligible）",
        st.get("would_refresh") == "full" and st.get("reason") == "new_prod_file_fallback", st)
    new_csv.unlink()

    # G2（§SPEC-046b）：删除无测试触达的生产 .gd → prod_removed 增量、零 GUT
    helper = P / "src" / "untouched_helper.gd"
    helper.write_text("extends RefCounted\n\n\nfunc idle() -> int:\n\treturn 0\n", encoding="utf-8")
    r = cli("g2-register", MU)
    if status().get("fresh") is not True:
        sys.exit(f"G2 setup failed: register renewal did not land: {short(r)} | status: {status()}")
    helper.unlink()
    st = status()
    mk = mark()
    r = cli("g2-delete-renew", MU)
    n_g2, gut_g2, p_g2 = godot_counts(mk)
    after = read_map()
    row("G2", "§SPEC-046b 删除无测试触达的生产 .gd：status 预言 increment；map-update 增量续新（业务 Godot 进程 0、mode=increment、O-6 报失败但地图已更新）；目标面/哈希/探针面剔除该文件",
        st.get("would_refresh") == "increment" and o6_failed(r, "increment")
        and gut_g2 == 0 and n_g2 == p_g2
        and "src/untouched_helper.gd" not in (after.get("target_files") or [])
        and "src/untouched_helper.gd" not in (after.get("file_sha256") or {})
        and "src/untouched_helper.gd" not in (after.get("instrumentable_lines") or {})
        and status().get("fresh") is True,
        f"status: {st} | {short(r)} s={r['s']} | godot={n_g2}(gut={gut_g2})/非业务={p_g2}")

    # G3（§SPEC-046d）：真·归不了类 → error、零 Godot、地图字节不变
    stray = P / "notes.xyz"
    stray.write_text("stray\n", encoding="utf-8")
    before_g3 = map_bytes()
    mk = mark()
    st = api("import json,sys\nfrom godot_qa_toolkit.mutation.map_contract import status\n"
             "s=status(sys.argv[1], [sys.argv[2]])\n"
             "print(json.dumps({k:s.get(k) for k in ('fresh','would_refresh','reason')},"
             " ensure_ascii=False))", str(P), str(stray))
    r = api("import json,sys\nfrom godot_qa_toolkit.mutation.map_contract import refresh\n"
            "try:\n    refresh(sys.argv[1], [sys.argv[2]], timeout_s=60)\n"
            "    print(json.dumps({'raised': None}))\n"
            "except Exception as e:\n    print(json.dumps({'raised': type(e).__name__,"
            " 'msg': str(e)[:300]}))\n", str(P), str(stray))
    n_g3b, gut_g3b, p_g3b = godot_counts(mk)
    stray.unlink()
    row("G3", "§SPEC-046d 真·归不了类（盘上非四类，显式 files 进变更面）：status would_refresh=error、reason 含 increment_not_eligible 与路径；refresh 具名失败；零业务 Godot 进程（--version 探测不计）、地图字节不变",
        st.get("would_refresh") == "error"
        and "increment_not_eligible" in str(st.get("reason")) and "notes.xyz" in str(st.get("reason"))
        and r.get("raised") == "MapContractError" and "increment_not_eligible" in str(r.get("msg"))
        and gut_g3b == 0 and n_g3b == p_g3b and map_bytes() == before_g3,
        f"status: {st} | raised: {r} | godot={n_g3b}(gut={gut_g3b})/非业务={p_g3b}")

    # G4（§SPEC-047）：GUT 增量腿「没跑成」→ 续新作废
    victim = P / "tests" / "fill" / "test_fill_03.gd"
    victim_keep = victim.read_text(encoding="utf-8")
    victim.write_text(victim_keep + "\nfunc broken(:\n", encoding="utf-8")
    st = status()
    before_g4 = map_bytes()
    r = cli("g4-void", MU)
    void_msg = f"{r.get('err')}|{(r['doc'] or {}).get('failures')}"
    after_bytes = map_bytes()
    # 「修好」= 语法修掉但内容仍与基线不同（漂移保留 → 下一次自动重做）
    victim.write_text(victim_keep + "\n# repaired: syntax fixed\n", encoding="utf-8")
    st_victim = status()
    r2 = cli("g4-redo", MU)
    redo_map = read_map()
    redo_fill_rows = {k: v.get("verdict")
                      for k, v in (redo_map.get("test_verdicts") or {}).items()
                      if "fill_03" in k}
    row("G4", "§SPEC-047 GUT 没跑成（Parse error 零执行证据）→ 续新作废：具名失败（arm=gut_full、脚本、形态）、地图字节不变、判定不出红行；修好后下一次自动重做（mode=increment、重跑面正确、零红行、地图新鲜）",
        r["ok"] is False and r["rc"] == 1 and not r["tb"]
        and "gut_full" in void_msg and "test_fill_03.gd" in void_msg
        and "zero_execution_evidence" in void_msg
        and after_bytes == before_g4
        and st_victim.get("fresh") is False
        and o6_failed(r2, "increment")
        and status().get("fresh") is True
        and all(v != "red" for v in redo_fill_rows.values())
        and (redo_map.get("increment") or {}).get("rerun_scripts") == ["test_fill_03.gd"],
        f"void: {short(r)} err={str(r.get('err'))[:200]} | redo: {short(r2)} s={r2['s']} | "
        f"fill03 rows={redo_fill_rows} rerun={(redo_map.get('increment') or {}).get('rerun_scripts')}")

    # G5（§SPEC-047）：超时 → 按名排除（partial）
    slow = P / "tests" / "fill" / "test_slow_probe.gd"
    slow.write_text("extends GutTest\n\n\nfunc test_slow():\n\tawait get_tree().create_timer(30.0).timeout\n",
                    encoding="utf-8")
    r = cli("g5-timeout", ["measure", "map-update", "--timeout", "8", *ROOT])
    after_g5 = read_map()
    gut_state = (after_g5.get("arms_state") or {}).get("gut_full") or {}
    slow.unlink()
    r_clean = cli("g5-cleanup", MU)   # 删除剔除簿记轮，恢复地图自洽
    row("G5", "§SPEC-047 超时：该脚本按名进 arms_state.gut_full.excluded_tests、partial=true，续新完成（地图新鲜、其判定不出行、其余照常）；出口形态 = O-6 具名失败（本夹具 feature 臂恒 invalid，rc=1 属 O-6 而非超时失败）",
        r["rc"] == 1 and not r["tb"] and o6_failed(r)
        and gut_state.get("partial") is True
        and "test_slow_probe.gd" in (gut_state.get("excluded_tests") or [])
        and "res://tests/fill/test_slow_probe.gd::test_slow" not in (after_g5.get("test_verdicts") or {})
        and r_clean["rc"] == 1 and status().get("fresh") is True,
        f"{short(r)} s={r['s']} | gut_state={gut_state} | cleanup: {short(r_clean)}")

    # G6（§SPEC-048）：两臂臂状态块同一张表（pairs 重算）——选有归属边
    # 的脚本（test_red_always 触达 calc_sign.gd，1 对），删除后 pairs -1
    victim6 = P / "tests" / "b" / "test_red_always.gd"
    v6_keep = victim6.read_text(encoding="utf-8")
    before_g6 = read_map()
    base_pairs = ((before_g6.get("arms") or {}).get("gut_full") or {}).get("pairs")
    victim6.unlink()
    r = cli("g6-drop", MU)
    after_g6 = read_map()
    pairs_after = ((after_g6.get("arms") or {}).get("gut_full") or {}).get("pairs")
    state_pairs = ((after_g6.get("arms_state") or {}).get("gut_full") or {}).get("pairs")
    victim6.write_text(v6_keep, encoding="utf-8")
    r2 = cli("g6-restore", MU)
    after_g6b = read_map()
    pairs_back = ((after_g6b.get("arms") or {}).get("gut_full") or {}).get("pairs")
    state_pairs_back = ((after_g6b.get("arms_state") or {}).get("gut_full") or {}).get("pairs")
    row("G6", "§SPEC-048 两臂臂状态块同一张表：增量后 arms_state.gut_full.pairs == arms.gut_full.pairs（删除剔除后 -1、恢复后回到基线值）",
        o6_failed(r) and o6_failed(r2) and status().get("fresh") is True
        and pairs_after == base_pairs - 1 and state_pairs == pairs_after
        and pairs_back == base_pairs and state_pairs_back == pairs_back,
        f"base={base_pairs} after={pairs_after}/{state_pairs} back={pairs_back}/{state_pairs_back} | "
        f"drop: {short(r)} | restore: {short(r2)}")

    # G7（§SPEC-049 O-1）：坏地图按创建重建、不留底
    (P / MAP_REL).write_text("{ not json", encoding="utf-8")
    r = cli("g7-o1-rebuild", MU)
    cache_files = sorted(p.name for p in (P / ".qa-cache").iterdir())
    leftovers = [n for n in cache_files
                 if "renew-tmp" in n or n.endswith((".bak", ".orig"))]
    try:
        json.loads((P / MAP_REL).read_text(encoding="utf-8"))
        parseable = True
    except ValueError:
        parseable = False
    row("G7", "§SPEC-049 O-1 坏地图（坏 JSON）：map-update 按创建原子重建（mode=create）、不留备份/临时文件、重建后可解析并回到新鲜（O-6 随建图产物报失败）",
        o6_failed(r, "create") and parseable and not leftovers
        and status().get("fresh") is True,
        f"{short(r)} s={r['s']} | qa-cache={cache_files}")

    # ---- V. C3-R33b 新判据行（自包含） ----
    # V1（§SPEC-050 GUT 腿）：基线绿→本轮红的脚本触发不插桩对照。
    # L-A4 规避：先铺 25 对「生产文件 + 触达测试」把有归属边脚本面扩到
    # >40（否则单脚本修改恒走 rerun_surface_too_large 全量回退，取不到
    # 增量路径）。铺底后 map-update 一次（O-6 报失败、地图已更新）。
    prod_v1 = P / "src" / "calc_sign.gd"
    keep_v1 = prod_v1.read_text(encoding="utf-8")
    (P / "tests" / "fill").mkdir(parents=True, exist_ok=True)
    for i in range(40):
        (P / "src" / f"fill_prod_{i:02d}.gd").write_text(
            f"extends RefCounted\n\n\nfunc v() -> int:\n\treturn {i}\n",
            encoding="utf-8")
        (P / "tests" / "fill" / f"test_fillb_{i:02d}.gd").write_text(
            f'extends GutTest\n\nconst F{i} = preload("res://src/'
            f'fill_prod_{i:02d}.gd")\n\n\nfunc test_fillb():\n'
            f"\tassert_eq(F{i}.new().v(), {i})\n", encoding="utf-8")
    r = cli("v1-base", MU)
    if status().get("fresh") is not True:
        sys.exit(f"V1 setup failed: {short(r)} | status: {status()}")
    # 反转 sign 语义：test_sign_positive 基线绿 → 本轮红
    prod_v1.write_text(keep_v1.replace("return 1", "return -1"),
                       encoding="utf-8")
    st = status()
    mk = mark()
    r = cli("v1-comparison-renew", MU)
    n_v1, gut_v1, p_v1 = godot_counts(mk)
    after_v1 = read_map()
    ledger_v1 = after_v1.get("increment") or {}
    cmp_entry = ledger_v1.get("gut_uninstrumented") or {}
    # 对照后：无插桩同样红（确定性 fixture）→ 保持原分类、无草稿
    v1_green = (after_v1.get("test_verdicts") or {}).get(
        "res://tests/a/test_green.gd::test_sign_positive") or {}
    prod_v1.write_text(keep_v1, encoding="utf-8")
    r_clean = cli("v1-cleanup", MU)
    row("V1", "§SPEC-050 GUT 腿对照（L-A4 规避：>20 归属边脚本面）：基线绿→本轮红的脚本触发不插桩 GUT 对照（业务 Godot 进程 = 重跑面 + 对照脚本），台账 `gut_uninstrumented` 在场；对照红（确定性 fixture）→ 保持红分类；修好后地图自洽",
        st.get("fresh") is False and st.get("would_refresh") == "increment"
        and r["rc"] == 1 and o6_failed(r)
        and bool(cmp_entry) and "test_green.gd" in cmp_entry
        and gut_v1 >= 3
        and v1_green.get("verdict") == "red"
        and v1_green.get("classification") != "suspected_intolerant"
        and r_clean["rc"] == 1 and status().get("fresh") is True,
        f"st={st} | {short(r)} s={r['s']} | cmp={ {k: (sorted(v) if isinstance(v, list) else v) for k, v in cmp_entry.items() if k != 'executions'} } | "
        f"godot={n_v1}(gut={gut_v1})/非业务={p_v1} | verdict={v1_green} | cleanup: {short(r_clean)}")

    # V2（§SPEC-050）：无新红 → 台账键缺席 = 零对照进程
    helper_v2 = P / "tests" / "fill" / "test_fill_11.gd"
    keep_v2 = helper_v2.read_text(encoding="utf-8")
    helper_v2.write_text(keep_v2 + "\n# touched v2\n", encoding="utf-8")
    r = cli("v2-no-new-red", MU)
    after_v2 = read_map()
    cmp_v2 = (after_v2.get("increment") or {}).get("gut_uninstrumented")
    helper_v2.write_text(keep_v2, encoding="utf-8")
    r_clean = cli("v2-cleanup", MU)
    row("V2", "§SPEC-050 无新红：测试改动（不触产物语义）→ 台账 `gut_uninstrumented` 键缺席 = 零对照进程",
        r["rc"] == 1 and o6_failed(r) and cmp_v2 is None
        and status().get("fresh") is True,
        f"{short(r)} | cmp={cmp_v2}")

    # V3（§SPEC-055）：显式传入内容未变的在指纹文件 → fresh
    st = api("import json,sys\nfrom godot_qa_toolkit.mutation.map_contract import status\n"
             "s=status(sys.argv[1], ['data/table.csv'])\n"
             "print(json.dumps({k:s.get(k) for k in ('fresh','would_refresh','factors')}, ensure_ascii=False))",
             str(P))
    row("V3", "§SPEC-055 显式传入、内容未变、已在指纹 → status fresh（不触发全量回退）",
        st.get("fresh") is True and st.get("would_refresh") is None, st)

    # V4（§SPEC-051）：轮数旋钮——repeats 由 --gherkin-repeats 参数给，
    # 真机进程计数由 coverage/risk 入口（带 gherkin 臂）验证默认 1 遍。
    # （自适应行为由单元钉住；真机 wire 通过 map-update 默认路径计数。）
    mk = mark()
    r = cli("v4-default-reps", COV)
    n_v4, gut_v4, p_v4 = godot_counts(mk)
    row("V4", "§SPEC-051 默认遍数 1：feature 臂 acceptance 面默认 1 遍（真机 gherkin GUT 进程 = 1 共享组 × 1），命令成功",
        r["ok"] is True and not r["tb"] and gut_v4 <= 2,  # gut_full 1 + gherkin 1
        f"{short(r)} | godot={n_v4}(gut={gut_v4})/非业务={p_v4}")

    # ---- E/F（v3 逐字保留：R16–R19） ----
    neg = [("mutation --attribution-map", ["mutation", "src/calc_sign.gd", *ROOT, "--attribution-map", "x.json", "--dry-run"]),
           ("mutation --no-attribution-auto", ["mutation", "src/calc_sign.gd", *ROOT, "--no-attribution-auto", "--dry-run"]),
           ("measure run --test-attribution-out", ["measure", "run", str(P / "src"), "--recipe", "/nonexistent.json", "--out", str(work / "r.json"), "--test-attribution-out", str(work / "a.json")]),
           ("measure map-update --baseline", ["measure", "map-update", *ROOT, "--baseline", "x.json"])]
    bad = []
    for title, cmd in neg:
        r = cli("neg-" + title.replace(" ", "-").replace("--", ""), cmd, timeout=120)
        if not (r["rc"] == 2 and "unrecognized arguments" in (LOGS / ("neg-" + title.replace(" ", "-").replace("--", "") + ".stderr")).read_text(encoding="utf-8")):
            bad.append(f"{title}: rc={r['rc']}")
    r = cli("neg-env-ignored", COV, extra_env={"GQT_ATTRIBUTION_MAP": "/nonexistent/map.json"})
    row("R16", "已退役的四个参数都是 argparse 用法错（exit 2）；环境变量 GQT_ATTRIBUTION_MAP 被无视、命令照常用项目地图",
        not bad and r["ok"] is True and r["s"].get("attribution_map") == str(P / MAP_REL), f"{bad} | env: {short(r)}")
    extra = cli("map-update-legacy-args", ["measure", "map-update", *ROOT, "--baseline", "x.json", "--out", "y.json", "--recipe", "r.json", "--changed", "c", "src/calc_sign.gd"], timeout=120)
    row("R17", "map-update 不再接收 roots / --baseline / --out / --recipe / --changed", extra["rc"] == 2, f"rc={extra['rc']}")
    ok_rounds = 0
    for _ in range(10):
        clean_state()
        procs = [subprocess.Popen([PY, "-m", "godot_qa_toolkit.cli", *COV], env=ENV, cwd=str(TREE),
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for _ in range(2)]
        outs = [p.communicate(timeout=400) for p in procs]
        good = True
        for p, (out, err) in zip(procs, outs):
            try:
                good &= p.returncode == 0 and json.loads(out).get("ok") is True
            except ValueError:
                good = False
            good &= "Traceback" not in err and "FileExistsError" not in err
        ok_rounds += int(good)
    row("R18", "同 HOME、冷 gdtoolkit 缓存、两个 measure coverage 并发 ×10 轮：双方 rc=0、零 traceback", ok_rounds == 10, f"{ok_rounds}/10")
    clean_state()
    holder = subprocess.Popen([PY, "-c", "import fcntl,sys,time\nf=open(sys.argv[1],'a+')\nfcntl.flock(f.fileno(),fcntl.LOCK_EX)\ntime.sleep(8)\n",
                               str(P / ".qa-cache" / "probe-rw.lock")])
    time.sleep(1.0)
    r = cli("r19-lock-wait", COV)
    holder.wait()
    row("R19", "插桩锁被占 8 秒：建图排队等待后成功（墙钟 ≥ 7 秒）", r["ok"] is True and r["wall"] >= 7 and not r["tb"], short(r) + f" wall={r['wall']:.1f}s")
    save_rows(work)

if args.phase in ("kol", "all"):
    # ---- K. KOL 治理契约相（真副本、真 Godot） ----
    kolcopy = work / "kolcopy"
    if not kolcopy.exists():
        shutil.copytree(kol, kolcopy, symlinks=True,
                        ignore=shutil.ignore_patterns(".git"))
    KP = kolcopy
    KROOT = ["--project-root", str(KP)]
    KMU = ["measure", "map-update", *KROOT]

    def kstatus():
        return api("import json,sys\nfrom godot_qa_toolkit.mutation.map_contract import status\n"
                   "s=status(sys.argv[1], [])\n"
                   "print(json.dumps({k:s.get(k) for k in ('fresh','would_refresh')}, ensure_ascii=False))",
                   str(KP))

    def kmap():
        return json.loads((KP / MAP_REL).read_text(encoding="utf-8"))

    feats = KP / "addons" / "gqt_gherkin" / "features"
    probe = feats / "governance_probe.feature"
    ledger_path = KP / "acceptance" / "v0_states.json"

    r = cli("k0-kol-map-build", KMU, timeout=560)
    gh0 = ((kmap().get("arms_state") or {}).get("gherkin") or {})
    row("K0", "KOL 治理契约基线：map-update 建图/续新后地图新鲜、feature 臂 valid（全部 feature 已登记）",
        r["rc"] == 0 and kstatus().get("fresh") is True and gh0.get("state") == "valid",
        f"{short(r)} s={r['s']} | gh_state={gh0.get('state')}")

    # 探针 feature 取已知可编译的真实 KOL feature 内容（决策 19），仅
    # 换文件名（键 = governance_probe）；K1 未登记、K2 登记后改注释再续新
    probe_src = feats / "save_roundtrip.feature"
    probe_body = probe_src.read_text(encoding="utf-8")
    probe.write_text(probe_body, encoding="utf-8")
    gut_before = gut_verdicts(kmap())
    r = cli("k1-unregistered", KMU, timeout=560)
    m1 = kmap()
    gh1 = ((m1.get("arms_state") or {}).get("gherkin") or {})
    row("K1", "KOL 治理契约：未登记新 feature → feature 臂 invalid（P2 台账失配）+ map-update 按 O-6 报失败（具名 gherkin、地图已更新、GUT 判定保留、地图新鲜）",
        o6_failed(r) and gh1.get("state") == "invalid"
        and bool(gh1.get("invalid_reason")) and "governance_probe" in str(gh1.get("invalid_reason"))
        and "governance_probe" in (m1.get("feature_sha256") or {})
        and "governance_probe" not in gut_verdicts(m1)
        and gut_verdicts(m1) == gut_before
        and kstatus().get("fresh") is True,
        f"{short(r)} s={r['s']} | reason={str(gh1.get('invalid_reason'))[:160]}")

    ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
    ledger.setdefault("states", {}).setdefault("gherkin", {})[
        "governance_probe"] = "SEE-1656 冒烟 K2 登记位"
    ledger_path.write_text(json.dumps(ledger, ensure_ascii=False, indent=1),
                           encoding="utf-8")
    probe.write_text(probe_body + "\n# SEE-1656 K2: content change after registration\n",
                     encoding="utf-8")
    r = cli("k2-registered-recover", KMU, timeout=560)
    m2 = kmap()
    gh2 = ((m2.get("arms_state") or {}).get("gherkin") or {})
    row("K2", "KOL 治理契约：登记后有 feature 改动 → 下一次续新恢复 feature 臂 valid、map-update 成功（ok=true）、地图新鲜",
        r["ok"] is True and r["rc"] == 0 and not r["tb"]
        and gh2.get("state") == "valid"
        and kstatus().get("fresh") is True,
        f"{short(r)} s={r['s']} | gh_state={gh2.get('state')}")
    probe.unlink()
    save_rows(work)

# ---- 汇总（合并两 phase 的 rows.json） ----
merged = {}
if ROWS_FILE and ROWS_FILE.exists():
    try:
        merged = json.loads(ROWS_FILE.read_text(encoding="utf-8"))
    except ValueError:
        merged = {}
for rid, title, ok, _d in ROWS:
    merged[rid] = {"title": title, "ok": bool(ok), "detail": ""}
expected = [f"R{n:02d}" for n in range(1, 20) if n not in ()] + \
    ["B0", "R12d", "R13b", "R13c", "R14b",
     "G1", "G2", "G3", "G4", "G5", "G6", "G7",
     "V1", "V2", "V3", "V4",
     "K0", "K1", "K2"]
missing = [rid for rid in expected if rid not in merged]
failed = [rid for rid, v in sorted(merged.items()) if not v.get("ok")]
print(f"rows: {len(merged)} | missing: {missing} | failed: {failed}")
print("SMOKE", "PASS" if not failed and not missing else "FAIL")
sys.exit(0 if not failed and not missing else 1)
