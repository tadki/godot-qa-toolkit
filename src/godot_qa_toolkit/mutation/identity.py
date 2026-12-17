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

from ..gutexec.engine import run_godot
from .ops import OPS_VERSION
from .testscan import _RES_REF_PATTERN

INJECT_SCHEME = "disk-farm/1"

# SEE-1551 定案 §3.6：exec_scheme 双标签——killed 证书按 scheme 隔离
# （身份包入 file_key，跨 scheme 天然不复用）。
COLD_SCHEME = "cold-shadow/1"
WORKER_SCHEME = "worker-reset/1"

# Godot --version 不可解析时的身份兜底：按二进制路径界定（不同二进制不共享
# 身份），跨 run 稳定。fail-soft 理由：版本探针失败时 dry-run/diff 规划仍须
# 可用（CI 无引擎环境）；执行路径另由 godot 启动失败契约兜底。
_ENV_UNRESOLVED_PREFIX = "unresolved:"

# 版本串缓存键 = (resolved path, mtime_ns)：二进制升级（mtime 变化）自动
# 重解析，同进程内 mutant 循环零重复付。
_VERSION_CACHE: dict[tuple[str, int], str] = {}

# §SPEC-010 ①（SEE-1674）：原始探测结果缓存（键同上）——measurement 的
# _inject_toolchain 并入本同源缓存；只缓存**可用探测**（rc=0 且 stdout
# 非空）。探测失败不新增缓存（M11 复核口径）：子进程异常（未跑成）与
# 跑完但 rc≠0 / stdout 为空的探测一律不缓存——下次调用重新探测。各站点
# 按自己的既有超时/取值/失败语义派生（V1=stdout 全文 strip + unresolved
# 兜底；V3=rc 门 + 首行，失败保持原值）。不新增磁盘缓存。
_VERSION_PROBE_CACHE: dict[tuple[str, int], tuple[int, str, str]] = {}


def godot_version_probe(godot_bin: str,
                        timeout_s: int = 30) -> "tuple[int, str, str] | None":
    """`godot --version` 原始探测 → (rc, stdout, stderr)；失败返回 None。

    同源进程内缓存（键 = 二进制路径 + mtime_ns）：**只缓存可用探测
    （rc=0 且 stdout 非空）**；子进程异常（未跑成）与跑完但 rc≠0 /
    stdout 为空的探测一律不缓存——下次调用重新探测。缓存命中零子进程
    （超时不适用）；未命中用调用方自己的超时（V1=30s / V3=60s，各站点
    语义保持）探测一次。"""
    try:
        mtime = Path(godot_bin).stat().st_mtime_ns
    except OSError:
        mtime = -1
    cached = _VERSION_PROBE_CACHE.get((godot_bin, mtime))
    if cached is not None:
        return cached
    try:
        r = run_godot([godot_bin, "--version"], timeout=timeout_s)
    except (OSError, subprocess.SubprocessError):
        return None
    result = (r.returncode, r.stdout or "", r.stderr or "")
    if r.returncode == 0 and (r.stdout or "").strip():
        _VERSION_PROBE_CACHE[(godot_bin, mtime)] = result
    return result


def _sha1_bytes(data: bytes) -> str:
    return hashlib.sha1(data).hexdigest()


