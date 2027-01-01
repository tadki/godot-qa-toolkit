"""SEE-1805 §SPEC-002/003：记录 key 与按记录过期——五成分 key、R1 收紧
输入超集（生产 .gd 只经探针行覆盖入超集；helper/mock 限非生产非 GUT
可执行 .gd 深度 ≤2；资源只取测试与第 1 层 helper 的非 .gd 目标）、两面
过渡环境子键（裁定⑤）、S1 单次求值共享 sha_cache/provider_cache、按
记录过期与 ``ingest_writeback``（R4 ``full_arms`` 驱动剔除与防洗白）。

依赖：标准库、digest、toolchain_face、gdself、map_errors、
ledger_store（单向链：ledger_store → ledger_key）。耗时摘要只读
``.qa-cache/attr-durations-latest.json`` 数据文件（写入方在 measurement
侧执行腿，无包内 import 边——D3 基线零新增）。"""

from __future__ import annotations

from pathlib import Path

from godot_qa_toolkit import digest
from godot_qa_toolkit.digest import canonical_sha256
from godot_qa_toolkit.map_error_types import MapContractError
from godot_qa_toolkit.attrmap import ledger_store as ls
from godot_qa_toolkit.attrmap.ledger_store import (ARM_GHERKIN, ARM_GUT, DECL_RESERVED_KEY,
                           LANE_SCRIPT, LANE_TEST, PROBE_SOURCE,
                           decl_deps_digest)

MISSING = "missing"
_KEY_BFS_MAX_DEPTH = 2
# SEE-1813 §SPEC-021（DEF-11）：GUT 插件本体不进输入超集——helper BFS 对
# ``addons/gut/`` 下的 .gd 与资源不收集、不穿透。框架身份归 GUT 臂环境
# 子键（配方哈希 plugin.cfg/version.cfg），与「生产 .gd 不进 helper BFS」
# 同类收紧；项目自有 ``addons/``（如 Gherkin harness）照旧是输入。
_GUT_ADDON_PREFIX = "addons/gut/"

# 组装门面（实现单源在 ledger_store；输入摘要/key 计算经延迟 import 回
# 本模块公开名——单向链不破）
make_record = ls.make_record


# ───────────────── key 计算 ─────────────────


def compute_record_key(identity: str, command_shape, input_digests: dict,
                       env_subkey=None,
                       schema_version: str = ls.LEDGER_KEY_VERSION) -> str:
    """五成分 key：结构版本/身份/命令形状/输入摘要/环境子键，排序稳定
    sha256（定案 4.1 组成框架，环境子键结构可扩展）。"""
    return canonical_sha256({
        "v": schema_version,
        "identity": str(identity),
        "command": command_shape,
        "inputs": {str(k): str(v) for k, v in (input_digests or {}).items()},
        "env": env_subkey or {},
    })


def env_subkey_provider(root, arm, lane) -> dict:
    """公开默认实现（SEE-1806 三层子键）：经 toolchain_face 公开薄包装
    取 common + 本臂层；签名不变。"""
    from godot_qa_toolkit.toolchain_face import env_subkeys

    return env_subkeys(str(Path(root).resolve()), arm, lane)


_DEFAULT_ENV_SUBKEY_PROVIDER = env_subkey_provider


def is_default_env_subkey_provider(provider) -> bool:
    """是否为未被替换/打桩的默认 provider（写回批内上下文选择依据）。"""
    return provider is _DEFAULT_ENV_SUBKEY_PROVIDER


def batch_env_subkey(project_root):
    """一轮写回共用的默认环境子键求值上下文（局部状态，无模块级缓存）。"""
    from godot_qa_toolkit.toolchain_face import batch_env_subkeys

    return batch_env_subkeys(str(Path(project_root).resolve()))


# ───────────────── 输入超集（R1）与摘要缓存（S1） ─────────────────


