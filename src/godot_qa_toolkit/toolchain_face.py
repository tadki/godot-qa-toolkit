"""工具链面新鲜度哈希中立契约叶（SEE-1771 r5 返修：从 map_facts 摘出，
断 map_facts → measurement.instrument → attribution → map_facts 文件环）。

`fresh_recipe_hash`（磁盘树面）与 `current_report_recipe_hash`（工具链
注入面）以函数内延迟导入引用 measurement.recipe/toolchain——本叶 →
measurement 单向；消费方 attrmap.map_source / coverlink /
measurement.run_exit 双向均只触本叶。缓存层唯一在消费侧包装
（attrmap.map_source 的 lru 包装——测试 cache_clear 完整生效），本叶为
无缓存纯实现。"""

from __future__ import annotations

from pathlib import Path as _Path
from godot_qa_toolkit.gutexec.env_config import env_get
import os as _os


def build_recipe(project_root: str):
    """当前树 ``build_recipe`` 公开薄包装（账本完整测量通道复用）。"""
    from godot_qa_toolkit.measurement.recipe import build_recipe as _build

    return _build(_Path(project_root))


def fresh_recipe_hash(project_root: str) -> "str | None":
    """当前树的 raw recipe hash（不含 toolchain 注入；零 godot 依赖）。

    磁盘树面（R1 两面判定的第一面）。C3-R22（D3/QA-R2）：`build_recipe`
    的 `toolchain` 版本字典（godot_version 随 `GQT_GODOT_BIN` 有无变化）
    此前一并进哈希——pristine 面随环境漂移、无 bin 环境被判结构性失配
    强制 full；现从哈希基中剔除 toolchain（pristine = 磁盘树面，与环境
    无关）。工具链面由 `current_report_recipe_hash` 承担。
    """
    from godot_qa_toolkit.measurement.recipe import build_recipe, recipe_hash as _raw
    recipe, error = build_recipe(_Path(project_root))
    if error is not None:
        return None
    basis = {k: v for k, v in recipe.items()
             if k not in ("recipe_hash", "toolchain")}
    return _raw(basis)


def current_report_recipe_hash_cached(project_root: str,
                                      _godot_sel: str) -> "str | None":
    """注入域 hash 的两参纯实现（SEE-1771 L1 转正：原私有名
    `_current_report_recipe_hash`；缓存层唯一在消费侧包装——本叶保持
    无缓存纯实现契约）。第二参是缓存键的一部分（`GQT_GODOT_BIN` 选择
    值），本实现自身不消费它。"""
    from godot_qa_toolkit.measurement.toolchain import inject_toolchain
    from godot_qa_toolkit.measurement.recipe import build_recipe

    recipe, error = build_recipe(_Path(project_root))
    if error is not None:
        return None
    injected = inject_toolchain(_Path(project_root), dict(recipe))
    return injected.get("recipe_hash")


def env_subkeys(project_root: str, arm: str, lane: str) -> dict:
    """三层环境子键公开薄包装（SEE-1806；实现单源在
    measurement.env_subkey，账本域只经本叶取用）。"""
    from godot_qa_toolkit.measurement.env_subkey import env_subkeys as _impl
    return _impl(project_root, arm, lane)


_DEFAULT_ENV_SUBKEYS = env_subkeys


def batch_env_subkeys(project_root: str):
    """三层环境子键批内求值上下文（公开薄包装；单批共享局部缓存）。
    公开 ``env_subkeys`` 被打桩/替换时尊重替换值（逐槽位调用打桩）。"""
    if env_subkeys is not _DEFAULT_ENV_SUBKEYS:
        def _patched(_root, arm, lane):
            return env_subkeys(project_root, arm, lane)
        return _patched
    from godot_qa_toolkit.measurement.env_subkey import batch_env_subkeys as _impl
    return _impl(project_root)


def gut_test_scripts(project_root: str) -> list:
    """GUT 当前执行面脚本（`res://` 形态；thick wrapper 供 attrmap 读）。"""
    from pathlib import Path

    from godot_qa_toolkit.gutexec.face import collect_test_scripts, gutconfig_face
    from godot_qa_toolkit.measurement.classify import tests_exclude_entries

    root = Path(project_root).resolve()
    face = gutconfig_face(root)
    excluded, _features = tests_exclude_entries(root)
    return collect_test_scripts(root, face["dirs"], face, excluded)


def gherkin_excluded_feature_keys(project_root: str) -> list:
    """scope `tests.exclude` 排除的 feature 键（Gherkin 执行面口径）。"""
    from godot_qa_toolkit.measurement.classify import tests_exclude_entries

    _dirs, features = tests_exclude_entries(project_root)
    return sorted({str(e.get("value") or "") for e in features})


def production_content_files(project_root: str) -> list:
    """生产内容类文件（rel 形态；当前范围规则下的现值）。"""
    from godot_qa_toolkit.measurement.classify import production_content_files as _impl

    return _impl(project_root)


def surface_lines_for_rel(project_root: str, rel: str) -> "list | None":
    """单文件可插桩行全集（coverage.instrument 于 ledger 差集簿记复用；
    不可插桩返回 None）。中立叶延迟 import coverage 域，不新增跨域边。"""
    from godot_qa_toolkit.coverage.instrument import surface_lines_for_rel as _impl

    return _impl(project_root, rel)


def production_gd_universe(project_root: str) -> list:
    """生产 `.gd` 宇宙盘上 rel 形态（classify 既有边；ledger 差集用）。"""
    from godot_qa_toolkit.measurement.classify import gd_universe

    return sorted(str(p).removeprefix("res://")
                  for p in gd_universe(project_root))


def scope_rules_snapshot(project_root: str) -> dict:
    """生产规则 ``(kind, value)`` 快照（去 reason；缺席 → 空规则）。"""
    from godot_qa_toolkit.measurement.classify import load_scope_rules

    rules, _sha = load_scope_rules(project_root)
    prod = (rules or {}).get("production") if isinstance(rules, dict) else {}
    prod = prod if isinstance(prod, dict) else {}

    def _pairs(entries) -> list:
        return [[str(e.get("kind") or ""), str(e.get("value") or "")]
                for e in (entries or ()) if isinstance(e, dict)]

    return {"production": {
        "include": _pairs(prod.get("include")),
        "exclude": _pairs(prod.get("exclude"))}}


def current_report_recipe_hash(project_root: str) -> "str | None":
    """当前树的注入域 report_recipe hash（工具链面；R1 两面判定的第二面）。

    C3-R23（R1/Leader 复核）：新鲜度 = 磁盘树面（`fresh_recipe_hash`）
    与工具链面**同时**一致——只换 Godot/GUT/gqt 版本（或换
    `GQT_GODOT_BIN` 指向）而磁盘树不变时必须判不新鲜。本函数与
    orchestrator 建图同源同值（`inject_toolchain` 重算 recipe_hash）。
    本叶保持无缓存纯实现；进程内缓存在消费侧 `map_source` 的 lru
    包装层（缓存键含 `GQT_GODOT_BIN` 选择值：换 bin 指向即换键）。"""
    # SEE-1836-s3 目标55：函数内导入（与 engine/paths/recipe 同款），
    # 避免 import 期加载开销；会话槽模块位于 gutexec 包内，首次调用仍
    # 会执行该包的 __init__（并不规避包初始化）。
    from godot_qa_toolkit.gutexec import godot_bin_slot
    return current_report_recipe_hash_cached(
        str(_Path(project_root).resolve()),
        godot_bin_slot.session_godot_bin(env_get("GQT_GODOT_BIN", "")))
