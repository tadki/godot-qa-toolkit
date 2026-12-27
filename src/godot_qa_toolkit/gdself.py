"""SEE-1405 方案二 — GD 自描述正向索引（gdself）。

反向纯文本 grep 的假 0 命中（定案 69/158）源于间接消费不可见：工厂动态
load、autoload 单例、纯数据类转手、场景绑定。gdself 一次扫描全项目构建
``<文件 → 消费者>`` 正向索引，信息源：

- S1 被测 .gd 自身 ``class_name``（case-sensitive 标识符键）
- S2 ``project.godot`` ``[autoload]`` 段——autoload **node 名是消费者侧
  token 词表**（非目标侧身份键；KOL 23/23 node 名与 stem 全不同）
- S3 ``.tscn/.tres`` ``ext_resource`` 绑定（全部 res:// 资源，SEE-1804
  起不再限 .gd——场景挂载的贴图/材质同表，资产节点入闭包图）
- S4 全项目 res:// 字符串字面量 + preload/load 字面量 + 标识符词匹配
  （SEE-1804 起字符串通道不限 load 括号、注释里的不收，且列 0 常量表
  展开 ``load(常量名)``，解析出的路径带 ``const`` 来源）
- dynamic 插值动态 load 识别前缀目录做保守兜底（多算只缩小子集不漏报）

身份键三类：res:// 路径（casefold）/ class_name（case-sensitive）/ stem
（casefold）；匹配前 strip comments/strings（autoload token 例外——
``get_node("EffectManager")`` 的消费形态在字符串里，按 raw 词匹配）。
目标不在索引（CSV 等未收录后缀、已删文件）时身份只剩路径，按路径精确
匹配照常出消费者（SEE-1804），零消费者时的「目标查不了」单列
``unindexed_target`` 原因。间接消费闭包：深度 ≤2 可配 + hub 扇出截断
（单节点消费者 > K 不再下钻，终端 test 命中保留）+ 达 GUT 可执行测试
即停（终端判据 ``gutexec.face.is_gut_executed``，helper/mock 可穿透，
SEE-1804）；uid:// 字面量 v1 不可归因，登记 unresolved 分类。v1 零缓
存：每次查询现场构建（判据：构建成本 < 单轮启动税 5% 则 v2 永不必
要）。正向查询 ``query_targets`` 与第 1 跳互为转置。点开头目录（遗留
临时目录）不进索引。
"""

from __future__ import annotations

import re
import time
from pathlib import Path

from godot_qa_toolkit import gdscan

_EXT_PATH_RE = re.compile(r'\bpath="([^"]+)"')
_GD_SUFFIX = ".gd"
_ASSET_SUFFIXES = (".tscn", ".tres")
_DEFAULT_MAX_DEPTH = 2
_DEFAULT_HUB_FANOUT = 20


def _const_table(nc: str) -> dict:
    """列 0 const 字符串声明 → {名字: 值}。

    findall 对未参与分组返回空串而非 None——``or`` 才能让单引号声明取到
    自己的值（LOW-1，SEE-1804 审查登记）。"""
    return {name: (dq or sq)
            for name, dq, sq in gdscan.CONST_STRING_DECL_RE.findall(nc)}


def _collect_res_literals(nc: str, spans: "list[tuple[int, int]]",
                          lits: list[str]) -> None:
    """通道一：注释之外、``res://`` 开头、不含 ``%`` 的全部字符串字面量
    （单双引号；普通变量/字典/任意调用的实参都算），去重保序入 lits。"""
    for a, b in spans:
        folded = nc[a:b].strip().casefold()
        if folded.startswith("res://") and "%" not in folded \
                and folded not in lits:
            lits.append(folded)


def _dyn_dir_prefix(folded: str) -> str:
    """插值动态 load 的保守前缀目录（多算只缩小子集不漏报）。"""
    prefix = folded.split("%", 1)[0]
    return prefix.rsplit("/", 1)[0] + "/" if "/" in prefix else "res://"