def collect_input_digests(root: str, rels, sha_cache: "dict | None" = None
                          ) -> dict:
    """创建或复用调用方传入的局部 ``sha_cache``：同一文件（含
    ``missing`` 结果）一次求值内只查盘一次、只算一次 sha256（S1）。
    B06d-2：``sha_cache`` 也可以是 ``ledger_cache.ShaCache``（duck-type，
    按 ``mtime_ns`` 与大小判跨调用有效——文件未变复用、变化重算；同批
    内仍是单次查盘）。B06d-2 窄修二（K5/L2）：``ShaCache`` 的读经
    ``digest()`` 收进缓存——读前、读后各取一次状态，不一致不登记，
    「读内容后被改写仍把旧摘要钉在新状态上」的窗口关闭。plain-dict
    缓存行为不变（一次求值内 memoize）。"""
    cache = {} if sha_cache is None else sha_cache
    getter = getattr(cache, "digest", None)
    out: dict = {}
    for raw in rels:
        rel = str(raw)
        if rel in cache:
            out[rel] = cache[rel]
            continue
        if getter is not None:
            out[rel] = getter(rel)
            continue
        p = Path(root) / rel
        val = digest.sha256_file(p) if p.is_file() else MISSING
        cache[rel] = val
        out[rel] = val
    return out


def norm_rel(p) -> str:
    return str(p).removeprefix("res://")


def _script_rel_of(identity: str, feature_path: "str | None") -> str:
    """GUT：身份脚本段（去 ``res://``）；Gherkin：feature 盘上 rel。"""
    ident = str(identity)
    if ident.startswith("gherkin://"):
        if feature_path:
            return norm_rel(feature_path)
        raise MapContractError(
            f"gherkin record input requires feature_path "
            f"(identity={ident})")
    return norm_rel(ident.partition("::")[0])


def _record_script_rel(identity, script_rel, feature_path) -> str:
    """脚本 rel 单源：显式 ``script_rel`` 优先，否则按身份反查。"""
    return _script_rel_of(identity, feature_path) if script_rel is None \
        else norm_rel(script_rel)


def _bfs_classify_gd(t_rel, t_fold, prod_fold, index, helpers) -> bool:
    """helper .gd 分类：生产不收集不穿透（R1）；非 GUT 测试的 .gd 入
    ``helpers`` 并返回 True（可下探）。"""
    if t_fold in prod_fold:
        return False
    info = index["files"].get(("res://" + t_rel).casefold())
    if info and info.get("kind") == "gd" and not info.get("gut_test"):
        helpers.add(t_rel)
        return True
    return False


def _bfs_classify(tgt, visited, prod_fold, index, helpers, assets):
    """单目标分类：返回可下探的 ``res`` 或 None（跳过/资源）。"""
    t_res = str(tgt.get("res") or "")
    t_rel = t_res.removeprefix("res://")
    t_fold = t_rel.casefold()
    if not t_rel or t_fold in visited:
        return None
    if t_rel.startswith(_GUT_ADDON_PREFIX):
        # SEE-1813 §SPEC-021（DEF-11）：.gd 与资源都不收集、
        # 不穿透（不入 visited 亦可——同类目标只会再次跳过）。
        return None
    visited.add(t_fold)
    if not t_res.lower().endswith(".gd"):
        assets.add(t_rel)
        return None
    if _bfs_classify_gd(t_rel, t_fold, prod_fold, index, helpers):
        return t_res
    return None


def _bfs_helpers_assets(root, rel, prod_fold, gd_index):
    """GUT helper/mock BFS（深度 ≤2）：返回 (helpers, assets)。"""
    from godot_qa_toolkit import gdself

    index = gd_index if gd_index is not None else gdself.build_index(root)
    helpers: set = set()
    assets: set = set()
    frontier = [("res://" + rel, 0)]
    visited = {rel.casefold()}
    while frontier:
        node_res, depth = frontier.pop(0)
        result = gdself.query_targets(root, node_res, index=index)
        for tgt in result.get("targets") or ():
            next_res = _bfs_classify(tgt, visited, prod_fold, index,
                                     helpers, assets)
            if next_res is not None and depth + 1 < _KEY_BFS_MAX_DEPTH:
                frontier.append((next_res, depth + 1))
    return helpers, assets


def production_content_rels(root, sha_cache=None) -> set:
    """生产非脚本内容文件 rel 集（SEE-1823 D-001：CSV/资源纳入记录输入
    超集的窄口径来源）；同批共享 ``sha_cache`` 时只扫描一次范围。"""
    from godot_qa_toolkit import toolchain_face

    cache = {} if sha_cache is None else sha_cache
    key = ("__content_rels__",)
    if key not in cache:
        cache[key] = {norm_rel(x)
                      for x in toolchain_face.production_content_files(root)}
    return cache[key]


