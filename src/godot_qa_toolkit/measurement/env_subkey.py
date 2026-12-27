"""SEE-1806 批 1：三层环境子键的窄源求值（公共 / GUT 臂 / Gherkin 臂）。

不调用 ``build_recipe``（整图配方哈希不在本模块重算）；求值内同一文件
只哈希一次（局部 ``sha_cache``，无模块级可变缓存）。排除项 ``reason``、
原始 gutconfig 字典、显示计数、输出路径与 ``project.godot`` 非运行字段
不进输出（范围 4）。
"""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path

from godot_qa_toolkit import digest
from godot_qa_toolkit.gutexec import engine, face, version_probe
from . import classify, toolchain

MISSING = "missing"
_GUT_ARM = "gut_full"
_GHERKIN_ARM = "gherkin"
_GUT_ADDON_REL = "addons/gut"
_GHERKIN_ADDON_REL = "addons/gqt_gherkin"
_GUT_PLUGIN_VERSION_RE = re.compile(r'version\s*=\s*"([^"]+)"')
_INSTRUMENTATION_PACKAGES = ("measurement", "coverage", "registry")
_PLUGIN_EXCLUDED_SUFFIXES = (".uid", ".import")


def _cached_sha256(path: Path, cache: dict) -> str:
    """单次求值内同一文件（含缺文件）只查盘/哈希一次（局部缓存）。"""
    key = str(path)
    if key not in cache:
        cache[key] = (digest.sha256_file(path) if path.is_file()
                      else MISSING)
    return cache[key]


def _iter_files(directory: Path):
    if not directory.is_dir():
        return
    for path in sorted(directory.rglob("*")):
        if path.is_symlink() or not path.is_file():
            continue
        if "__pycache__" in path.parts or path.suffix == ".pyc":
            continue
        yield path


def _instrumentation_sha256(cache: dict) -> str:
    """插桩与归属代码摘要：measurement/、coverage/、registry/ 三包内容。"""
    pkg_root = Path(__file__).resolve().parent.parent
    entries: list = []
    for pkg in _INSTRUMENTATION_PACKAGES:
        for path in _iter_files(pkg_root / pkg):
            rel = path.relative_to(pkg_root).as_posix()
            entries.append([rel, _cached_sha256(path, cache)])
    return digest.canonical_sha256(entries)


def _unquote(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] \
            and value[0] in ('"', "'"):
        return value[1:-1].strip()
    return value


def _autoload_path(raw: str) -> str:
    """保留 Autoload 路径原文（含 `*` 启用标记；去掉 `*` 是禁用形态）。"""
    return _unquote(raw).replace("\\", "/")


def _autoload_entry(line: str) -> "tuple[str, str] | None":
    if "=" not in line or line.startswith(";"):
        return None
    name, value = line.split("=", 1)
    path = _autoload_path(value)
    name = _unquote(name)
    return (name, path) if name and path else None


def _autoloads(root: Path) -> dict:
    """project.godot 的 Autoload 名到路径归一化映射。"""
    project = root / "project.godot"
    if not project.is_file():
        return {}
    out: dict = {}
    in_section = False
    for raw in project.read_text(encoding="utf-8",
                                 errors="replace").splitlines():
        line = raw.strip()
        if line.startswith("["):
            in_section = line == "[autoload]"
            continue
        if not in_section:
            continue
        entry = _autoload_entry(line)
        if entry is not None:
            out[entry[0]] = entry[1]
    return out


def _godot_version(godot_bin: str) -> str:
    """版本串与 inject_toolchain 同源：version_probe 首行且 rc==0。"""
    probe = version_probe.godot_version_probe(godot_bin, timeout_s=60)
    if probe is None or probe[0] != 0:
        return "unknown"
    text = (probe[1] or "").strip()
    return text.splitlines()[0].strip() if text else "unknown"


def _godot_face(cache: dict) -> dict:
    binary = engine.godot_command()
    return {
        "path": binary,
        "version": _godot_version(binary),
        "sha256": _cached_sha256(Path(binary), cache),
    }


def _gqt_version() -> str:
    try:
        from importlib.metadata import version as _pkg_version
        return str(_pkg_version("godot-qa-toolkit"))
    except Exception:  # noqa: BLE001 — 与 inject_toolchain 同回落口径
        return "unknown"


def _common_layer(root: Path, cache: dict) -> dict:
    return {
        "godot": _godot_face(cache),
        "gqt_version": _gqt_version(),
        "instrumentation_sha256": _instrumentation_sha256(cache),
        "autoloads": _autoloads(root),
    }


def _norm_scope_dir(value: str) -> str:
    text = str(value).strip().replace("\\", "/")
    if text.startswith("res://"):
        text = text[len("res://"):]
    return text.strip("/")


def _res_dir(value: str) -> str:
    return "res://" + _norm_scope_dir(value)


def _scope_dir_excludes(root: Path) -> set:
    dirs, _features = classify.tests_exclude_entries(root)
    return {_norm_scope_dir(str(e.get("value") or "")) for e in dirs}


