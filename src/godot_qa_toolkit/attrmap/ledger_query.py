"""SEE-1805 §SPEC-007/008：公开查询——``line_to_features``（按行查覆盖
它的测试与 feature；过期显式标出、保留数据不拒查；裁定⑦ 夹具窗口单列）
与 ``select_tests``（R5：选中脚本、过期未补记录、每条选择来源；I-A/I-B
不变量闭环）。

依赖：ledger_store / ledger_key（单向链尾）；旧图回退只读
``map_source.read_map_doc_soft`` 与 ``map_fresh.assert_map_fresh`` 公开
函数（map_fresh 不回指本模块，无环；map_source 无 map_contract 回接；
S6：不裸调 map_path/load_map）。"""

from __future__ import annotations

from pathlib import Path

from godot_qa_toolkit.attrmap import ledger_key as lk
from godot_qa_toolkit.attrmap import ledger_store as ls

FEATURES_REL_PREFIX = "addons/gqt_gherkin/features/"


def _get(doc, key):
    """缺安全读取（不设默认）：``(doc or {}).get(key)``。"""
    return (doc or {}).get(key)


def _of(doc, key) -> dict:
    """缺安全字典读取：``(doc or {}).get(key) or {}``。"""
    return _get(doc, key) or {}


def _seq(doc, key) -> tuple:
    """缺安全序列读取：``(doc or {}).get(key) or ()``。"""
    return _get(doc, key) or ()


# ───────────────── line_to_features（裁定⑦） ─────────────────


def _empty_result(rel: str, line: int) -> dict:
    return {"rel": str(rel), "line": int(line), "tests": [],
            "features": [], "script_windows": [], "expired_tests": [],
            "expired_features": [], "expired_script_windows": [],
            "stale": False, "gherkin_stale": False, "details": []}


def _feature_key_of_record(rec: dict) -> "str | None":
    key = rec.get("feature_key")
    if key:
        return str(key)
    from godot_qa_toolkit.map_facts import gherkin_feature_of

    return gherkin_feature_of(str(rec.get("identity")))


def _hit_identity(rec, rel, line) -> "str | None":
    """记录 ``lines`` 命中 ``(rel, line)`` → 身份；未命中 None。"""
    by_rel = _of(rec, "lines")
    if str(rel) not in by_rel:
        return None
    if int(line) not in {int(v) for v in by_rel.get(str(rel)) or []}:
        return None
    return str(rec.get("identity"))


def _absorb_candidate(rec, expired, out) -> None:
    """H-4：主列表收全部命中记录（保留数据），过期项**额外**进
    ``expired_*``（「保留同时显式标出」，D11）。"""
    ident = str(rec.get("identity"))
    if rec.get("lane") == ls.LANE_SCRIPT:
        out["script_windows"].append(ident)
        if expired:
            out["expired_script_windows"].append(ident)
        return
    out["tests"].append(ident)
    key = _feature_key_of_record(rec)
    if key:
        out["features"].append(key)
        if expired:
            out["expired_features"].append(key)
    if expired:
        out["expired_tests"].append(ident)


def _scan_candidates(root, rel, line, sha_cache, provider_cache, deps,
                     out) -> None:
    """逐记录：命中 → 失配判过期 → 分类；Gherkin 过期标 ``gherkin_stale``。"""
    for rec in ls.current_records(root):
        ident = _hit_identity(rec, rel, line)
        if ident is None:
            continue
        mm = lk.record_mismatches(root, rec, decl_deps=deps,
                                  sha_cache=sha_cache,
                                  provider_cache=provider_cache)
        expired = bool(mm)
        _absorb_candidate(rec, expired, out)
        if rec.get("arm") == ls.ARM_GHERKIN and expired:
            out["gherkin_stale"] = True
        if expired:
            out["details"].extend(mm)