def _clean_rel_set(items) -> set:
    return {norm_rel(r) for r in (items or ()) if str(r or "").strip()}


def _csv_input_rels(root, script_rel: str, csv_read_rels) -> set:
    """该测试 CSV 读表记录精确集（替代 SEE-1823 全表 CSV 无差别窄口径）。

    ``csv_read_rels`` 显式传入（含空列表）时直接用传入值（批量写回共享内存视图）；
    缺省 ``None`` 时按 ``script_rel`` 查 ``csv_reads.json`` 的 `by_script` 项。
    """
    if csv_read_rels is not None:
        return _clean_rel_set(csv_read_rels)
    from godot_qa_toolkit.attrmap import ledger_csv as lcsv

    by_script = lcsv.load_csv_reads(root).get("by_script") or {}
    return {norm_rel(k) for k in (by_script.get(script_rel) or {})}


def _preload_targets_of(root, rel, content_rels, index) -> set:
    from godot_qa_toolkit import gdself

    res = gdself.query_targets(root, "res://" + rel, index=index)
    out: set = set()
    for tgt in res.get("targets") or ():
        t_rel = norm_rel(tgt.get("res") or "")
        if t_rel and not t_rel.endswith(".gd") \
                and t_rel in content_rels:
            out.add(t_rel)
    return out


def _prod_preload_rels(root, lines, prod_fold, content_rels,
                       gd_index, batch_cache=None) -> set:
    """生产代码 preload/load 的一层内容资源（SEE-1823 D-001 窄口径：
    仅 records ``lines`` 内生产 .gd 的直接静态引用，不继续下钻）。
    §SPEC-074②（迁移派单补充约束二）：按被扫描生产文件路径做批内缓存
    ——同一批写回里同一生产文件的 preload 目标扫描只做一次，每条记录
    再按自己的 ``lines`` 键汇总是各自并集；键 ``(preload, rel)`` 覆盖该
    结果实际依赖的全部输入（content_rels 与索引批内恒定），同一脚本
    两条记录命中不同生产文件时结果各自正确，绝不按脚本键共用。默认
    ``batch_cache=None`` 行为与历史逐字一致。"""
    from godot_qa_toolkit import gdself

    if not lines or not prod_fold:
        return set()
    index = gd_index if gd_index is not None else gdself.build_index(root)
    out: set = set()
    for raw in lines or {}:
        rel = norm_rel(raw)
        if rel.casefold() not in prod_fold:
            continue
        if isinstance(batch_cache, dict):
            key = ("preload", rel)
            if key not in batch_cache:
                batch_cache[key] = _preload_targets_of(root, rel,
                                                       content_rels, index)
            out |= batch_cache[key]
        else:
            out |= _preload_targets_of(root, rel, content_rels, index)
    return out


def _consumer_gds(out_q: dict) -> set:
    return {str(c.get("res") or "").removeprefix("res://")
            for c in out_q.get("consumers") or []
            if str(c.get("res", "")).endswith(".gd")
            and not str(c["res"]).startswith("res://tests/")}


def _consumer_index(root, cache):
    index = cache.get("__gd_index__")
    if index is None:
        from godot_qa_toolkit import gdself

        index = gdself.build_index(root)
        cache["__gd_index__"] = index
    return index


def content_prod_consumers(root, rel, lines, cache=None) -> list:
    """生产内容文件在给定生产行事实里的消费 gd（SEE-1823 D-001：一层
    内容→生产静态引用，相交 records ``lines``）。"""
    lines_t = tuple(sorted(str(k) for k in (lines or {})))
    key = (rel, lines_t)
    cache = {} if cache is None else cache
    if key in cache:
        return cache[key]
    if not lines_t:
        cache[key] = []
        return []
    from godot_qa_toolkit import gdself

    out_q = gdself.query_consumers(
        root, "res://" + rel, Path(root),
        index=_consumer_index(root, cache))
    cache[key] = sorted(_consumer_gds(out_q) & set(lines_t))
    return cache[key]


def _declared_deps_view(decl_deps) -> dict:
    """声明包装视图：空 → ``{}``；带 ``deps`` 包装取内层；其余原样。"""
    if not decl_deps:
        return {}
    return decl_deps.get("deps") if isinstance(decl_deps, dict) \
        and "deps" in decl_deps else (decl_deps or {})