def _classify_load_value(value: str, const_resolved: bool,
                         lits: list[str], dyn_dirs: list[str],
                         const_paths: list[str]) -> None:
    """通道二单值分类：``%`` → 动态前缀目录；``uid://`` → 跳过；其余
    （含 ``user://`` 等兼容形）入 lits；const 解析出的 ``res://`` 路径
    另存 ``const_paths`` 作 ``const`` 来源标记。"""
    folded = value.strip().casefold()
    if "%" in folded:
        dyn_dirs.append(_dyn_dir_prefix(folded))
        return
    if folded.startswith("uid://"):
        return
    if folded not in lits:
        lits.append(folded)
    if const_resolved and folded.startswith("res://") \
            and folded not in const_paths:
        const_paths.append(folded)


def _literal_arg_span(nc: str, spans: "list[tuple[int, int]]",
                      a: int, b: int) -> "str | None":
    """调用点实参区间 [a,b) 内首个完整落在其中的字面量值（无则 None）。"""
    return next((nc[x:y] for x, y in spans if x >= a and y <= b), None)


def _scan_load_calls(nc: str, spans: "list[tuple[int, int]]",
                     consts: dict, lits: list[str], dyn_dirs: list[str],
                     const_paths: list[str]) -> None:
    """通道二：``load``/``preload`` 调用点旧口径——实参以字面量开头时按
    原样分类；实参是列 0 常量名时解析常量值后按 ``const`` 来源分类。"""
    se = gdscan.erase_strings(nc, spans)
    for a, b in gdscan.iter_load_calls(se):
        raw_arg = nc[a:b]
        if raw_arg.lstrip()[:1] in ("\"", "'"):
            lit = _literal_arg_span(nc, spans, a, b)
            if lit is not None:
                _classify_load_value(lit, False, lits, dyn_dirs, const_paths)
        elif gdscan.IDENT_RE.fullmatch(raw_arg.strip()):
            value = consts.get(raw_arg.strip())
            if value is not None:
                _classify_load_value(value, True, lits, dyn_dirs, const_paths)


def _scan_gd(raw: str) -> dict:
    """单文件 .gd 信息面：lits/const_paths/dyn_dirs/词表/class_name。

    路径来源两通道（SEE-1804）：
    - 通道一：注释之外、``res://`` 开头、不含 ``%`` 的全部字符串字面量
      （单双引号；普通变量/字典/任意调用的实参都算）；
    - 通道二：``load``/``preload`` 调用点旧口径——实参以字面量开头时按
      ``%``→动态目录 / ``uid://``→跳过 / 其余→路径 分类（``user://``
      等兼容入表）；实参是列 0 常量名时解析常量值，解析出的 ``res://``
      路径另存 ``const_paths`` 作 ``const`` 来源标记。
    注释（``#`` 起）里的字符串两通道都不收。"""
    nc, spans = gdscan.strip_comments(raw)
    lits: list[str] = []
    dyn_dirs: list[str] = []
    const_paths: list[str] = []
    consts = _const_table(nc)
    _collect_res_literals(nc, spans, lits)
    _scan_load_calls(nc, spans, consts, lits, dyn_dirs, const_paths)
    stripped = gdscan.strip_noise(raw)
    m = gdscan.CLASS_NAME_DECL_RE.search(stripped)
    words_stripped = set(gdscan.IDENT_RE.findall(stripped))
    return {
        "lits": lits,
        "const_paths": const_paths,
        "dyn_dirs": dyn_dirs,
        "words_raw": set(gdscan.IDENT_RE.findall(raw)),
        "words_stripped": words_stripped,
        "words_fold": {w.casefold() for w in words_stripped},
        "class_name": m.group(1) if m else None,
    }


def _scan_asset(raw: str) -> dict:
    """.tscn/.tres 信息面：全部 ext_resource 的 res:// 绑定路径（S3）。

    SEE-1804 扩为全部类型（脚本+贴图+材质…）：「谁引用了某贴图」反查
    与正向查询共用本表；缺 ``path=`` 的行与非 ``res://`` 路径不收。"""
    lits: list[str] = []
    for line in raw.splitlines():
        if "ext_resource" not in line:
            continue
        for path in _EXT_PATH_RE.findall(line):
            folded = path.strip().casefold()
            if folded.startswith("res://"):
                lits.append(folded)
    return {"lits": lits, "const_paths": [], "dyn_dirs": [],
            "words_raw": set(), "words_stripped": set(),
            "words_fold": set(), "class_name": None}


