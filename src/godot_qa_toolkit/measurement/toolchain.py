"""toolchain 注入公共入口（SEE-1771 §SPEC-005 P1c）。

`inject_toolchain` 自 measurement/instrument.py 归位本模块——插桩生成器
（instrument）与 toolchain 注入（测量身份的版本域）职责解耦：本模块只
依赖 recipe 层与版本探测/gherkin 常量叶，不再触 coverage.runner 与插桩
管线（instrument→toolchain 单向别名，不成环）。消费方：toolchain_face、
attrmap.map_contract、measurement.increment、measurement.orchestrator。
"""
from __future__ import annotations

from pathlib import Path

from godot_qa_toolkit.gutexec.engine import godot_command

def gherkin_ops_version() -> str:
    """当前 Gherkin ops 版本（单源在本模块，measurement 新模块经公开名
    读取，不新增跨域 import 边）。"""
    from godot_qa_toolkit.gherkin import OPS_VERSION

    return OPS_VERSION


def inject_toolchain(root: Path, recipe: dict) -> dict:
    """PR-A L1 预留的编排器职责：测量时注入真实 toolchain 版本并重算
    recipe_hash（注入路径下版本变化即 recipe 变化）。加载态先 verify
    （防篡改），注入后重 hash 再作为测量身份。"""
    import re as _re

    toolchain = dict(recipe.get("toolchain", {}))
    toolchain["ops_version"] = gherkin_ops_version()
    try:
        from importlib.metadata import version as _pkg_version
        toolchain["gqt_version"] = _pkg_version("godot-qa-toolkit")
    except Exception:  # noqa: BLE001 — editable 安装无 metadata 时回落
        toolchain["gqt_version"] = "unknown"
    cfg = root / "addons" / "gut" / "plugin.cfg"
    if cfg.is_file():
        m = _re.search(r'version\s*=\s*"([^"]+)"', cfg.read_text(encoding="utf-8"))
        if m:
            toolchain["gut_version"] = m.group(1)
    try:
        # §SPEC-010 ①：版本探测并入 mutation.identity 的同源进程内缓存
        # （键 = 二进制路径 + mtime_ns）——每次 plan 构建不再裸跑一次
        # --version。V3 自身口径保持：60s 超时（未命中时生效）、rc 门、
        # stdout 首行、失败静默保持原值；探测失败不新增缓存。
        from godot_qa_toolkit.gutexec.version_probe import godot_version_probe
        probe = godot_version_probe(godot_command(), timeout_s=60)
        if probe is not None and probe[0] == 0 and probe[1].strip():
            toolchain["godot_version"] = probe[1].strip().splitlines()[0]
    except Exception:  # noqa: BLE001 — 版本探测失败保持原值
        pass
    recipe = dict(recipe)
    recipe["toolchain"] = toolchain
    from godot_qa_toolkit.measurement.recipe import recipe_hash as _recipe_hash
    recipe["recipe_hash"] = _recipe_hash(recipe)
    return recipe