def _declared_rels_of(identity, rel, decl_deps) -> list:
    """声明依赖解析：identity 或 ``res://rel`` 键命名的声明文件列表。"""
    deps = _declared_deps_view(decl_deps)
    declared_rels: list = []
    for key, rels in (deps or {}).items():
        if str(key) in (identity, "res://" + rel):
            declared_rels.extend(norm_rel(r) for r in (rels or ()))
    return declared_rels


def _gut_extra_assets(root, rel, lines, prod_fold, gd_index, sha_cache,
                      csv_read_rels, batch_cache=None,
                      bfs_assets=None) -> set:
    """GUT 记录输入超集资产面：helper BFS 资产 ∪ 该脚本 CSV ∪ 生产
    preload 一层内容资源。§SPEC-074②：``bfs_assets`` 传入调用方已算好
    的 BFS 资产集时不再重跑 BFS（消除批内同脚本双算；调用方交副本，
    本函数复制后合并、不改写来件）；``batch_cache`` 下沉到按生产文件
    的 preload 缓存（见 ``_prod_preload_rels``）。两参缺省（默认）时与
    历史行为逐字一致。"""
    if bfs_assets is not None:
        assets = set(bfs_assets)
    else:
        assets = _bfs_helpers_assets(root, rel, prod_fold, gd_index)[1]
    assets |= _csv_input_rels(root, rel, csv_read_rels)
    assets |= _prod_preload_rels(root, lines, prod_fold,
                                 production_content_rels(root, sha_cache),
                                 gd_index, batch_cache=batch_cache)
    return assets


def _gherkin_csv_superset(identity, csv_read_rels) -> "set[str]":
    """§SPEC-060④/D-008：Gherkin 记录输入含该 feature 读过的 CSV（调用方按
    合并 by_script 给 csv_read_rels）——CSV 内容变 → 输入变 → 记录过期。"""
    if not str(identity).startswith("gherkin://"):
        return set()
    return {norm_rel(str(r)) for r in (csv_read_rels or ()) if str(r).strip()}



def _build_prod_fold(production_rels, cache=None):
    """§SPEC-074①：prod_fold 集合构造（可批内缓存——同一批写回里
    production_rels 恒定，集合只构造一次）。"""
    if isinstance(cache, dict):
        key = ("prod_fold", tuple(sorted(production_rels or ())))
        if key not in cache:
            cache[key] = {norm_rel(p).casefold() for p in (production_rels or ())}
        return cache[key]
    return {norm_rel(p).casefold() for p in (production_rels or ())}