def _parse_autoloads(pg_text: str) -> dict:
    """``[autoload]`` 段 → {node 名: res:// 路径(casefold)}（解析原语单源
    gdscan：容忍形，漂移①——等号空格/行尾注释条目不再漏识）。"""
    return {name: res.casefold()
            for name, res in gdscan.parse_autoloads(pg_text).items()}


def _uid_literal_count(raw: str) -> int:
    return sum(1 for lit in gdscan.RES_LITERAL_RE.findall(raw)
               if lit.strip().casefold().startswith("uid://"))


def build_index(project_root: str) -> dict:
    """全项目一次扫描 → 正向索引（纯内存，v1 零缓存）。

    SEE-1804：点开头目录不收录；每个文件带 ``gut_test`` 终端标记
    （``gutexec.face.is_gut_executed``，与 ``map_decision`` 的选面判据
    同源）。``.gqt-scope.json`` 结构非法时抛 ``ScopeError``（与
    ``classify_changes`` 现行为一致）。"""
    t0 = time.perf_counter()
    root = Path(project_root).resolve()
    files: dict[str, dict] = {}
    autoloads = _parse_autoloads(gdscan.read_project_godot(root))
    uid_literals = 0
    # 函数内延迟依赖：gdself 保持叶位置，不加重 import 图（判据与
    # map_decision._gut_selection 同源）
    from godot_qa_toolkit.gutexec.face import gutconfig_face, is_gut_executed
    from godot_qa_toolkit.measurement.classify import tests_exclude_entries

    gut_face = gutconfig_face(root)
    gut_excluded, _feats = tests_exclude_entries(root)
    for path, rel in gdscan.iter_project_sources(root):
        if gdscan.has_dot_dir(rel):
            continue
        raw = path.read_text(encoding="utf-8", errors="replace")
        if path.suffix.casefold() == _GD_SUFFIX:
            info = _scan_gd(raw)
            info["kind"] = "gd"
            uid_literals += _uid_literal_count(raw)
        else:
            info = _scan_asset(raw)
            info["kind"] = "asset"
        res_key = "res://" + rel.casefold()
        info["res"] = "res://" + rel
        info["stem"] = path.stem.casefold()
        info["gut_test"] = is_gut_executed(rel, gut_face, gut_excluded)
        info["autoload"] = next(
            (name for name, ap in autoloads.items() if ap == res_key), None)
        files[res_key] = info
    return {"root": str(root), "files": files, "autoloads": autoloads,
            "uid_literals": uid_literals,
            "build_elapsed_s": time.perf_counter() - t0}


def _identities(index: dict, res_key: str) -> dict:
    """目标/闭包节点的身份键组（路径 casefold + stem casefold +
    class_name case-sensitive + autoload node 名 case-sensitive）。
    目标不在索引时只有 path（其余 None）——天然只剩路径精确匹配。"""
    info = index["files"].get(res_key, {})
    return {
        "path": res_key,
        "stem": info.get("stem"),
        "class_name": info.get("class_name"),
        "autoload": info.get("autoload"),
    }


def _static_sources(finfo: dict, ident: dict) -> set[str]:
    """静态源命中（path 字面量 / const 解析路径 / class_name / stem /
    autoload token）。const 解析出的路径同时在 lits 里——来源 ``const``
    与 ``path`` 并存（SEE-1804）。"""
    sources: set[str] = set()
    for label, key, words in (
            ("path", ident["path"], finfo["lits"]),
            ("const", ident["path"], finfo["const_paths"]),
            ("class_name", ident.get("class_name"), finfo["words_stripped"]),
            ("stem", ident.get("stem"), finfo["words_fold"]),
            ("autoload", ident.get("autoload"), finfo["words_raw"])):
        if key and key in words:
            sources.add(label)
    return sources


