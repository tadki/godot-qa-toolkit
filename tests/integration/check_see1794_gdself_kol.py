#!/usr/bin/env python3
"""SEE-1804 §SPEC-005：KOL 真实数据只读核对（gdself 索引扩展与查询）。

产品侧用被测树的 gdself（build_index / query_consumers / query_targets）；
期望侧全部由本脚本独立扫描取证，不取用 gqt 产品的枚举/扫描路径。四项：

1. ``resources/economy/DT_Economy.csv``：独立扫描到的引用方全部出现在
   第 1 跳消费者里，且带 ``path`` 来源；
2. ``autoload/player_session.gd``：独立解析列 0 常量声明与
   ``load(常量名)`` 调用点，数量须为 8；每条解析路径在磁盘上存在、
   在该源 ``query_targets`` 结果里带 ``const`` 来源，且
   ``query_consumers`` 第 1 跳含 ``player_session.gd``；
3. 模拟删除：``.gqt-scope.json`` 生产目录下有独立扫描路径引用方的
   ``.gd``，按路径排序取前 3 个；从内存索引摘掉节点后查询，第 1 跳
   消费者非空且包含独立扫描到的引用方（不删盘上文件）；
4. ``scenes/ui/like_heart/like_heart.tscn``：``query_targets`` 含挂载
   脚本（在索引、kind 为 ``gd``）与全部 ``ext_resource`` 路径。

期望引用方限定在索引可见的源文件内（``.gd/.tscn/.tres``，不含点开头
目录）。零写入自证：运行前后对 ``project.godot``、两个配置文件与全部
``.gd/.tscn/.tres`` 比较 (相对路径, 大小, mtime_ns)，不一致即失败。

用法：python3 tests/integration/check_see1794_gdself_kol.py --project-root <KOL 只读副本>
退出码：0 = 四项全过；1 = 有失配；2 = 用法错误。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from godot_qa_toolkit.gdself import (  # noqa: E402
    build_index,
    query_consumers,
    query_targets,
)

CSV_ANCHOR = "res://resources/economy/DT_Economy.csv"
SESSION_ANCHOR = "res://autoload/player_session.gd"
SCENE_ANCHOR = "res://scenes/ui/like_heart/like_heart.tscn"
SOURCE_SUFFIXES = (".gd", ".tscn", ".tres")
_FINGERPRINT_SUFFIXES = (".gd", ".tscn", ".tres")
_FINGERPRINT_FILES = ("project.godot", ".gutconfig.json", ".gqt-scope.json")


# ---- 独立扫描（期望侧；不 import gqt 产品扫描路径） ---------------------------


def strip_line_comments(text: str) -> str:
    """逐行剥 ``#`` 注释（引号内的 ``#`` 不算：先走串态）。"""
    out: list[str] = []
    for line in text.splitlines(keepends=True):
        buf: list[str] = []
        quote: "str | None" = None
        i, n = 0, len(line)
        while i < n:
            c = line[i]
            if quote is not None:
                if c == "\\" and i + 1 < n:
                    buf.append(line[i:i + 2])
                    i += 2
                    continue
                if c == quote:
                    quote = None
                buf.append(c)
            elif c in "\"'":
                quote = c
                buf.append(c)
            elif c == "#":
                break
            else:
                buf.append(c)
            i += 1
        out.append("".join(buf))
    return "".join(out)


def scan_res_literals(text: str) -> list[str]:
    """全部 res:// 开头的字符串字面量值（单双引号，剥注释后）。"""
    values: list[str] = []
    for m in re.finditer(r'"([^"\n]*)"|\'([^\'\n]*)\'',
                         strip_line_comments(text)):
        value = m.group(1) if m.group(1) is not None else m.group(2)
        if value.startswith("res://"):
            values.append(value)
    return values


def scan_tscn_ext_resources(text: str) -> list[str]:
    """``ext_resource`` 行里全部 ``path="res://…"`` 值（含非脚本资源）。"""
    values: list[str] = []
    for line in text.splitlines():
        if "ext_resource" not in line:
            continue
        for value in re.findall(r'path="([^"]+)"', line):
            if value.startswith("res://"):
                values.append(value)
    return values


def scan_const_strings(text: str) -> dict:
    """列 0 ``const 名字 = 单个字符串字面量``（``: String =``/``:=``）。"""
    table: dict = {}
    for line in strip_line_comments(text).splitlines():
        m = re.match(
            r"^const\s+([A-Za-z_]\w*)\s*(?::\s*[A-Za-z_]\w*)?\s*(?::=|=)\s*"
            r"(?:\"([^\"]*)\"|'([^']*)')\s*$", line)
        if m:
            table[m.group(1)] = m.group(2) if m.group(2) is not None \
                else m.group(3)
    return table