def collect_record_inputs(root, identity, lane, lines, *,
                          script_rel=None, feature_path=None,
                          production_rels=(), gd_index=None,
                          decl_deps=None, sha_cache=None,
                          csv_read_rels=None, batch_cache=None) -> dict:
    """R1 收紧超集 → {rel: sha}（+ ``\\u0000decl_deps`` 保留键）。

    五类来源（定案 4.1 精确定义）：测试脚本本身、helper/mock BFS
    （非生产、非 GUT 可执行、深度 ≤2、生产不收集不穿透）、上次真实跑
    到的生产文件（``lines`` **非空命中**键，空列表 ``[]`` 未命中不计入）、声明依赖文件、测试与第 1 层 helper 的
    静态资源引用；另含生产代码 preload/load 的一层内容资源（如 ``data.tres``）
    与 **csv_reads 中该测试读过的 CSV**（SEE-1807 D17 精确口径，取代
    SEE-1823 把全部生产 CSV 塞入每条 GUT 记录的过渡窄口径，经
    ``csv_read_rels`` 或 ``csv_reads.json`` 按脚本给出）。
    Gherkin 记录不做 suite BFS，取 feature 文件 + 声明 + 行覆盖 + 该 feature
    读过的 CSV（``csv_read_rels``，§SPEC-060④/D-008：调用方按合并 ``by_script``
    给出，CSV 内容变 → 记录过期）。"""
    root = str(Path(root).resolve())
    rel = _record_script_rel(identity, script_rel, feature_path)
    # 定案 4.1「上次跑到的生产文件」= lines 非空命中键：lines 表给全部插桩
    # 文件建键、未命中的值为 []（空列表零命中）；空键若进输入会让改任一
    # 生产文件同时失效全部记录、选择性续新无法收敛。
    hit_lines = {str(k): v for k, v in (lines or {}).items() if v}
    helpers, assets = set(), set()
    cache = batch_cache if isinstance(batch_cache, dict) else None
    prod_fold = _build_prod_fold(production_rels, cache)

    def _cached(key, compute):
        """§SPEC-074②（停点 B 二审第 4 项）：批内缓存——同一批写回里
        同一脚本/同一输入集合的重复计算只算一次；``batch_cache=None``
        （默认）行为与历史逐字一致。键为纯函数的完整输入元组。"""
        if cache is None:
            return compute()
        if key not in cache:
            cache[key] = compute()
        return cache[key]

    if not str(identity).startswith("gherkin://"):
        helpers, assets = _cached(("bfs", rel), lambda: _bfs_helpers_assets(
            root, rel, prod_fold, gd_index))
        extra = _cached(("extra", rel, tuple(sorted(hit_lines)),
                         tuple(sorted(csv_read_rels or ()))),
                        lambda: _gut_extra_assets(root, rel, hit_lines,
                                                  prod_fold, gd_index,
                                                  sha_cache, csv_read_rels,
                                                  batch_cache=cache,
                                                  bfs_assets=assets))
        # 缓存返回的 BFS 资产集不得原地并改：同脚本下一条记录还要用
        # 原集，污染会让不同 hit_lines 的记录串入彼此的 extra 资产。
        assets = set(assets) | extra
    declared_rels = _declared_rels_of(identity, rel, decl_deps)
    csv_superset = _gherkin_csv_superset(identity, csv_read_rels)
    all_rels = ({rel} | helpers | set(hit_lines)
                | set(declared_rels) | assets | csv_superset)
    inputs = collect_input_digests(root, sorted(all_rels),
                                   sha_cache=sha_cache)
    dd_key = ("decl_digest", tuple(sorted(declared_rels)))
    inputs[DECL_RESERVED_KEY] = _cached(dd_key, lambda: decl_deps_digest(sorted(declared_rels)))
    return inputs


# ───────────────── 失配与过期（不截断） ─────────────────


def _default_provider_for(root, provider, provider_cache):
    """默认 provider 在单次读取求值内复用批内上下文（S1 单文件哈希
    ≤1）；打桩/自定义 provider 原样返回（H-1 每槽位恰调一次）。"""
    if provider is not None:
        return provider
    if not is_default_env_subkey_provider(env_subkey_provider):
        return env_subkey_provider
    batch = provider_cache.get("__default_env_batch__")
    if batch is None:
        batch = batch_env_subkey(root)
        provider_cache["__default_env_batch__"] = batch
    return batch


def _current_env(root, record, provider, provider_cache) -> dict:
    provider = _default_provider_for(root, provider, provider_cache)
    key = (str(record.get("arm")), str(record.get("lane")))
    if key not in provider_cache:
        provider_cache[key] = provider(root, *key)
    return provider_cache[key]


def _declared_deps_of(root, decl_deps) -> dict:
    """声明面单源：None 读盘；带 ``deps`` 包装取内层；其余原样。"""
    deps = decl_deps
    if deps is None:
        return ls.load_decl_deps(root).get("deps") or {}
    if isinstance(deps, dict) and "deps" in deps:
        return deps.get("deps") or {}
    return deps or {}


def _declared_rels_for(root, record, decl_deps) -> list:
    deps = _declared_deps_of(root, decl_deps)
    identity = str(record.get("identity"))
    script_res = "res://" + _script_rel_of(identity,
                                           record.get("feature_path"))
    out: list = []
    for key, rels in (deps or {}).items():
        if str(key) in (identity, script_res):
            out.extend(norm_rel(r) for r in (rels or ()))
    return sorted(out)


def _record_input_mismatches(root, record, sha_cache, _item) -> dict:
    """输入面（changed/removed 具名文件）；返回 current 摘要表。"""
    inputs = record.get("input_files") or {}
    file_keys = [k for k in inputs if k != DECL_RESERVED_KEY]
    current = collect_input_digests(root, file_keys, sha_cache=sha_cache)
    for rel in file_keys:
        cur = current.get(rel)
        if cur == MISSING and inputs[rel] != MISSING:
            _item("input", "removed", rel)
        elif cur != inputs[rel]:
            _item("input", "changed", rel)
    return current