def _dedupe_and_stale(out) -> None:
    """主列表去重排序；``stale`` = 任一 expired_* 非空。"""
    for key in ("tests", "features", "script_windows",
                "expired_tests", "expired_features",
                "expired_script_windows"):
        out[key] = sorted(set(out[key]))
    out["stale"] = bool(out["expired_tests"]
                        or out["expired_features"]
                        or out["expired_script_windows"])


def _ledger_candidates(root: str, rel: str, line: int,
                       sha_cache: dict, provider_cache: dict,
                       deps) -> dict:
    out = _empty_result(rel, line)
    _scan_candidates(root, rel, line, sha_cache, provider_cache, deps, out)
    _dedupe_and_stale(out)
    return out


def _unusable_details(kind, reason) -> list:
    """整体不可用/缺席/失配的具名 details 形状。"""
    return [{"identity": None, "kind": kind, "file": None, "reason": reason}]


def _load_usable_map(root, out):
    """``read_map_doc_soft`` + ``assert_map_fresh``（公开函数）判整体
    新鲜；不可用/缺席/失配时填 ``out``（具名 details、整体 stale 且保留
    数据不拒查）并返回 None。"""
    from godot_qa_toolkit.map_error_types import BaselineSourceError
    from godot_qa_toolkit.attrmap.map_fresh import assert_map_fresh
    from godot_qa_toolkit.attrmap.map_source import SelectionError, read_map_doc_soft

    try:
        path, doc = read_map_doc_soft(root)
    except SelectionError as e:
        out["stale"] = True
        out["details"] = _unusable_details("map_unusable", str(e))
        return None
    if not path:
        out["stale"] = True
        out["details"] = _unusable_details("map_missing", "map_missing")
        return None
    try:
        assert_map_fresh(root, doc, [])
    except BaselineSourceError as e:
        out["stale"] = True
        out["details"] = _unusable_details("map_factor", str(e))
    return doc


def _rel_line_hit(by_rel, rel, line) -> bool:
    """``(rel, line)`` 是否落在行表条目内。"""
    return int(line) in {int(v) for v in (by_rel or {}).get(str(rel), [])}


def _map_hits(arm, rel, line, tests, script_windows) -> None:
    """旧图 GUT 臂行/夹具两表命中。"""
    for ident, by_rel in _of(arm, "test_to_lines").items():
        if _rel_line_hit(by_rel, rel, line):
            tests.add(str(ident))
    for ident, by_rel in _of(arm, "script_to_lines").items():
        if _rel_line_hit(by_rel, rel, line):
            script_windows.add(str(ident))


def _feature_add(ident, features) -> None:
    """身份 → feature 键入集（无键身份跳过）。"""
    from godot_qa_toolkit.map_facts import gherkin_feature_of

    key = gherkin_feature_of(str(ident))
    if key:
        features.add(key)


def _map_gherkin_hits(gh_arm, rel, line, tests, features) -> None:
    """旧图 Gherkin 臂命中（feature 键随测试入集）。"""
    for ident, by_rel in _of(gh_arm, "test_to_lines").items():
        if not _rel_line_hit(by_rel, rel, line):
            continue
        tests.add(str(ident))
        _feature_add(ident, features)


def _expired_fill(out, tests, features, script_windows) -> None:
    """H-4：整体失配时命中项同时进 ``expired_*``（保留主列表不删除）。"""
    if out["stale"]:
        out["expired_tests"] = sorted(tests)
        out["expired_features"] = sorted(features)
        out["expired_script_windows"] = sorted(script_windows)


def _legacy_fallback(root: str, rel: str, line: int) -> dict:
    """无账本回退：``read_map_doc_soft`` + ``assert_map_fresh``（公开
    函数）判整体新鲜；失配整体 stale 且保留数据不拒查。"""
    out = _empty_result(rel, line)
    doc = _load_usable_map(root, out)
    if doc is None:
        return out
    arm = _of(_of(doc, "arms"), "gut_full")
    gh_arm = _of(_of(doc, "arms"), "gherkin")
    tests: set = set()
    features: set = set()
    script_windows: set = set()
    _map_hits(arm, rel, line, tests, script_windows)
    _map_gherkin_hits(gh_arm, rel, line, tests, features)
    out["tests"] = sorted(tests)
    out["features"] = sorted(features)
    out["script_windows"] = sorted(script_windows)
    _expired_fill(out, tests, features, script_windows)
    return out


