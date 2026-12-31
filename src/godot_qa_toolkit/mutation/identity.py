"""SEE-1550 缓存身份包 + killed 证书 + 疑似孤儿静态诊断（终案 §3.5/§3.3）。

身份包（进 file_key/manifest/coverage store）：``inject_scheme``（注入机制
标签）、``ops_version``、精确 Godot 版本串（按二进制 path+mtime 缓存）、
boot/wiring hash（规范化 project.godot + autoload/ 清单 + testscan 引用
.tscn 清单）、GUT addon 内容哈希。任一成分漂移 = 缓存身份漂移——resume/
coverage 复用全失效并披露。

killed 证书（per-entry）：``killed_by = [{test_name, script_path,
schema: "killer-cert/5", killer_sha1, deps_sha1, ownership_source}]``
完整失败集（撤除旧 runner 的 [:3] 截断）。
script 归属由 tests 树 func 定义扫描解析（非 GUT 输出解析——输出不含稳定
脚本归属，且跨 GUT 版本漂移）；deps 为字面量 preload/load 闭包哈希；
解析失败或闭包不确定 → None → 该 entry 保守重跑（fail-safe 只偏向重跑）。

复用规则（diffengine 消费）：全部 killer 测试仍在且自身/依赖哈希一致 →
复用；killer 改/删/依赖变 → 仅该 entry 重跑；新增测试不失效旧 killed
（kill 单调性）；整树 tests 指纹被拒绝（KOL 963 文件实测 22.9–45s，且会让
增量循环过失效）。

疑似孤儿（unreachable 披露面）：静态索引存在动态 load、hub 截断、uid/场景
间接引用不可判定面——零静态引用只做「疑似孤儿」诊断披露，不进 verdict、
不 skip（终案 §3.3 明确拒绝 unreachable skip）。
"""

from __future__ import annotations

import hashlib
import re
import subprocess
import sys
from pathlib import Path

from godot_qa_toolkit.gutexec.engine import run_godot
from godot_qa_toolkit import gdscan
from godot_qa_toolkit.mutation.ops import OPS_VERSION

INJECT_SCHEME = "disk-farm/1"

# SEE-1551 定案 §3.6：exec_scheme 双标签——killed 证书按 scheme 隔离
# （身份包入 file_key，跨 scheme 天然不复用）。
from godot_qa_toolkit.timing import COLD_SCHEME  # noqa: E402 — 中立词汇唯一定义在 timing（SEE-1771 H2）

from godot_qa_toolkit.mutation.identity_certificate import (  # noqa: F401 — SEE-1831② 拆分迁移绑定（保持既有导入路径与补丁面）
    CERT_SCHEMA,
    _CALLABLE_RE,
    _DEPS_MAX_DEPTH,
    _DYNAMIC_METHOD_RE,
    _ENGINE_CALLBACKS,
    _FUNC_RE,
    _GUT_HOOKS,
    _KNOWN_KEYWORDS,
    _MULTILINE_STRING_DELIMS,
    _args_text,
    _call_targets,
    _classify_dyn_call,
    _dynamic_call_verdict,
    _file_sha1,
    _first_arg,
    _has_multiline_string,
    _is_static_func,
    _is_string_literal,
    _killer_closure_text,
    _killer_drop_names,
    _last_body_reason,
    _minus_boundaries_binary,
    _parse_gd_top_segments,
    _recv_expr_before,
    _res_to_fs,
    _sha1_bytes,
    _sha1_text,
    certificate_valid,
    deps_closure_sha1,
    killer_body_sha1,
    killer_certificate,
    normalize_test_name,
)
WORKER_SCHEME = "worker-reset/1"

# Godot --version 不可解析时的身份兜底：按二进制路径界定（不同二进制不共享
# 身份），跨 run 稳定。fail-soft 理由：版本探针失败时 dry-run/diff 规划仍须
# 可用（CI 无引擎环境）；执行路径另由 godot 启动失败契约兜底。

# 版本串缓存键 = (resolved path, mtime_ns)：二进制升级（mtime 变化）自动
# 重解析，同进程内 mutant 循环零重复付。







def normalize_project_godot(text: str) -> list[str]:
    """project.godot 规范化行：去注释/空行、剥 key=value 两侧空白，保序。

    排版/注释变更不触发 wiring 失效；键值与 section 顺序变更触发（section
    顺序在 Godot 语义上无关但改动意味着手写编辑——保守失效方向安全）。
    """
    out: list[str] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith((";", "#")):
            continue
        if line.startswith("[") and line.endswith("]"):
            out.append(line)
            continue
        if "=" in line:
            k, _, v = line.partition("=")
            out.append(f"{k.strip()}={v.strip()}")
        else:
            out.append(line)
    return out