def _decl_deps_mismatch(root, record, decl_deps, current, _item) -> dict:
    """声明面：digest 变化具名 ``declared_changed``；返回补齐保留键的
    current（供 key 重算）。"""
    inputs = record.get("input_files") or {}
    if DECL_RESERVED_KEY in inputs:
        declared = _declared_rels_for(root, record, decl_deps)
        if decl_deps_digest(declared) != inputs[DECL_RESERVED_KEY]:
            _item("decl_deps", "declared_changed", None)
            current[DECL_RESERVED_KEY] = decl_deps_digest(declared)
        else:
            current[DECL_RESERVED_KEY] = inputs[DECL_RESERVED_KEY]
    return current


def _flatten_env_leaves(value, prefix="") -> dict:
    """环境子键递归展开为 {点路径: 叶子值}；dict 逐键下钻，空 dict 与
    非 dict 视为叶子。"""
    if not isinstance(value, dict) or not value:
        return {prefix: value} if prefix else {}
    out: dict = {}
    for key, child in value.items():
        path = f"{prefix}.{key}" if prefix else str(key)
        if isinstance(child, dict) and child:
            out.update(_flatten_env_leaves(child, path))
        else:
            out[path] = child
    return out


def _env_digest(value):
    """顶层子字典的规范化摘要（非字典原样返回）：失配条目载荷长度有界。"""
    if isinstance(value, dict):
        return canonical_sha256(value)
    return value


def _emit_top_env_mismatch(rec_env: dict, cur_env: dict, _item) -> None:
    for field in sorted(set(rec_env) | set(cur_env)):
        _item("env_subkey", "env_changed", None, field=field,
              expected=_env_digest(rec_env.get(field)),
              actual=_env_digest(cur_env.get(field)))


def _emit_leaf_env_mismatch(rec_env: dict, cur_env: dict, _item) -> None:
    rec_leaves = _flatten_env_leaves(rec_env)
    cur_leaves = _flatten_env_leaves(cur_env)
    for field in sorted(set(rec_leaves) | set(cur_leaves)):
        if field in rec_leaves and field in cur_leaves \
                and rec_leaves[field] == cur_leaves[field]:
            continue
        _item("env_subkey", "env_changed", None, field=field,
              expected=rec_leaves.get(field), actual=cur_leaves.get(field))


def _env_subkey_mismatch(record, cur_env, _item) -> None:
    """环境子键失配披露：顶层键集不同（如旧两面 → 三层）按顶层键各出
    一条（防逐叶子条目爆炸）；键集相同才逐叶子点路径（不截断）。"""
    rec_env = record.get("env_subkey") or {}
    if not isinstance(rec_env, dict):
        rec_env = {}
    cur_env = cur_env or {}
    if set(rec_env) != set(cur_env):
        _emit_top_env_mismatch(rec_env, cur_env, _item)
    else:
        _emit_leaf_env_mismatch(rec_env, cur_env, _item)


def _key_mismatch(identity, record, current, cur_env, _item) -> None:
    """key 重算不符（不截断）。"""
    key = compute_record_key(identity, record.get("command_shape"),
                             current, env_subkey=cur_env)
    if key != record.get("key"):
        _item("key_mismatch", "key_mismatch", None)


def record_mismatches(root, record, *, decl_deps=None,
                      env_subkey_provider=None, sha_cache=None,
                      provider_cache=None) -> "list[dict]":
    """逐项返回全部失配（不截断）：``input``（changed/removed 具名文件）、
    ``decl_deps``（声明列表变化，file=None）、``env_subkey``（逐叶子
    变化各一条，``field`` 为点路径）、``key_mismatch``（重算 key 不符）。"""
    root = str(Path(root).resolve())
    sha_cache = {} if sha_cache is None else sha_cache
    provider_cache = {} if provider_cache is None else provider_cache
    identity = str(record.get("identity"))
    out: "list[dict]" = []

    def _item(kind, reason, file=None, **extra):
        item = {"identity": identity, "kind": kind, "file": file,
                "reason": reason}
        item.update(extra)
        out.append(item)

    current = _record_input_mismatches(root, record, sha_cache, _item)
    current = _decl_deps_mismatch(root, record, decl_deps, current, _item)
    cur_env = _current_env(root, record, env_subkey_provider,
                           provider_cache)
    _env_subkey_mismatch(record, cur_env, _item)
    _key_mismatch(identity, record, current, cur_env, _item)
    return out


