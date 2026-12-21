"""Godot 版本探测（SEE-1771 r5 中立化：多域共用基座归执行层）。

`godot --version` 原始探测与精确版本串取值，进程内同源缓存（键 =
二进制路径 + mtime_ns）。消费方：mutation.identity（V1 身份指纹口径）与
measurement.instrument（V3 工具链注入口径）——两站点按各自既有超时/
取值/失败语义派生，本模块只提供唯一一次原始探测。
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from .engine import run_godot

_ENV_UNRESOLVED_PREFIX = "unresolved:"

# _inject_toolchain 并入本同源缓存；只缓存**可用探测**（rc=0 且 stdout
# 非空）。探测失败不新增缓存（M11 复核口径）：子进程异常（未跑成）与
# 跑完但 rc≠0 / stdout 为空的探测一律不缓存——下次调用重新探测。各站点
# 按自己的既有超时/取值/失败语义派生（V1=stdout 全文 strip + unresolved
# 兜底；V3=rc 门 + 首行，失败保持原值）。不新增磁盘缓存。
_VERSION_PROBE_CACHE: dict[tuple[str, int], tuple[int, str, str]] = {}
_VERSION_CACHE: dict[tuple[str, int], str] = {}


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