def scan_load_const_names(text: str) -> list[str]:
    """``load(裸常量名)`` / ``preload(裸常量名)`` 的常量名（按出现序）。"""
    stripped = strip_line_comments(text)
    return re.findall(r"\b(?:load|preload)\(\s*([A-Za-z_]\w*)\s*\)",
                      stripped)


def has_dot_dir(rel: str) -> bool:
    """任一目录段以点开头（索引可见性口径与被测实现独立重写）。"""
    return any(part.startswith(".") for part in rel.split("/")[:-1])


def visible_source_files(root: Path) -> list:
    """索引可见的源文件 (path, rel)（.gd/.tscn/.tres，不含点开头目录）。"""
    found: list = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(root).as_posix()
        if has_dot_dir(rel):
            continue
        if path.suffix.casefold() in SOURCE_SUFFIXES:
            found.append((path, rel))
    return found


def literal_referrers(root: Path, res_path: str) -> list[str]:
    """独立扫描：res_path 的字面量引用方（索引可见源文件，rel 排序）。"""
    wanted = res_path.casefold()
    refs: list[str] = []
    for path, rel in visible_source_files(root):
        text = path.read_text(encoding="utf-8", errors="replace")
        if path.suffix.casefold() == ".gd":
            values = scan_res_literals(text)
        else:
            values = scan_tscn_ext_resources(text)
        if wanted in (v.strip().casefold() for v in values):
            refs.append(rel)
    return refs


# ---- 零写入自证 ---------------------------------------------------------------


def fingerprint(root: Path) -> dict:
    """(相对路径, 大小, mtime_ns) 指纹：project.godot、两个配置文件与
    全部 .gd/.tscn/.tres。"""
    snap: dict = {}
    for name in _FINGERPRINT_FILES:
        p = root / name
        if p.is_file():
            st = p.stat()
            snap[name] = (st.st_size, st.st_mtime_ns)
    for path, rel in visible_source_files(root):
        st = path.stat()
        snap[rel] = (st.st_size, st.st_mtime_ns)
    return snap


# ---- 四项核对 -----------------------------------------------------------------


def check_csv(index: dict, root: Path) -> dict:
    refs = literal_referrers(root, CSV_ANCHOR)
    out = query_consumers(str(root), CSV_ANCHOR, Path(root) / "tests",
                          index=index)
    first_hop = {c["res"].casefold(): c["sources"]
                 for c in out["consumers"] if c["depth"] == 1}
    missing = [r for r in refs if ("res://" + r).casefold() not in first_hop]
    no_path = [r for r in refs
               if ("res://" + r).casefold() in first_hop
               and "path" not in first_hop[("res://" + r).casefold()]]
    return {"check": "csv_consumers", "independent_referrers": refs,
            "first_hop_count": len(first_hop), "missing": missing,
            "without_path_source": no_path,
            "ok": bool(refs) and not missing and not no_path}


def check_player_session(index: dict, root: Path) -> dict:
    src = root / "autoload" / "player_session.gd"
    text = src.read_text(encoding="utf-8", errors="replace")
    consts = scan_const_strings(text)
    load_names = scan_load_const_names(text)
    resolved: list = []
    missing_const: list = []
    for name in load_names:
        if name not in consts:
            missing_const.append(name)
            continue
        value = consts[name]
        if value.startswith("res://"):
            resolved.append(value)
    tg = query_targets(str(root), SESSION_ANCHOR, index=index)
    by_res = {t["res"].casefold(): t for t in tg["targets"]}
    problems: list = []
    for value in resolved:
        if not (root / value[len("res://"):]).is_file():
            problems.append({"path": value, "problem": "not_on_disk"})
            continue
        entry = by_res.get(value.casefold())
        if entry is None:
            problems.append({"path": value, "problem": "not_in_targets"})
        elif "const" not in entry["sources"]:
            problems.append({"path": value,
                             "problem": "no_const_source"})
        back = query_consumers(str(root), value, Path(root) / "tests",
                               index=index)
        first = {c["res"].casefold() for c in back["consumers"]
                 if c["depth"] == 1}
        if SESSION_ANCHOR not in first:
            problems.append({"path": value,
                             "problem": "session_not_in_first_hop"})
    return {"check": "player_session_const_loads",
            "const_load_count": len(load_names),
            "expected_const_load_count": 8,
            "resolved_paths": resolved,
            "unresolved_const_names": missing_const,
            "problems": problems,
            "ok": (len(load_names) == 8 and not missing_const
                   and not problems)}