def _gutconfig_layer(root: Path) -> dict:
    """`.gutconfig.json` 扣掉 scope 排除后的执行结构（不含 reason/原文）。"""
    face_data = face.gutconfig_face(root)
    excluded = _scope_dir_excludes(root)
    dirs = [_res_dir(d) for d in face_data["dirs"]
            if _norm_scope_dir(d) not in excluded]
    return {
        "dirs": sorted(dict.fromkeys(dirs)),
        "include_subdirs": bool(face_data["include_subdirs"]),
        "prefix": str(face_data["prefix"]),
        "excluded": sorted(excluded),
    }


def _gut_plugin_version(root: Path) -> str:
    cfg = root / _GUT_ADDON_REL / "plugin.cfg"
    if not cfg.is_file():
        return "unknown"
    match = _GUT_PLUGIN_VERSION_RE.search(
        cfg.read_text(encoding="utf-8", errors="replace"))
    return match.group(1) if match else "unknown"


def _gut_plugin_sha256(root: Path, cache: dict) -> str:
    """GUT 插件目录内容摘要（排除 `.uid`/`.import` 引擎边车）。"""
    addon = root / _GUT_ADDON_REL
    if not addon.is_dir():
        return MISSING
    entries: list = []
    for path in _iter_files(addon):
        if path.suffix in _PLUGIN_EXCLUDED_SUFFIXES:
            continue
        rel = path.relative_to(root).as_posix()
        entries.append([rel, _cached_sha256(path, cache)])
    return digest.canonical_sha256(entries)


def _gut_layer(root: Path, cache: dict) -> dict:
    return {
        "gutconfig": _gutconfig_layer(root),
        "gut_plugin": {
            "version": _gut_plugin_version(root),
            "sha256": _gut_plugin_sha256(root, cache),
        },
    }


def _gherkin_entries(root: Path, cache: dict) -> list:
    addon = root / _GHERKIN_ADDON_REL
    if not addon.is_dir():
        raise ValueError(
            "addons/gqt_gherkin not found in project root — strict "
            "single root required for the adapter-source fingerprint")
    entries: list = []
    for path in _iter_files(addon):
        if path.suffix != ".gd":
            continue
        rel = path.relative_to(root).as_posix()
        entries.append([rel, _cached_sha256(path, cache)])
    if not entries:
        raise ValueError(
            "addons/gqt_gherkin has no .gd adapter sources — "
            "empty run-root source set is not a valid addon layout")
    return entries


def _adapter_sha256(entries: list) -> str:
    basis = json.dumps(entries, ensure_ascii=False, separators=(",", ":"))
    return digest.sha256_text(basis)


def _wiring_sha256(root: Path, cache: dict) -> str:
    harness = root / _GHERKIN_ADDON_REL / "harness.gd"
    if not harness.is_file():
        raise ValueError(
            "addons/gqt_gherkin/harness.gd missing — gqt only loads the "
            "strict single root (layout error, not a 'missing' marker)")
    return _cached_sha256(harness, cache)


def _excluded_feature_keys(root: Path) -> list:
    _dirs, features = classify.tests_exclude_entries(root)
    return sorted({str(e.get("value") or "") for e in features})


def _gherkin_layer(root: Path, cache: dict) -> dict:
    entries = _gherkin_entries(root, cache)
    return {
        "adapter_sha256": _adapter_sha256(entries),
        "wiring_sha256": _wiring_sha256(root, cache),
        "ops_version": toolchain.gherkin_ops_version(),
        "excluded_feature_keys": _excluded_feature_keys(root),
    }


def _arm_layer(root: Path, arm, lane, cache: dict) -> dict:
    if arm == _GUT_ARM:
        return {"gut_full": _gut_layer(root, cache)}
    if arm == _GHERKIN_ARM:
        return {"gherkin": _gherkin_layer(root, cache)}
    raise ValueError(
        f"unknown env subkey arm {arm!r} (lane={lane!r}) — expected "
        f"{_GUT_ARM!r} or {_GHERKIN_ARM!r}")


def env_subkeys(project_root, arm, lane) -> dict:
    """按臂求值三层环境子键：返回 ``{"common", <arm>}`` 两层。"""
    root = Path(project_root).resolve()
    cache: dict = {}
    return {"common": _common_layer(root, cache),
            **_arm_layer(root, arm, lane, cache)}


def batch_env_subkeys(project_root):
    """一轮写回共用的求值上下文（局部状态、无模块级缓存）：同批各
    （臂，车道）共享同一份文件摘要缓存与公共层结果。返回与
    ``env_subkeys`` 同签名的三参 provider。"""
    root = Path(project_root).resolve()
    state = {"cache": {}, "common": None}

    def _provider(_project_root, arm, lane):
        if state["common"] is None:
            state["common"] = _common_layer(root, state["cache"])
        layer = _arm_layer(root, arm, lane, state["cache"])
        return {"common": copy.deepcopy(state["common"]), **layer}

    return _provider