def _normalize_rel_arg(root: str, rel) -> str:
    """M-3：``rel`` 归一为仓相对 rel——``res://`` 剥前缀；绝对路径
    resolve 后相对项目根（不在项目内抛 ``ValueError``）；其余按仓相对
    原样。"""
    raw = str(rel)
    if raw.startswith("res://"):
        return raw[len("res://"):]
    p = Path(raw)
    if p.is_absolute():
        try:
            return str(p.resolve().relative_to(Path(root).resolve()))
        except ValueError:
            raise ValueError(
                f"rel {rel!r} is outside the project root "
                f"{root}") from None
        except OSError as e:
            raise ValueError(f"rel {rel!r} cannot be resolved: {e}") from e
    return raw


def _normalize_line_arg(line) -> int:
    """M-3：``line`` 必须是非布尔正整数，否则 ``ValueError``。"""
    if isinstance(line, bool) or not isinstance(line, int) or line <= 0:
        raise ValueError(
            f"line must be a positive integer, got {line!r}")
    return line


def line_to_features(project_root, rel, line) -> dict:
    """按行查覆盖它的测试与 feature（D11 新增公开查询）：方法行事实口径
    ``tests``/``features`` 收全部命中记录，过期项同时进 ``expired_*``
    显式标出（保留数据不拒查）；夹具窗口 ``script_windows``/
    ``expired_script_windows`` 单列；Gherkin 记录过期时
    ``gherkin_stale`` 标出。账本不存在回退现行整图门。S1：共享局部
    sha/provider 缓存。M-3：``rel`` 归一（res:// 绝对/仓相对）、``line``
    非布尔正整数校验。"""
    root = str(Path(project_root).resolve())
    rel_n = _normalize_rel_arg(root, rel)
    line_n = _normalize_line_arg(line)
    if ls.read_heads(root) is None:
        return _legacy_fallback(root, rel_n, line_n)
    sha_cache: dict = {}
    provider_cache: dict = {}
    deps = ls.load_decl_deps(root)
    return _ledger_candidates(root, rel_n, line_n, sha_cache,
                              provider_cache, deps)


# ───────────────── select_tests（R5） ─────────────────


def _normalize_changed(root: str, changed_files) -> "list[str]":
    rels: "list[str]" = []
    for raw in (changed_files if changed_files is not None else []):
        p = Path(str(raw))
        if p.is_absolute():
            try:
                rel = str(p.resolve().relative_to(Path(root)))
            except ValueError:
                rel = str(raw)
        else:
            rel = str(raw).removeprefix("res://")
        rels.append(rel)
    return sorted(set(rels))


def _script_res(ident: str, feature_path: "str | None" = None) -> str:
    """记录 → 执行脚本身份（裁定⑦ res:// 键）：GUT 取身份脚本段；
    Gherkin 取 ``res://<feature_path>``。"""
    if str(ident).startswith("gherkin://"):
        if feature_path:
            return "res://" + str(feature_path)
        return str(ident)
    return str(ident).partition("::")[0]


def _changed_or_none(root, changed_files) -> "list[str] | None":
    """changed_files 归一（None 语义保留＝不按变更集过滤）。"""
    if changed_files is None:
        return None
    return _normalize_changed(root, changed_files)


def _sorted_sources(sources) -> dict:
    """sources 键序化输出。"""
    return {s: sorted(v) for s, v in sorted(sources.items())}