def _sha1_text(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


def _file_sha1(path: Path) -> str | None:
    try:
        return _sha1_bytes(path.read_bytes())
    except OSError:
        return None


def godot_version_string(godot_bin: str) -> str:
    """精确 Godot 版本串（``--version``）；按 (path, mtime_ns) 缓存。

    解析失败（缺失/不可执行/超时）→ ``unresolved:<path>`` 兜底键（stderr
    一次性披露）——身份仍然确定性，且按二进制路径隔离不同引擎。
    探测经 §SPEC-010 同源缓存（_VERSION_PROBE_CACHE）：与 measurement
    _inject_toolchain 共享一次原始探测；取值/失败语义仍是 V1 口径
    （stdout 全文 strip，rc 不参与）。
    """
    try:
        mtime = Path(godot_bin).stat().st_mtime_ns
    except OSError:
        mtime = -1
    cached = _VERSION_CACHE.get((godot_bin, mtime))
    if cached is not None:
        return cached
    probe = godot_version_probe(godot_bin, timeout_s=30)
    version = probe[1].strip() if probe is not None else ""
    if not version:
        print(f"identity: godot --version unresolved for {godot_bin} — "
              f"identity keyed by binary path (unresolved)", file=sys.stderr)
        version = f"{_ENV_UNRESOLVED_PREFIX}{godot_bin}"
    _VERSION_CACHE[(godot_bin, mtime)] = version
    return version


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
    skip_parts = {".qa-cache", ".godot", ".git"}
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
        from ..gutexec.engine import godot_command
        godot_bin = godot_command()
    return {
        "inject_scheme": INJECT_SCHEME,
        "exec_scheme": exec_scheme,
        "ops_version": OPS_VERSION,
        "godot_version": godot_version_string(godot_bin),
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

_DEPS_MAX_DEPTH = 8

# SEE-1728 工作项 H：证书 schema 版本——killer 粒度从整脚本细化到
# 「击杀测试函数体 + 本脚本辅助函数 + 脚本级状态」；旧键（script_sha1）
# 校验不过 → 既有差分结果一次性失效、全部重跑（fail-safe 不弱化）。
CERT_SCHEMA = "killer-cert/5"  # /5（SEE-1756 C1/C2）：指纹收窄到击杀闭包（测试体+传递辅助/钩子+闭包 deps）、动态调用拒签细化——旧证书一次性失效（重跑）


def normalize_test_name(name: str) -> str:
    """SEE-1728 工作项 I：GUT 参数化用例的输出名带 ``<…>`` 后缀（整词被
    当成测试名）——归属前归一化到函数名；归一化只服务于证书归属路径，
    判定 / failures[] / 执行账的失败名不变。"""
    return name.split("<", 1)[0] if "<" in name else name


_FUNC_RE = re.compile(r"^func\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(")

# CR-M2：跨行字符串字面量的定界符——内容里的列 0 行会被按列 0 切段的
# 行解析器误当新顶层段起点，其后内容可能被剔出哈希（哈希漏掉会改变
# 击杀判定的内容），行级分析器证明不了独立性 → 不签发。
_MULTILINE_STRING_DELIMS = ('"""', "'''")


def _has_multiline_string(text: str) -> bool:
    """脚本里出现过跨行字符串字面量（定界符不成对出现在同一行）→ True。

    不做完整词法分析：出现即判「分析不了的形态」——平衡闭合的跨行字符串
    同样算（其内容行的列 0 形态行级解析器分不清），调用方按 fail-safe
    不签发（重跑），只收紧失效范围、不扩大复用。"""
    in_multi = False
    saw_multi = False
    delim = ""
    for ln in text.splitlines():
        if in_multi:
            if ln.count(delim) % 2 == 1:
                in_multi = False
            continue
        for d in _MULTILINE_STRING_DELIMS:
            if d in ln and ln.count(d) % 2 == 1:
                in_multi = True
                saw_multi = True
                delim = d
                break
    return saw_multi


def _parse_gd_top_segments(text: str):
    """GDScript 顶层段切分（tab/空格缩进非零 = 隶属上一顶层行）：返回
    [(kind, name, lines)]，kind ∈ {"func", "top"}——top 段吞掉声明、
    enum、内部类、注解、引擎回调之间的一切顶层行，零枚举、零丢弃
    （H-R1）。段保持源码顺序（移动位置也算内容变化）。"""

    segs: list[tuple[str, str, list[str]]] = []
    kind: str | None = None
    name = ""
    cur: list[str] = []
    pending: list[str] = []
    for ln in text.splitlines():
        stripped = ln.strip()
        indented = (ln.startswith(("\t", " "))) and bool(stripped)
        if indented and kind is not None:
            cur.append(ln)
            continue
        if not stripped:
            # 空行缓冲：归属**下一个**顶层段（DEF-4）——被剔除的其它测试
            # 函数段连同其前导空行一起消失，追加无关测试（自带分隔空行）
            # 不得在保留文本里残留空白、把 killer_sha1 推着变。
            pending.append(ln)
            continue
        if kind is not None:
            segs.append((kind, name, cur))
            kind, cur = None, []
        cur.extend(pending)
        pending = []
        m = _FUNC_RE.match(stripped)
        if m:
            kind, name, cur = "func", m.group(1), [ln]
        else:
            kind, name, cur = "top", "", [ln]
    if pending and kind is not None:
        cur.extend(pending)
    if kind is not None:
        segs.append((kind, name, cur))
    return segs


# SEE-1756 C2/契约 11：动态调用默认拒签——保留文本里每一处
# call/callv/call_deferred/has_method/Callable 都要被**正面归类**才放行。
# 放行条件（唯一）：接收者是同文件里唯一声明、带显式类型注解、不是测试
# 脚本自身的对象（纯标识符），且目标名是字符串字面量。表达式接收者、
# 裸的隐式 self 形态、单参数 Callable、运行时拼名 → 一律不签。
_DYNAMIC_METHOD_RE = re.compile(
    r"(\.|(?:^|[^\w.]))(call|callv|call_deferred|has_method)\s*\(")
_CALLABLE_RE = re.compile(r"\bCallable\s*\(")
_KNOWN_KEYWORDS = {
    "if", "for", "while", "return", "match", "elif", "else", "and", "or",
    "not", "in", "is", "as", "assert", "await", "breakpoint", "pass",
    "print", "print_rich", "push_error", "push_warning", "range", "str",
    "len", "abs", "min", "max", "clamp", "type_string", "loads", "load",
    "preload", "Callable", "call", "callv", "call_deferred", "has_method",
}

# H-R3：最近一次 killer_body_sha1 返回 None 的原因（单线程逐腿语义；
# 供 killer_certificate 逐名披露区分「卡在哪一步」，I 的披露口径）。
_last_body_reason: "str | None" = None


def _call_targets(kept_text: str) -> "set[str]":
    """kept 文本里的被调名集合（`name(` 形态；关键词排除）——供闭包
    游走匹配同脚本辅助函数与钩子。"""
    out: set[str] = set()
    for m in re.finditer(r"\b([A-Za-z_]\w*)\s*\(", kept_text):
        name = m.group(1)
        if name not in _KNOWN_KEYWORDS:
            out.add(name)
    return out


def _recv_expr_before(text: str, dot_pos: int) -> str:
    """从 `.` 位置向前提取接收者表达式（括号/方括号配平、字符串感知），
    停在语句边界（行首 / `;` / 常见二元运算符）。"""
    depth = 0
    i = dot_pos - 1
    while i >= 0:
        ch = text[i]
        if ch in (")", "]"):
            depth += 1
        elif ch in ("(", "["):
            if depth == 0:
                break  # 接收者是括号表达式（调用结果/包裹）——到此为止
            depth -= 1
        elif depth == 0:
            if ch in ("\n", ";", "=", "+", "*", "%", "<", ">", ",", "&",
                      "|", "!", " ", "\t"):
                if ch == "!" and i > 0 and text[i - 1] != " ":
                    i -= 1
                    continue
                break
            if ch == "-" and i > 0 and text[i - 1] not in ("\t", " ", "_",
                                                           "w", "e"):
                # 粗判：减号前后都是标识符字符时是二元运算
                if _minus_boundaries_binary(text, i):
                    break
        i -= 1
    return text[i + 1:dot_pos].strip()


def _minus_boundaries_binary(text: str, i: int) -> bool:
    """减号两侧是否都是标识符字符（_recv_expr_before 机械抽取，
    判定条件逐字符不变）。"""
    return (i > 0 and (text[i - 1].isalnum() or text[i - 1] in "_")
            and i + 1 < len(text) and (text[i + 1].isalnum()
                                       or text[i + 1] in "_"))


def _first_arg(text: str, open_paren: int) -> str:
    """动态调用开括号后的第一个实参文本（顶层逗号前，字符串感知）。"""
    depth = 0
    i = open_paren + 1
    start = i
    in_str = ""
    while i < len(text):
        ch = text[i]
        if in_str:
            if ch == in_str:
                in_str = ""
        elif ch in ("\'", '"'):
            in_str = ch
        elif ch in ("(", "["):
            depth += 1
        elif ch in (")", "]"):
            if depth == 0:
                break
            depth -= 1
        elif ch == "," and depth == 0:
            break
        i += 1
    return text[start:i].strip()


def _args_text(text: str, open_paren: int) -> str:
    """开括号内的完整实参文本（到配对右括号为止，字符串感知）。"""
    depth = 0
    i = open_paren + 1
    start = i
    in_str = ""
    while i < len(text):
        ch = text[i]
        if in_str:
            if ch == in_str:
                in_str = ""
        elif ch in ("'", '"'):
            in_str = ch
        elif ch in ("(", "["):
            depth += 1
        elif ch in (")", "]"):
            if depth == 0:
                break
            depth -= 1
        i += 1
    return text[start:i].strip()


def _is_string_literal(expr: str) -> bool:
    if len(expr) >= 2 and expr[0] in ("\'", '"') and expr[-1] == expr[0]:
        return True
    return False


def _classify_dyn_call(recv_expr: str, first_arg: str, script_text: str
                       ) -> "str | None":
    """单处动态调用的正面归类：None = 放行；字符串 = 拒签原因。

    唯一放行形态：接收者是纯标识符、同文件唯一声明、带显式类型注解、
    不是 self；目标名是字符串字面量。"""
    recv = recv_expr.strip()
    if recv == "" or recv == "self":
        return "implicit-self / self receiver (targets the test script)"
    if not re.fullmatch(r"[A-Za-z_]\w*", recv):
        return (f"receiver expression {recv[:40]!r} cannot be positively "
                "classified")
    from .gdstatic import static_type_of
    if static_type_of(script_text, recv) is None:
        return (f"receiver {recv!r} has no unique explicit type annotation")
    if not _is_string_literal(first_arg):
        return "target name is not a string literal (runtime-built)"
    return None


def _dynamic_call_verdict(kept_text: str, script_text: str) -> "str | None":
    """契约 11：保留文本里每一处动态调用都要正面归类才放行。

    None = 全部归类放行；字符串 = 首个拒签原因（进披露）。"""
    for m in _DYNAMIC_METHOD_RE.finditer(kept_text):
        name = m.group(2)
        if m.group(1) == ".":  # 有接收者形态：`.call(`
            dot_abs = m.start(1)  # group(1) 恰为该 `.`（仅此一个字符）
            recv = _recv_expr_before(kept_text, dot_abs)
            first = _first_arg(kept_text, m.end() - 1)
            reason = _classify_dyn_call(recv, first, script_text)
            if reason is not None:
                return f".{name}(...): {reason}"
        else:  # 裸形态（隐式 self）
            return (f"bare {name}(...) — implicit self targets the test "
                    "script")
    for m in _CALLABLE_RE.finditer(kept_text):
        args = _args_text(kept_text, m.end() - 1)
        recv_part, _sep, name_part = args.partition(",")
        if not _sep:
            return ("single-argument Callable(...) — unclassifiable "
                    "dynamic dispatch")
        if not _is_string_literal(name_part.strip()):
            return "Callable(...) target name is not a string literal"
        reason = _classify_dyn_call(recv_part.strip(), "''", script_text)
        if reason is not None:
            return f"Callable(...): {reason}"
    return None


# GUT 生命周期钩子——由测试框架隐式调用，无条件纳入证书指纹。
_GUT_HOOKS = frozenset({"before_all", "before_each", "after_each",
                        "after_all"})

# 引擎回调（Godot 虚方法，由引擎调用而非脚本内名字）——无条件纳入。
_ENGINE_CALLBACKS = frozenset({
    "_init", "_ready", "_enter_tree", "_exit_tree", "_process",
    "_physics_process", "_input", "_shortcut_input", "_unhandled_input",
    "_unhandled_key_input", "_notification", "_draw",
    "_get_configuration_warnings", "_validate_property", "_get_property_list",
    "_property_can_revert", "_property_get_revert", "_to_string", "_get",
    "_set", "_has_point", "_clips_label", "_pressed", "_gui_input",
})


def _is_static_func(seg_lines: "list[str]") -> bool:
    return seg_lines[0].strip().startswith("static ")


def _killer_closure_text(segs, test: str) -> "tuple[str, list[str]]":
    """契约 10 组成式：**脚本减去其它 `test_` 函数体，再减去击杀测试够不着
    的非测试函数**，按源码顺序拼接。返回 (kept_text, 被剔除的其它测试名)。

    够得着 = 被调用（`名字(`）或在保留文本里以裸名出现（回调、方法引用，
    含字符串里的名字），并且传递成立。脚本级声明（top 段：extends、
    class_name、成员、常量、preload、enum、signal、内部类、注解）、GUT
    钩子、引擎回调无条件在内。**static 函数不减**——类级 API 可能被外部
    调用，证明不了够不着就不减（红线：不确定不收窄）。减去的充分条件：
    函数名在整个脚本里除自身段外零出现（裸名保守搜索，含字符串）。
    """
    other_tests = [n for k, n, _ in segs
                   if k == "func" and n.startswith("test_") and n != test]
    # 阶段一：脚本减其它测试
    stage1_lines: list[str] = []
    stage1_segs: list[tuple[str, str, list[str]]] = []
    for k, n, seg_lines in segs:
        if k == "func" and n in other_tests:
            continue
        stage1_segs.append((k, n, seg_lines))
        stage1_lines.extend(seg_lines)
    # 阶段二：减去够不着的非测试函数（名字除自身段外零出现）
    drop = _killer_drop_names(stage1_segs, stage1_lines, test)
    kept: list[str] = []
    for k, n, seg_lines in stage1_segs:
        if n in drop:
            continue
        kept.extend(seg_lines)
    return "\n".join(kept), other_tests


def _killer_drop_names(stage1_segs, stage1_lines: "list[str]",
                       test: str) -> set:
    """阶段二（_killer_closure_text 机械抽取）：够不着的非测试函数名集——
    脚本级声明/GUT 钩子/引擎回调/static 函数不减（红线：不确定不收窄）；
    减去的充分条件：函数名在整个脚本里除自身段外零出现（裸名保守搜索，
    含字符串）。"""
    drop: set[str] = set()
    for k, n, seg_lines in stage1_segs:
        if k != "func" or n == test or n in _GUT_HOOKS \
                or n in _ENGINE_CALLBACKS or _is_static_func(seg_lines):
            continue
        outside = [ln for ln in stage1_lines if ln not in set(seg_lines)]
        if not re.search(r"\b" + re.escape(n) + r"\b", "\n".join(outside)):
            drop.add(n)
    return drop


def killer_body_sha1(project_root: str, script_res: str,
                     test_name: str) -> str | None:
    """契约 10：击杀证书指纹 = 脚本减其它 `test_` 函数体，再减击杀测试
    够不着的非测试函数（够得着含裸名出现；脚本级声明、GUT 钩子、引擎
    回调、static 函数无条件在内——见 `_killer_closure_text`）。

    三项守卫（跨行字符串、动态调用未正面归类、裸词引用被剔除的测试名）
    只在同一份保留文本上判；不确定不签发，fail-safe 重跑。
    """
    global _last_body_reason
    fs = _res_to_fs(project_root, script_res)
    try:
        text = fs.read_text(encoding="utf-8", errors="replace")
    except OSError:
        _last_body_reason = "killer script unreadable (I/O error)"
        return None
    test = normalize_test_name(test_name)
    segs = _parse_gd_top_segments(text)
    kept_text, other_tests = _killer_closure_text(segs, test)
    if _has_multiline_string(kept_text):
        _last_body_reason = ("multi-line string literal in the killer "
                             "closure (unanalyzable form) — independence "
                             "not provable")
        return None
    reason = _dynamic_call_verdict(kept_text, text)
    if reason is not None:
        _last_body_reason = reason
        return None
    for n in other_tests:
        if re.search(r"\b" + re.escape(n) + r"\b", kept_text):
            _last_body_reason = (f"references removed sibling test "
                                 f"{n!r} by bare name")
            return None
    if not any(k == "func" and n == test for k, n, _ in segs):
        _last_body_reason = f"killer function {test!r} not found in script"
        return None
    _last_body_reason = None
    return _sha1_text(kept_text)


def _res_to_fs(project_root: str, res_path: str) -> Path:
    return Path(project_root) / res_path.removeprefix("res://")


def deps_closure_sha1(project_root: str, script_res: str,
                      test_name: "str | None" = None,
                      depth: int = 0) -> "str | None":
    """字面量 preload/load 依赖闭包哈希；不确定 → None（保守重跑）。

    BFS：res:// 字面量 → 已存在文件入集（内容 sha1）；.gd 依赖递归展开
    （深度上限防环/防失控）；任何文件读不到（字面量指向运行时生成路径
    等）→ None——闭包不确定即不签发证书。起步字面量取**契约 10 的保留
    文本**（脚本减其它 test_ 函数体、再减够不着的非测试函数——其它测试
    里新加 preload 不失效证书；脚本级声明含顶层 preload 仍失效）。
    ``test_name`` 缺省 = 整脚本口径（兼容面保留）。
    """
    if depth > _DEPS_MAX_DEPTH:
        return None
    root = Path(project_root).resolve()
    seen: set[str] = set()
    lines: list[str] = []

    def walk(res_path: str, level: int) -> bool:
        if res_path in seen:
            return True
        seen.add(res_path)
        fs = _res_to_fs(str(root), res_path)
        sha = _file_sha1(fs)
        if sha is None:
            return False
        lines.append(f"{res_path}:{sha}")
        if fs.suffix == ".gd" and level < _DEPS_MAX_DEPTH:
            try:
                text = fs.read_text(encoding="utf-8", errors="replace")
            except OSError:
                return False
            for ref in _RES_REF_PATTERN.findall(text):
                if not walk(ref, level + 1):
                    return False
        return True

    # DEF-4：击杀脚本自身不计入 deps 闭包——其内容已由 `killer_body_sha1`
    # 覆盖；计入自身会让追加无关测试整体失效。C1：起步文本默认整脚本
    # （兼容面），给 test_name 时收窄到击杀闭包。
    root_fs = _res_to_fs(str(root), script_res)
    try:
        text = root_fs.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    if test_name is not None:
        segs = _parse_gd_top_segments(text)
        text, _other = _killer_closure_text(segs, normalize_test_name(
            test_name))
    for ref in _RES_REF_PATTERN.findall(text):
        if not walk(ref, depth + 1):
            return None
    return _sha1_text("\n".join(sorted(lines)))


def killer_certificate(failures: set[str], ownership, project_root: str,
                       ownership_source: str = "runtime_mapping",
                       script_by_name: "dict[str, str] | None" = None,
                       disclose: "list[tuple[str, str]] | None" = None,
                       ) -> list[dict] | None:
    """完整失败集 → killed_by 证书；任一 killer 归属/闭包不确定 → None。

    None 语义（终案 §3.5）：fail-safe 只偏向重跑——该 entry 下轮差分重跑，
    绝不静默复用。SEE-1728 H/I：test_name 归一化后记入证书；重名时经
    运行流脚本头（script_by_name）按「脚本 + 测试名」归属；不签发的原因
    逐名进 disclose（(归一化名, 卡在哪一步)，仅披露、不改判定）。
    """
    cert: list[dict] = []
    names = getattr(ownership, "_by_name", {}) or {}
    for name in sorted(failures):
        norm = normalize_test_name(name)
        owner_res = ownership.owner_of(norm)
        source = ownership_source
        if owner_res is None and script_by_name:
            header = script_by_name.get(norm)
            if header:
                owner_res = header
                source = "runtime_script_header"
        if owner_res is None:
            if disclose is not None:
                step = ("ambiguous ownership (same test name in multiple "
                        "scripts; no runtime script header)"
                        if norm in names else "owner not found")
                disclose.append((norm, step))
            return None
        killer_sha = killer_body_sha1(project_root, owner_res, norm)
        if killer_sha is None:
            if disclose is not None:
                disclose.append((norm, _last_body_reason
                                 or "killer function body not readable"))
            return None
        deps_sha = deps_closure_sha1(project_root, owner_res, test_name=norm)
        if deps_sha is None:
            if disclose is not None:
                disclose.append((norm, "dependency closure uncertain"))
            return None
        cert.append({"test_name": norm, "script_path": owner_res,
                     "schema": CERT_SCHEMA,
                     "killer_sha1": killer_sha, "deps_sha1": deps_sha,
                     "ownership_source": source})
    return cert


def certificate_valid(killed_by: list, project_root: str) -> bool:
    """复用前证书校验：每个 killer 仍在、内容一致、依赖闭包一致。

    校验只碰 killer 测试与其闭包（定向），绝不整树指纹（终案 §3.5 明确
    拒绝整树 tests 指纹——新增测试不失效旧 killed）。
    """
    if not isinstance(killed_by, list) or not killed_by:
        return False
    for k in killed_by:
        if not isinstance(k, dict):
            return False
        path = k.get("script_path")
        if not isinstance(path, str) or not path.startswith("res://"):
            return False
        # SEE-1728 H：函数级粒度——旧证书（无 killer_sha1 / 旧 schema）
        # 一律失效 → 一次性重跑；函数体、脚本级状态或闭包变了才失效。
        killer_sha = k.get("killer_sha1")
        if not isinstance(killer_sha, str) or not killer_sha:
            return False
        test_name = k.get("test_name")
        if not isinstance(test_name, str) or not test_name:
            return False
        if killer_body_sha1(project_root, path, test_name) != killer_sha:
            return False
        if deps_closure_sha1(project_root, path,
                             test_name=test_name) != k.get("deps_sha1"):
            return False
    return True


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
    skip_parts = {".qa-cache", ".godot", ".git"}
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
                for r in _RES_REF_PATTERN.findall(text))
            or bool(stem_word.search(text.casefold())))


def _res_hits(ref: str, target_res: str) -> bool:
    """res:// 字面量是否指向目标（testscan._ref_hits_target 的独立窄版，
    避免对 scanner 内部签名依赖扩散）。"""
    ref_cf = ref.strip().casefold()
    target_cf = target_res.strip().casefold()
    return ref_cf == target_cf or ref_cf.endswith("/" + target_cf)
