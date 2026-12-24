"""SEE-1805 §SPEC-007/008：公开查询——``line_to_features``（按行查覆盖
它的测试与 feature；过期显式标出、保留数据不拒查；裁定⑦ 夹具窗口单列）
与 ``select_tests``（R5：选中脚本、过期未补记录、每条选择来源；I-A/I-B
不变量闭环）。

依赖：ledger_store / ledger_key（单向链尾）；旧图回退只读
``map_source.load_map`` 与 ``map_fresh.assert_map_fresh`` 公开函数
（map_fresh 不回指本模块，无环；map_source 无 map_contract 回接）。"""

from __future__ import annotations

from pathlib import Path

from . import ledger_key as lk
from . import ledger_store as ls

FEATURES_REL_PREFIX = "addons/gqt_gherkin/features/"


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
    from ..map_facts import gherkin_feature_of

    return gherkin_feature_of(str(rec.get("identity")))


def _ledger_candidates(root: str, rel: str, line: int,
                       sha_cache: dict, provider_cache: dict,
                       deps) -> dict:
    out = _empty_result(rel, line)
    for rec in ls.current_records(root):
        by_rel = rec.get("lines") or {}
        if str(rel) not in by_rel or int(line) not in {
                int(v) for v in by_rel.get(str(rel)) or []}:
            continue
        mm = lk.record_mismatches(root, rec, decl_deps=deps,
                                  sha_cache=sha_cache,
                                  provider_cache=provider_cache)
        expired = bool(mm)
        ident = str(rec.get("identity"))
        if rec.get("lane") == ls.LANE_SCRIPT:
            (out["expired_script_windows"] if expired
             else out["script_windows"]).append(ident)
        else:
            (out["expired_tests"] if expired else out["tests"]).append(
                ident)
            key = _feature_key_of_record(rec)
            if key:
                (out["expired_features"] if expired
                 else out["features"]).append(key)
        if rec.get("arm") == ls.ARM_GHERKIN and expired:
            out["gherkin_stale"] = True
        if expired:
            out["details"].extend(mm)
    for key in ("tests", "features", "script_windows",
                "expired_tests", "expired_features",
                "expired_script_windows"):
        out[key] = sorted(set(out[key]))
    out["stale"] = bool(out["expired_tests"]
                        or out["expired_script_windows"])
    return out


def _legacy_fallback(root: str, rel: str, line: int) -> dict:
    """无账本回退：``load_map`` + ``assert_map_fresh``（公开函数）判整体
    新鲜；失配整体 stale 且保留数据不拒查。"""
    from ..map_errors import BaselineSourceError
    from .map_fresh import assert_map_fresh
    from .map_source import SelectionError, load_map, map_path

    out = _empty_result(rel, line)
    path = map_path(Path(root))
    if not path:
        out["stale"] = True
        out["details"] = [{"identity": None, "kind": "map_missing",
                           "file": None, "reason": "map_missing"}]
        return out
    try:
        doc = load_map(path)
    except SelectionError as e:
        out["stale"] = True
        out["details"] = [{"identity": None, "kind": "map_unusable",
                           "file": None, "reason": str(e)}]
        return out
    try:
        assert_map_fresh(root, doc, [])
    except BaselineSourceError as e:
        out["stale"] = True
        out["details"] = [{"identity": None, "kind": "map_factor",
                           "file": None, "reason": str(e)}]
    arm = (doc.get("arms") or {}).get("gut_full") or {}
    gh_arm = (doc.get("arms") or {}).get("gherkin") or {}
    tests: set = set()
    features: set = set()
    script_windows: set = set()
    for ident, by_rel in (arm.get("test_to_lines") or {}).items():
        if int(line) in {int(v) for v in (by_rel or {}).get(str(rel), [])}:
            tests.add(str(ident))
    from ..map_facts import gherkin_feature_of

    for ident, by_rel in (gh_arm.get("test_to_lines") or {}).items():
        if int(line) in {int(v) for v in (by_rel or {}).get(str(rel), [])}:
            tests.add(str(ident))
            key = gherkin_feature_of(str(ident))
            if key:
                features.add(key)
    for ident, by_rel in (arm.get("script_to_lines") or {}).items():
        if int(line) in {int(v) for v in (by_rel or {}).get(str(rel), [])}:
            script_windows.add(str(ident))
    out["tests"] = sorted(tests)
    out["features"] = sorted(features)
    out["script_windows"] = sorted(script_windows)
    return out