def select_tests(project_root, changed_files=None, *,
                 include_declared=True, include_static=True,
                 env_subkey_provider=None) -> dict:
    """选测接口（D13/D6 前置）：返回三键 ``scripts``（res:// 排序）、
    ``expired_unfilled``（因本次变更过期记录 identity 排序）、``sources``
    ({script: sorted 来源}，来源 ∈ record/declared/static)。

    I-A：``expired_unfilled`` 每条记录的脚本都在 ``scripts``；I-B：因
    变更集文件失配（或声明列表变化）的当前记录都在 ``expired_unfilled``
    （指针悬空的旧指针不入选——对象缺席由读门入口
    ``collect_ledger_record_mismatches`` 具名 ``object_missing`` 披露）。
    ``static``/``declared`` 只在 ``scripts`` 上只增不减并入。S1：共享
    局部 sha/provider/gd_index。各扫描段以本函数作用域内的闭包实现
    （捕获本批共享缓存与 ``_add``）。"""
    from godot_qa_toolkit import gdself

    root = str(Path(project_root).resolve())
    sha_cache: dict = {}
    provider_cache: dict = {}
    deps = ls.load_decl_deps(root)
    changed_rels = _changed_or_none(root, changed_files)
    heads = ls.read_heads(root)
    scripts: set = set()
    sources: dict = {}
    expired: set = set()
    index = None  # H-3：共享索引按需建（无账本静态轨同样可用）

    def _add(script_res: str, source: str) -> None:
        scripts.add(script_res)
        sources.setdefault(script_res, set()).add(source)

    def _relevant(rec) -> bool:
        mm = lk.record_mismatches(root, rec, decl_deps=deps,
                                  env_subkey_provider=env_subkey_provider,
                                  sha_cache=sha_cache,
                                  provider_cache=provider_cache)
        if changed_rels is None:
            return bool(mm)
        for m in mm:
            if m.get("file") in changed_rels \
                    or m.get("reason") == "declared_changed":
                return True
        return False

    def _record_scan() -> None:
        for rec in ls.current_records(root):
            if not _relevant(rec):
                continue
            expired.add(str(rec.get("identity")))
            _add(_script_res(str(rec.get("identity")),
                             rec.get("feature_path")), ls.SOURCE_RECORD)

    def _feature_add(rel) -> None:
        if rel.startswith(FEATURES_REL_PREFIX) \
                and (Path(root) / rel).is_file():
            _add("res://" + rel, ls.SOURCE_RECORD)

    def _gd_add(rel) -> None:
        if not rel.endswith(".gd") or not (Path(root) / rel).is_file():
            return
        info = index["files"].get(("res://" + rel).casefold())
        if info and info.get("gut_test"):
            _add("res://" + rel, ls.SOURCE_RECORD)

    def _changed_script_scan() -> None:
        # 改/增测试脚本与 .feature 自身：经共享索引的 gut_test 终端
        # 标记判 GUT 可执行（公开判据；无 measurement 反向 import）
        nonlocal index
        for rel in changed_rels:
            if rel.endswith(".feature"):
                _feature_add(rel)
                continue
            _gd_add(rel)

    def _declared_scan() -> None:
        for key, rels in _of(deps, "deps").items():
            if any(str(r) in set(changed_rels) for r in (rels or ())):
                _add(_script_res(str(key)), ls.SOURCE_DECLARED)

    def _static_scan() -> None:
        nonlocal index
        if index is None:
            index = gdself.build_index(root)  # H-3：无账本按需建一次
        for rel in changed_rels:
            result = gdself.query_consumers(
                root, "res://" + rel, Path(root) / "tests", index=index)
            for consumer in result.get("consumers") or ():
                c_res = str(consumer.get("res") or "")
                info = index["files"].get(c_res.casefold())
                if info and info.get("gut_test"):
                    _add(c_res, ls.SOURCE_STATIC)

    if heads is not None:
        index = gdself.build_index(root)
        _record_scan()
        if changed_rels:
            _changed_script_scan()
    if changed_rels and include_declared:
        _declared_scan()
    if changed_rels and include_static:
        _static_scan()
    return {"scripts": sorted(scripts),
            "expired_unfilled": sorted(expired),
            "sources": _sorted_sources(sources)}