def _dynamic_hit(finfo: dict, ident: dict) -> bool:
    """插值目录兜底：目标 res 路径落在 finfo 的某动态前缀目录下。"""
    return any(ident["path"].startswith(d) for d in finfo["dyn_dirs"])


def _match_sources(finfo: dict, ident: dict) -> tuple[set, bool]:
    """文件 finfo 是否消费 ident 节点；返回 (命中源集合, 是否动态兜底)。

    动态目录兜底只在静态源全 miss 时启用（兜底语义：静态不可解析才
    多算）；autoload token 按 raw 词匹配（消费形态含字符串字面量）。
    """
    sources = _static_sources(finfo, ident)
    if sources:
        return sources, False
    if _dynamic_hit(finfo, ident):
        return {"dynamic"}, True
    return sources, False


def _target_key_of(index: dict, target_res_path: str) -> str:
    """任意形态（fs 路径 / res://）→ 索引键（casefold res://）。"""
    s = str(target_res_path)
    # 前缀判定 case-insensitive：大写 RES:// 是合法 res 形态（路径键
    # casefold 轨），误走 fs 分支会在 relative_to 处 ValueError。
    if s[:6].casefold() == "res://":
        rel = s[6:]
    else:
        rel = str(Path(s).resolve()
                  .relative_to(Path(index["root"])))
    return ("res://" + rel).casefold()


def query_consumers(project_root: str, target_res_path: str,
                    tests_dir: Path,
                    max_depth: int = _DEFAULT_MAX_DEPTH,
                    hub_fanout: int = _DEFAULT_HUB_FANOUT,
                    index: dict | None = None) -> dict:
    """目标 → 消费者查询（闭包 ≤max_depth，hub 扇出截断，GUT 可执行
    测试即停）。

    返回 {target, consumers:[{res, kind, depth, sources}], unresolved:
    {reason, hub_truncated, dynamic_hits, uid_literals}}。reason ∈
    hub_truncated / dynamic_dir / unindexed_target / uid_literal /
    no_tests（仅零消费者时；目标不在索引 → unindexed_target）。
    """
    index = index if index is not None else build_index(project_root)
    target_key = _target_key_of(index, target_res_path)
    consumers, hub_truncated, dynamic_hits = _walk_closure(
        index, target_key, max_depth, hub_fanout)
    return {
        "target": index["files"].get(target_key, {}).get("res", target_key),
        "consumers": consumers,
        "unresolved": {
            "reason": _unresolved_reason(consumers, hub_truncated,
                                         dynamic_hits, index, target_key),
            "hub_truncated": hub_truncated,
            "dynamic_hits": dynamic_hits,
            "uid_literals": index["uid_literals"],
        },
    }


def _indexed_targets(index: dict, source_key: str, finfo: dict,
                     listed: set) -> list[dict]:
    """索引内目标：身份匹配命中的文件（不含源自身），``listed`` 登记已
    列出的键供索引外通道去重。"""
    targets: list[dict] = []
    for key, tinfo in index["files"].items():
        if key == source_key:
            continue
        sources, _dyn = _match_sources(finfo, _identities(index, key))
        if sources:
            targets.append({"res": tinfo["res"], "kind": tinfo["kind"],
                            "indexed": True, "sources": sorted(sources)})
            listed.add(key)
    return targets


def _unindexed_targets(index: dict, finfo: dict, listed: set) -> list[dict]:
    """索引外目标：源的 ``res://`` 路径字面量里不在索引的路径
    （``indexed`` 假、kind None、来源 path/const）。"""
    targets: list[dict] = []
    for folded in finfo["lits"]:
        if not folded.startswith("res://") or folded in listed \
                or folded in index["files"]:
            continue
        sources = ["const", "path"] if folded in finfo["const_paths"] \
            else ["path"]
        targets.append({"res": folded, "kind": None, "indexed": False,
                        "sources": sources})
        listed.add(folded)
    return targets