def line_to_features(project_root, rel, line) -> dict:
    """按行查覆盖它的测试与 feature（D11 新增公开查询）：方法行事实口径
    ``tests``/``features``，夹具窗口 ``script_windows``/
    ``expired_script_windows`` 单列；Gherkin 记录过期时
    ``expired_features``/``gherkin_stale`` 显式标出且保留数据。账本不存在
    回退现行整图门。S1：共享局部 sha/provider 缓存。"""
    root = str(Path(project_root).resolve())
    if ls.read_heads(root) is None:
        return _legacy_fallback(root, str(rel), int(line))
    sha_cache: dict = {}
    provider_cache: dict = {}
    deps = ls.load_decl_deps(root)
    return _ledger_candidates(root, str(rel), int(line), sha_cache,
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


def select_tests(project_root, changed_files=None, *,
                 include_declared=True, include_static=True,
                 env_subkey_provider=None) -> dict:
    """选测接口（D13/D6 前置）：返回三键 ``scripts``（res:// 排序）、
    ``expired_unfilled``（因本次变更过期记录 identity 排序）、``sources``
    ({script: sorted 来源}，来源 ∈ record/declared/static)。

    I-A：``expired_unfilled`` 每条记录的脚本都在 ``scripts``；I-B：因
    变更集文件失配（或声明列表变化/指针悬空）的当前记录都在
    ``expired_unfilled``。``static``/``declared`` 只在 ``scripts`` 上只
    增不减并入。S1：共享局部 sha/provider/gd_index。"""
    from .. import gdself

    root = str(Path(project_root).resolve())
    sha_cache: dict = {}
    provider_cache: dict = {}
    deps = ls.load_decl_deps(root)
    changed_rels = (None if changed_files is None
                    else _normalize_changed(root, changed_files))
    heads = ls.read_heads(root)
    scripts: set = set()
    sources: dict = {}
    expired: set = set()

    def _add(script_res: str, source: str) -> None:
        scripts.add(script_res)
        sources.setdefault(script_res, set()).add(source)

    if heads is not None:
        index = gdself.build_index(root)
        for rec in ls.current_records(root):
            mm = lk.record_mismatches(root, rec, decl_deps=deps,
                                      env_subkey_provider=env_subkey_provider,
                                      sha_cache=sha_cache,
                                      provider_cache=provider_cache)
            relevant = False
            if changed_rels is None:
                relevant = bool(mm)
            else:
                for m in mm:
                    if m.get("file") in changed_rels \
                            or m.get("reason") == "declared_changed" \
                            or m.get("kind") == "object_missing":
                        relevant = True
                        break
            if not relevant:
                continue
            expired.add(str(rec.get("identity")))
            _add(_script_res(str(rec.get("identity")),
                             rec.get("feature_path")), ls.SOURCE_RECORD)
        if changed_rels:
            # 改/增测试脚本与 .feature 自身：经共享索引的 gut_test 终端
            # 标记判 GUT 可执行（公开判据；无 measurement 反向 import）
            for rel in changed_rels:
                if rel.endswith(".feature"):
                    if rel.startswith(FEATURES_REL_PREFIX) \
                            and (Path(root) / rel).is_file():
                        _add("res://" + rel, ls.SOURCE_RECORD)
                    continue
                if not rel.endswith(".gd") \
                        or not (Path(root) / rel).is_file():
                    continue
                info = index["files"].get(("res://" + rel).casefold())
                if info and info.get("gut_test"):
                    _add("res://" + rel, ls.SOURCE_RECORD)
    if changed_rels and include_declared:
        for key, rels in (deps.get("deps") or {}).items():
            if any(str(r) in set(changed_rels) for r in (rels or ())):
                _add(_script_res(str(key)), ls.SOURCE_DECLARED)
    if changed_rels and include_static:
        for rel in changed_rels:
            result = gdself.query_consumers(
                root, "res://" + rel, Path(root) / "tests", index=index)
            for consumer in result.get("consumers") or ():
                c_res = str(consumer.get("res") or "")
                info = index["files"].get(c_res.casefold())
                if info and info.get("gut_test"):
                    _add(c_res, ls.SOURCE_STATIC)
    return {"scripts": sorted(scripts),
            "expired_unfilled": sorted(expired),
            "sources": {s: sorted(v) for s, v in sorted(sources.items())}}