def is_record_fresh(root, record, **kw) -> bool:
    return record_mismatches(root, record, **kw) == []


def fresh_records(project_root, *, arm=None, lane=None, **kw) -> "list[dict]":
    root = str(Path(project_root).resolve())
    sha_cache: dict = {}
    provider_cache: dict = {}
    out = []
    for rec in ls.current_records(root, arm=arm, lane=lane):
        if record_mismatches(root, rec, sha_cache=sha_cache,
                             provider_cache=provider_cache, **kw) == []:
            out.append(rec)
    return out


def expired_records(project_root, *, arm=None, lane=None, **kw) -> "list[dict]":
    root = str(Path(project_root).resolve())
    sha_cache: dict = {}
    provider_cache: dict = {}
    out = []
    for rec in ls.current_records(root, arm=arm, lane=lane):
        if record_mismatches(root, rec, sha_cache=sha_cache,
                             provider_cache=provider_cache, **kw):
            out.append(rec)
    return out


def expired_records_by_file(project_root, rel=None, **kw) -> "list[dict]":
    """按文件只列因该 ``file`` 失配的记录（rel=None 列全部过期记录）；
    缺对象不当新鲜（object_missing 由 collect 入口披露）。"""
    root = str(Path(project_root).resolve())
    sha_cache: dict = {}
    provider_cache: dict = {}
    out = []
    for rec in ls.current_records(root):
        mm = record_mismatches(root, rec, sha_cache=sha_cache,
                               provider_cache=provider_cache, **kw)
        if rel is None:
            if mm:
                out.append(rec)
        elif any(m.get("kind") == "input" and m.get("file") == str(rel)
                 for m in mm):
            out.append(rec)
    return out


def _load_decl_deps_tolerant(root) -> dict:
    """坏声明文件降级空表（读门不因声明文件损坏而崩）。"""
    try:
        return ls.load_decl_deps(root)
    except MapContractError:
        return {"deps": {}}


def load_ledger_records(root, heads) -> "list[dict]":
    """一次装载当前指针指向的全部有效记录（指针表序 method_heads →
    script_heads，各自按身份排序；缺/坏对象不入表，由扫描逐指针具名
    ``object_missing``）。records 一次装载单源：records_state / rerun_plan
    共用同一份，避免每个调用者重复 read_object。"""
    out: "list[dict]" = []
    for table in ("method_heads", "script_heads"):
        for _ident, key in sorted((heads.get(table) or {}).items()):
            obj = ls.read_object(root, key)
            if isinstance(obj, dict):
                out.append(obj)
    return out


def _scan_ledger_heads(root, heads, deps, env_subkey_provider,
                       records=None, sha_cache=None) -> "tuple[list, list]":
    """两类指针全量扫描（S1 落点：唯一局部缓存贯穿全部记录）：缺对象
    具名 ``object_missing``；在册记录逐条失配（完整不截断）。
    ``records`` 为已装载记录列表（``load_ledger_records`` 结果），传入
    时不再逐个 read_object（按身份索引查表）。"""
    sha_cache = {} if sha_cache is None else sha_cache
    provider_cache: dict = {}
    by_ident = None
    if records is not None:
        by_ident = {str(r.get("identity")): r for r in records
                    if isinstance(r, dict)}
    mismatches: "list[dict]" = []
    stale: "list[dict]" = []
    for table, lane in (("method_heads", LANE_TEST),
                        ("script_heads", LANE_SCRIPT)):
        for ident, key in sorted((heads.get(table) or {}).items()):
            if by_ident is not None:
                obj = by_ident.get(str(ident))
            else:
                obj = ls.read_object(root, key)
            if not isinstance(obj, dict):
                mismatches.append({"identity": ident,
                                   "kind": "object_missing",
                                   "file": None,
                                   "reason": "object_missing"})
                stale.append({"identity": ident, "lane": lane,
                              "key": key,
                              "reasons": ["object_missing"]})
                continue
            mm = record_mismatches(root, obj, decl_deps=deps,
                                   env_subkey_provider=env_subkey_provider,
                                   sha_cache=sha_cache,
                                   provider_cache=provider_cache)
            if mm:
                mismatches.extend(mm)
                stale.append({"identity": ident, "lane": lane,
                              "key": key,
                              "reasons": sorted({m["reason"]
                                                 for m in mm})})
    return mismatches, stale