def boot_wiring_hash(project_root: str) -> str:
    """boot/wiring hash：规范化 project.godot + autoload/ 清单的联合 sha1。

    autoload 清单 = autoload/ 下 .gd 的相对路径排序集（接线面，不含内容——
    内容变更由 killer 证书与差分 scope hash 承接）。SEE-1756 A4：tests 树
    的 .tscn 名字清单移出身份包——它不参与任何位点杀活判定，先前只造成
    「新测试引用场景 → 全量账本更换」的隐性全量重跑；场景装配的变化由
    位点身份的场景内容哈希（C3）承接。"""
    root = Path(project_root)
    parts: list[str] = []
    pg = root / "project.godot"
    parts.extend(normalize_project_godot(
        pg.read_text(encoding="utf-8", errors="replace")) if pg.is_file()
        else ["<no project.godot>"])
    autoload_dir = root / "autoload"
    if autoload_dir.is_dir():
        parts.extend(sorted(
            str(p.relative_to(root)).replace("\\", "/")
            for p in autoload_dir.rglob("*.gd")))
    return _sha1_text("\n".join(parts))


# SEE-1756 C3：场景挂载哈希的进程内缓存（scene_path → (mtime_ns, sha1)），
# 内容经 mtime 失效；refs 集合与内容同缓存。
_SCENE_REF_CACHE: "dict[tuple[str, str], tuple[int, str]]" = {}
_SCENE_REF_MT: "dict[str, float]" = {}

_EXT_RESOURCE_RES_RE = re.compile(
    r"ext_resource\s+[^\]]*?path=\"([^\"]+)\"")


def _scene_reference_set(root: Path, target_res: str) -> "list[str]":
    """项目内 ext_resource 指向 target_res 的 .tscn/.tres 内容 sha1 排序集。

    扫描域排除 .qa-cache/.godot/.git（影子槽副本与引擎缓存不是装配面）；
    场景内容 sha1 按 mtime 失效缓存（同 run 内多位点零重复读盘）。"""
    casefold_target = target_res.strip().casefold()
    refs: list[str] = []
    if not root.is_dir():
        return refs
    skip_parts = gdscan.EXCLUDED_SCAN_DIRS
    scenes: list[Path] = []
    for suffix in (".tscn", ".tres"):
        scenes.extend(p for p in root.rglob(f"*{suffix}")
                      if not (skip_parts & set(p.parts)))
    for p in sorted(scenes):
        rel = p.relative_to(root).as_posix()
        try:
            mtime = p.stat().st_mtime_ns
        except OSError:
            continue
        cached = _SCENE_REF_CACHE.get((str(p), rel))
        sha = None
        if cached is not None and cached[0] == mtime:
            sha = cached[1]
        else:
            data = _file_sha1(p)
            if data is None:
                continue
            sha = data
            _SCENE_REF_CACHE[(str(p), rel)] = (mtime, sha)
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for m in _EXT_RESOURCE_RES_RE.finditer(text):
            if m.group(1).strip().casefold() == casefold_target:
                refs.append(f"{rel}:{sha}")
                break
    return sorted(refs)


def scene_mount_hash(project_root: str, script_res: str) -> str:
    """SEE-1756 C3：挂着该脚本的场景文件内容哈希（位点身份成分）。

    项目内 .tscn/.tres 的 ext_resource 指向该脚本的文件，取内容 sha1 的
    排序集做联合 sha1；场景内容一改 → 该脚本全部位点重跑一次（触发器
    scene_changed）。无挂载场景 → 空集哈希（确定性键）。"""
    root = Path(project_root).resolve()
    refs = _scene_reference_set(root, script_res)
    return _sha1_text("\n".join(refs))


def gut_addon_hash(project_root: str) -> str:
    """GUT addon 内容哈希：addons/gut/** 的 (rel:content-sha1) 联合 sha1。

    addon 缺失 → "missing"（fixture 单测环境）；内容升级 → 身份全量失效
    （终案 §3.5：GUT/harness 升级走身份包全量失效）。
    """
    gut = Path(project_root) / "addons" / "gut"
    if not gut.is_dir():
        return "missing"
    lines: list[str] = []
    root = Path(project_root)
    for p in sorted(gut.rglob("*")):
        if p.is_file():
            sha = _file_sha1(p)
            if sha is not None:
                lines.append(f"{p.relative_to(root).as_posix()}:{sha}")
    return _sha1_text("\n".join(lines))