def check_removed(index: dict, root: Path) -> dict:
    prod_dirs: list = []
    try:
        rules = json.loads(
            (root / ".gqt-scope.json").read_text(encoding="utf-8"))
        for entry in (rules.get("production") or {}).get("include") or []:
            if entry.get("kind") == "dir":
                prod_dirs.append(entry["value"].strip("/"))
    except (ValueError, OSError):
        return {"check": "removed_prod_gd", "ok": False,
                "error": "cannot read .gqt-scope.json"}
    prod_gds: list = []
    for path, rel in visible_source_files(root):
        if path.suffix.casefold() != ".gd":
            continue
        top = rel.split("/", 1)[0]
        if top in prod_dirs and "res://" + rel not in (
                CSV_ANCHOR, SESSION_ANCHOR, SCENE_ANCHOR):
            prod_gds.append(rel)
    selected: list = []
    referrer_map: dict = {}
    for rel in sorted(prod_gds):
        refs = literal_referrers(root, "res://" + rel)
        if refs:
            selected.append(rel)
            referrer_map[rel] = refs
        if len(selected) == 3:
            break
    findings: list = []
    for rel in selected:
        pruned = {"root": index["root"], "files": dict(index["files"]),
                  "autoloads": index["autoloads"],
                  "uid_literals": index["uid_literals"],
                  "build_elapsed_s": index["build_elapsed_s"]}
        pruned["files"].pop(("res://" + rel).casefold(), None)
        out = query_consumers(str(root), "res://" + rel,
                              Path(root) / "tests", index=pruned)
        first = {c["res"].casefold() for c in out["consumers"]
                 if c["depth"] == 1}
        missing = [r for r in referrer_map[rel]
                   if ("res://" + r).casefold() not in first]
        findings.append({"target": rel, "first_hop_count": len(first),
                         "expected_referrers": referrer_map[rel],
                         "missing": missing,
                         "ok": bool(first) and not missing})
    return {"check": "removed_prod_gd", "selected": selected,
            "findings": findings,
            "ok": len(selected) == 3 and all(f["ok"] for f in findings)}


def check_scene(index: dict, root: Path) -> dict:
    rel = SCENE_ANCHOR[len("res://"):]
    text = (root / rel).read_text(encoding="utf-8", errors="replace")
    ext_paths = sorted(set(scan_tscn_ext_resources(text)))
    tg = query_targets(str(root), SCENE_ANCHOR, index=index)
    by_res = {t["res"].casefold(): t for t in tg["targets"]}
    missing = [p for p in ext_paths if p.casefold() not in by_res]
    script = "res://scenes/ui/like_heart/like_heart.gd"
    entry = by_res.get(script)
    script_ok = (entry is not None and entry["indexed"]
                 and entry["kind"] == "gd")
    return {"check": "scene_targets",
            "ext_resource_paths": ext_paths,
            "missing": missing,
            "script": {"path": script, "indexed": entry is not None
                       and bool(entry["indexed"]),
                       "kind": entry["kind"] if entry else None},
            "ok": not missing and script_ok}


# ---- 主流程 -------------------------------------------------------------------


def main(argv: "list | None" = None) -> int:
    parser = argparse.ArgumentParser(
        description="SEE-1804 §SPEC-005 KOL 只读核对（gdself 索引扩展）")
    parser.add_argument("--project-root", required=True,
                        help="KOL 只读副本项目根（含 project.godot）")
    args = parser.parse_args(argv)
    root = Path(args.project_root).resolve()
    if not (root / "project.godot").is_file():
        print(f"error: --project-root has no project.godot: {root}",
              file=sys.stderr)
        return 2
    before = fingerprint(root)
    index = build_index(str(root))
    results = [
        check_csv(index, root),
        check_player_session(index, root),
        check_removed(index, root),
        check_scene(index, root),
    ]
    after = fingerprint(root)
    zero_write = before == after
    print(json.dumps({
        "project": str(root),
        "indexed_files": len(index["files"]),
        "results": results,
        "zero_write_self_check": zero_write,
    }, ensure_ascii=False, indent=1))
    ok = zero_write and all(r["ok"] for r in results)
    if not zero_write:
        changed = sorted(set(before) | set(after))
        drifted = [k for k in changed if before.get(k) != after.get(k)]
        print(f"zero-write violation, drifted entries: {drifted[:10]}",
              file=sys.stderr)
    print("SEE1794_KOL_VERDICT:", "passed" if ok else "failed",
          file=sys.stderr)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