def collect_ledger_record_mismatches(project_root, *,
                                     env_subkey_provider=None,
                                     records=None, heads=None,
                                     sha_cache=None) -> dict:
    """组合读门的账本层入口（S1 落点）：唯一局部 ``sha_cache`` 与
    ``provider_cache`` 贯穿全部记录；返回
    {"fresh", "mismatches"（完整不截断）, "stale_records"}。缺对象指针
    具名 ``object_missing`` 不当中新鲜。``records`` 为已装载记录列表
    （``load_ledger_records`` 结果），传入时不再逐个 read_object；
    ``sha_cache`` 可由调用方传入以在同一求值内跨阶段复用摘要。"""
    root = str(Path(project_root).resolve())
    if heads is None:
        heads = ls.read_heads(root)
    if heads is None:
        return {"fresh": True, "mismatches": [], "stale_records": []}
    deps = _load_decl_deps_tolerant(root)
    mismatches, stale = _scan_ledger_heads(root, heads, deps,
                                           env_subkey_provider,
                                           records=records,
                                           sha_cache=sha_cache)
    return {"fresh": not mismatches, "mismatches": mismatches,
            "stale_records": stale}


# ───────────────── 原语 ─────────────────


def _record_covers(rel: str, rec: dict) -> bool:
    """记录 ``lines`` 是否含 ``rel``。"""
    return rel in (rec.get("lines") or {})


def records_covering_file(project_root, rel) -> "list[dict]":
    """``lines`` 含 ``rel`` 的两车道当前记录。"""
    rel = norm_rel(rel)
    return [r for r in ls.current_records(project_root)
            if _record_covers(rel, r)]


def strip_rel_keep(inputs: dict, rel: str) -> dict:
    """剔除 ``rel`` 后的 input_files（保留键缺失补空声明摘要——M-2）。"""
    keep = {k: v for k, v in inputs.items() if k != rel}
    if DECL_RESERVED_KEY not in keep:
        keep[DECL_RESERVED_KEY] = ls.decl_deps_digest(())
    return keep


def _strip_rel_from_record(root: str, rec: dict, rel: str) -> "dict | None":
    """单记录剔 ``rel``：不在 lines/input_files → None；否则返回写了
    对象的新记录（其余输入摘要原样、``key`` 按保留摘要重算）。"""
    lines = rec.get("lines") or {}
    inputs = rec.get("input_files") or {}
    if rel not in lines and rel not in inputs:
        return None
    new = dict(rec)
    new["lines"] = {k: v for k, v in lines.items() if k != rel}
    keep = strip_rel_keep(inputs, rel)
    new["input_files"] = keep
    new["key"] = compute_record_key(new["identity"],
                                    new.get("command_shape"), keep,
                                    env_subkey=new.get("env_subkey"))
    ls.write_object(root, new)
    return new


def _updated_heads_writeback(root: str, updated: list) -> None:
    """指针写回：按车道分流批量替换（空集不取锁）。"""
    if not updated:
        return
    method = {r["identity"]: r["key"] for r in updated
              if r["lane"] == LANE_TEST}
    script = {r["identity"]: r["key"] for r in updated
              if r["lane"] == LANE_SCRIPT}
    ls.merge_heads(root, {"method_heads": method,
                          "script_heads": script})


def remove_rel_data_from_records(project_root, rel) -> "list[dict]":
    """从记录 ``lines``/``input_files`` 剔除指定文件键后写回新记录
    （M-2：其余输入摘要**原样保留**、不按当前盘重算——防未重跑键被
    当前盘 sha 洗白；``lines``/``functions`` 字段口径不变；仅 ``key``
    按保留摘要重算）。供第 4 块删文件清理调用。返回更新后的新记录。"""
    root = str(Path(project_root).resolve())
    rel = norm_rel(rel)
    updated: "list[dict]" = []
    for rec in ls.current_records(root):
        new = _strip_rel_from_record(root, rec, rel)
        if new is not None:
            updated.append(new)
    _updated_heads_writeback(root, updated)
    return updated


# ───────────────── 记录生成（臂 → 记录） ─────────────────


def arm_of(identity) -> str:
    return ARM_GHERKIN if str(identity).startswith("gherkin://") \
        else ARM_GUT