def identity_pack(project_root: str, binary_kind: str | None,
                  godot_bin: str | None = None,
                  exec_scheme: str | None = COLD_SCHEME) -> dict:
    """完整身份包（终案 §3.5）。godot_bin 缺省经统一解析源取（与启动同源）。

    exec_scheme（§SPEC-020）：cold-shadow/1（M0 冷通道）vs worker-reset/1
    （常驻 worker）——入身份包 → file_key/killed 证书按 scheme 隔离。
    SEE-1623 H2：None = 尚未解析（编排层占位形态）——占位值不得冒充权威
    scheme 参与下游漂移比对；解析权在 planning/core（首次解析即权威）。
    """
    if godot_bin is None:
        from godot_qa_toolkit.gutexec.engine import godot_command
        godot_bin = godot_command()
    from godot_qa_toolkit.gutexec.version_probe import godot_version_string as _godot_version_string
    return {
        "inject_scheme": INJECT_SCHEME,
        "exec_scheme": exec_scheme,
        "ops_version": OPS_VERSION,
        "godot_version": _godot_version_string(godot_bin),
        "boot_wiring_hash": boot_wiring_hash(project_root),
        "gut_addon_hash": gut_addon_hash(project_root),
        "binary_kind": binary_kind or "",
    }


def identity_sha1(pack: dict) -> str:
    """身份包 → 稳定 sha1（file_key 成分；键序无关，值序固定）。

    SEE-1623 H2：exec_scheme=None（未解析占位）按缺省 cold 归一——占位
    形式变化不影响 file_key（既有 store / dry-run 差分预估读侧逐位稳定）。"""
    parts = []
    for k in sorted(pack):
        v = pack[k]
        if k == "exec_scheme" and v is None:
            v = COLD_SCHEME
        parts.append(f"{k}={v}")
    return _sha1_text("\n".join(parts))


# ---------------------------------------------------------------------------
# killed 证书（§SPEC-007）
# ---------------------------------------------------------------------------



















































# ---------------------------------------------------------------------------
# 疑似孤儿静态诊断（unreachable 披露面——不判定，只披露）
# ---------------------------------------------------------------------------

def _stem_word(target_res: str) -> re.Pattern:
    stem = Path(target_res).stem.casefold()
    return re.compile(r"\b" + re.escape(stem) + r"\b")


def suspected_orphan(project_root: str, target_res: str) -> bool:
    """目标脚本零静态引用 → True（疑似孤儿披露）。

    引用面四层：project.godot（autoload 接线）→ .tscn/.tres（ext_resource
    路径）→ 其余 .gd（不含目标自身与 addons/）→ tests 树。不可判定面
    （动态 load 构造路径、uid 间接引用）本来就扫不到——零命中只够「疑似」，
    永远不够「不可达」。扫描域排除 .qa-cache/.godot/.git（影子槽副本与
    引擎缓存不是引用）。
    """
    root = Path(project_root)
    if _referenced_by_project_godot(root, target_res):
        return False
    if _referenced_by_scenes(root, target_res):
        return False
    if _referenced_by_scripts(root, target_res):
        return False
    return not _referenced_by_tests(root, target_res)


def _project_text_files(root: Path, suffixes: tuple[str, ...]) -> list[Path]:
    skip_parts = gdscan.EXCLUDED_SCAN_DIRS
    out: list[Path] = []
    for suffix in suffixes:
        out.extend(p for p in root.rglob(f"*{suffix}")
                   if not (skip_parts & set(p.parts)))
    return out


def _referenced_by_project_godot(root: Path, target_res: str) -> bool:
    pg = root / "project.godot"
    if not pg.is_file():
        return False
    try:
        text = pg.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    return target_res.strip().casefold() in text.casefold()


def _referenced_by_scenes(root: Path, target_res: str) -> bool:
    target_cf = target_res.strip().casefold()
    for p in _project_text_files(root, (".tscn", ".tres")):
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if target_cf in text.casefold():
            return True
    return False


def _referenced_by_scripts(root: Path, target_res: str) -> bool:
    target_fs = _res_to_fs(str(root), target_res).resolve()
    tests = root / "tests"
    stem_word = _stem_word(target_res)
    for gd in _project_text_files(root, (".gd",)):
        if "addons" in gd.parts or tests in gd.parents:
            continue
        if gd.resolve() == target_fs:
            continue
        try:
            text = gd.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if _text_references_target(text, target_res, stem_word):
            return True
    return False


def _referenced_by_tests(root: Path, target_res: str) -> bool:
    tests = root / "tests"
    if not tests.is_dir():
        return False
    stem_word = _stem_word(target_res)
    for gd in tests.rglob("*.gd"):
        try:
            text = gd.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if _text_references_target(text, target_res, stem_word):
            return True
    return False


def _text_references_target(text: str, target_res: str, stem_word) -> bool:
    return (any(_res_hits(r, target_res)
                for r in gdscan.RES_CALL_RE.findall(text))
            or bool(stem_word.search(text.casefold())))


def _res_hits(ref: str, target_res: str) -> bool:
    """res:// 字面量是否指向目标（testscan._ref_hits_target 的独立窄版，
    避免对 scanner 内部签名依赖扩散）。"""
    ref_cf = ref.strip().casefold()
    target_cf = target_res.strip().casefold()
    return ref_cf == target_cf or ref_cf.endswith("/" + target_cf)