def query_targets(project_root: str, source_res_path: str,
                  index: dict | None = None) -> dict:
    """源 → 目标正向查询（``query_consumers`` 第 1 跳的转置，纯派生）。

    返回 {source, targets, unresolved}；``targets`` 每项
    {res, kind, indexed, sources}，按 ``res`` 排序、不含源自身。索引内
    目标复用身份匹配（动态目录兜底对称保留）；索引外目标来自源的
    ``res://`` 路径字面量（``indexed`` 假、kind None、来源 path/const）。
    源不在索引时 targets 空、reason ``unindexed_source``，与「什么都不
    引用」（reason None）区分。"""
    index = index if index is not None else build_index(project_root)
    source_key = _target_key_of(index, source_res_path)
    if source_key not in index["files"]:
        return {"source": source_key, "targets": [],
                "unresolved": {"reason": "unindexed_source"}}
    finfo = index["files"][source_key]
    listed: set[str] = set()
    targets = _indexed_targets(index, source_key, finfo, listed)
    targets += _unindexed_targets(index, finfo, listed)
    targets.sort(key=lambda t: t["res"])
    return {"source": finfo["res"], "targets": targets,
            "unresolved": {"reason": None}}


def _expand_node(index: dict, node_ident: dict, depth: int,
                 visited: set, consumers: list, nxt: list,
                 hub_fanout: int) -> "tuple[int, int]":
    """闭包单节点展开：命中消费者入表；单节点消费者 > hub_fanout 时披露
    截断、只下钻被禁止（该节点终端 test 命中保留，生产链不展开）；
    GUT 可执行测试（``gut_test``）是终端（不扩展）。
    返回 (动态兜底命中数, 是否 hub 截断)。"""
    dynamic = 0
    batch = _consume_one_hop(index, node_ident, visited)
    truncated = len(batch) > hub_fanout
    for key, finfo, sources, dyn in batch:
        dynamic += 1 if dyn else 0
        consumers.append({"res": finfo["res"], "kind": finfo["kind"],
                          "depth": depth, "sources": sorted(sources)})
        if not finfo["gut_test"] and not truncated:
            nxt.append((key, _identities(index, key)))
    return dynamic, 1 if truncated else 0


def _walk_closure(index: dict, target_key: str, max_depth: int,
                  hub_fanout: int) -> tuple[list, int, int]:
    """BFS 闭包：返回 (consumers, hub_truncated, dynamic_hits)。

    目标不在索引时身份只剩路径、照样匹配（SEE-1804：未索引目标按路径
    可查）；节点展开见 ``_expand_node``。"""
    consumers: list[dict] = []
    hub_truncated = 0
    dynamic_hits = 0
    visited = {target_key}
    frontier = [(target_key, _identities(index, target_key))]
    for depth in range(1, max_depth + 1):
        nxt: list[tuple[str, dict]] = []
        for _, node_ident in frontier:
            dynamic, truncated = _expand_node(
                index, node_ident, depth, visited, consumers, nxt,
                hub_fanout)
            dynamic_hits += dynamic
            hub_truncated += truncated
        if not nxt:
            break
        frontier = nxt
    return consumers, hub_truncated, dynamic_hits


def _consume_one_hop(index: dict, node_ident: dict,
                     visited: set) -> list[tuple]:
    """单跳扩展：node_ident 的全部消费者（跳过已访问）。"""
    batch: list[tuple] = []
    for key, finfo in index["files"].items():
        if key in visited:
            continue
        sources, dyn = _match_sources(finfo, node_ident)
        if sources:
            visited.add(key)
            batch.append((key, finfo, sources, dyn))
    return batch


def _unresolved_reason(consumers: list, hub_truncated: int, dynamic_hits: int,
                       index: dict, target_key: str) -> str | None:
    """零消费者时的诚实分类（披露优先级：hub > 动态 > 未索引 > uid >
    真无测试）。SEE-1804：目标不在索引（CSV 等未收录后缀、已删文件、
    点开头目录）不再谎报 no_tests，单列 unindexed_target。"""
    if consumers:
        return None
    if hub_truncated:
        return "hub_truncated"
    if dynamic_hits:
        return "dynamic_dir"
    if target_key not in index["files"]:
        return "unindexed_target"
    if index["uid_literals"] and target_key.endswith(_GD_SUFFIX):
        return "uid_literal"
    return "no_tests"
