"""SEE-1606 §SPEC-P3 — 脚本粒度 kill 即退（对齐 Stryker `disableBail=false`）。

单一出处面（M3 起宿主协议常量/旋钮挪住 ``gutexec.host_gd``，本模块
再导出；kill 即退语义面仍在此）：
- 开关解析（CLI `--no-kill-bail` / env `GQT_MUTATION_KILL_BAIL`）；默认开启，
  对齐 Stryker 默认 bail（"aborts a unit test run for a mutant as soon as one
  test fails"）。
- 选面判定（face_scripts）：direct-drive 顺序执行只在**gqt 自物化的选择目录**
  （`.gqt-attr-select/<id>/`，平面 wrapper 集）或单脚本 glob 上启用——这两类
  面的脚本清单可零歧义枚举，与 gut_cmdln `-gdir` 的收集结果逐字节一致；
  显式 `--tests` 目录 / `--select full` 全脸的 GUT 收集语义（gutconfig
  prefix/include_subdirs）不在本模块复制，禁用 bail 并具名披露
  （`unsupported_explicit_or_full`），绝不静默改道。
- 早停 marker 解析（`GQT_KILL_BAIL scripts=k/n new_fail=<test>`），宿主与
  Python 分类侧共用同一 marker 契约。
"""

from __future__ import annotations

import os
import re
from pathlib import Path

ENV_KILL_BAIL = "GQT_MUTATION_KILL_BAIL"
SELECT_ROOT = ".gqt-attr-select"  # 与 truth_select.SELECT_ROOT 同值（字符串面）
# 宿主↔Python marker 契约与顺序执行旋钮（chunk 大小、等待上限）是宿主
# GDScript 脚本的协议词汇，定义体物理迁至叶包 ``gutexec.host_gd``（SEE-1679
# M3 零行为抽取）；本模块按名再导出，``killbail.*`` 旧命名空间与值不变。
from ..gutexec.host_gd import (  # noqa: E402,F401 — 协议单源再导出
    BAIL_MARKER,
    DEFAULT_BAIL_CHUNK,
    DEFAULT_HOST_WAIT_MS,
    DIRECT_SCRIPTS_MARKER,
    ENV_BAIL_CHUNK,
    ENV_HOST_WAIT,
    HOST_HUNG_MARKER,
    KILL_BAIL_CHUNK,
    SCRIPTS_FAIL_MARKER,
    SKIP_RED_MARKER,
    TEST_FACE_MARKER,
    resolve_bail_chunk,
    resolve_host_wait_ms,
)

def parse_scripts_progress(tail: str) -> "tuple[int, int] | None":
    """§SPEC-019（K-R2）：直驱宿主的本组进度 marker（已跑/总数）。
    缺席 = 非 marker 通道（不 gate）。"""
    import re as _re
    m = _re.search(rf"{DIRECT_SCRIPTS_MARKER}=(\d+)/(\d+)", tail or "")
    return (int(m.group(1)), int(m.group(2))) if m else None


def parse_gut_timing_marker(tail: str) -> "int | None":
    """§SPEC-019（K-1）：直驱宿主的本组 GUT 实际耗时 marker（毫秒；
    缺席 = None）。"""
    import re as _re
    m = _re.search(r"GQT_GUTTIMING gut_ms=(\d+)", tail or "")
    return int(m.group(1)) if m else None


_SCRIPTS_FAIL_RE = re.compile(rf"{SCRIPTS_FAIL_MARKER} path=(\S+)")
_HOST_HUNG_RE = re.compile(
    rf"{HOST_HUNG_MARKER} waited_ms=(\d+) scripts_run=(\d+)/(\d+)")


def parse_scripts_fail_marker(tail: str) -> "dict | None":
    """宿主脚本清单不可加载 marker → {path}；缺席 = 未触发（None）。"""
    m = _SCRIPTS_FAIL_RE.search(tail or "")
    return {"path": m.group(1)} if m else None


def parse_host_hung_marker(tail: str) -> "dict | None":
    """宿主持久等待 marker → {waited_ms, scripts_run, scripts_total}。"""
    m = _HOST_HUNG_RE.search(tail or "")
    if m is None:
        return None
    return {"waited_ms": int(m.group(1)), "scripts_run": int(m.group(2)),
            "scripts_total": int(m.group(3))}


# SEE-1606 §SPEC-PERF1 / SEE-1726 §SPEC-002：kill-bail 脚本排序。
# 两段语义分开成两个开关值：
# - 新/变更测试优先（`changed`）：SEE-1726 §SPEC-002 的默认调度面——本次
#   prepare 记录的 GUT test_new/test_changed 脚本排最前，其余保原序；
# - 历史杀手降序（`history`）：SEE-1606 §SPEC-PERF1 opt-in（A/A≥3 + 交错
#   A/B≥3 实测收益未超噪声带），在优先组之后对剩余脚本按逐测试证书计数
#   降序排列。
# 显式 off 值 = 关闭两段排序（原序逃生门）。
ENV_TEST_ORDER = "GQT_MUTATION_TEST_ORDER"
_TEST_ORDER_DEFAULT = False
_CERT_SCHEMA = "killer-cert/4"  # identity.CERT_SCHEMA（历史计数只认现行证书）


def resolve_test_order(flag: bool | None = None) -> bool:
    """历史杀手降序开关（SEE-1606 §SPEC-PERF1 opt-in）：显式 flag 最高
    优先；env `history` 即开、off 值关；未设置取默认（实测落定为 False）。"""
    if flag is not None:
        return bool(flag)
    return _order_mode() == "history"


def resolve_priority_order() -> bool:
    """新/变更优先开关（SEE-1726 §SPEC-002 默认面）：仅显式 off 值关断。"""
    return _order_mode() != "off"


def _order_mode() -> str:
    raw = os.environ.get(ENV_TEST_ORDER, "").strip().lower()
    if raw in (*_OFF_VALUES, "off"):
        return "off"
    return "history" if raw == "history" else "changed"


def _canonical_script(script: str, by_basename: "dict[str, str]") -> str:
    """选择目录 wrapper 路径 → 原脚本 res 路径（按 basename 归一）。

    唯一命中才归一；同名歧义保持原样（不猜测归属）。"""
    if ".gqt-attr-select/" not in str(script):
        return script
    cand = by_basename.get(Path(str(script)).name)
    return cand or script


def _basename_index(res_paths) -> dict[str, str]:
    """res 路径集 → basename 索引（同名即剔除，歧义不归一）。"""
    seen: dict[str, str] = {}
    for p in res_paths or ():
        name = Path(str(p)).name
        if name in seen and seen[name] != p:
            seen[name] = ""
            continue
        seen[name] = p
    return {k: v for k, v in seen.items() if v}


def order_scripts_by_history(scripts: list[str],
                             history: "dict[str, int]") -> list[str]:
    """SEE-1606 §SPEC-PERF1：历史击杀数降序，同分/无历史保持**原序**。

    排序仅置换清单——集合成员零变化（verdict 语义不受影响；首个杀手
    可变、证书仍真实）。原序由调用方（face_scripts 的排序枚举）保证
    确定性，故缺失历史的项目行为与现状逐位一致。"""
    return [s for _, s in sorted(
        enumerate(scripts),
        key=lambda t: (-int(history.get(t[1]) or 0), t[0]))]


def order_scripts_by_changed_and_history(
        scripts: list[str], changed_res: "set[str] | None" = None,
        history: "dict[str, int] | None" = None) -> list[str]:
    """SEE-1726 §SPEC-002：新/变更优先 → 逐测试历史击杀降序 → 确定性原序。

    - 优先组 = 命中本次 prepare 变更事件的脚本（按清单原序，集合成员不变）；
    - 剩余脚本在 history 非空时按逐测试证书计数降序（同分/缺失保原序）；
    - 两段证据都空 = 入参原序的副本（不原地改写）。
    排序仅置换清单，绝不增删成员、不重排单脚本内的 GUT 测试函数。"""
    changed = changed_res or set()
    hist = history or {}
    by_basename = _basename_index(changed)
    hist_by_name = _basename_index(hist)
    priority: list[str] = []
    rest: list[tuple[int, str]] = []
    for idx, script in enumerate(scripts):
        canon = _canonical_script(script, by_basename)
        if changed and canon in changed:
            priority.append(script)
        else:
            rest.append((idx, script))

    def _count(item: "tuple[int, str]") -> int:
        idx, script = item
        canon = _canonical_script(script, hist_by_name)
        return int(hist.get(canon) or hist.get(script) or 0)

    rest_sorted = [s for _, s in sorted(rest, key=lambda t: (-_count(t), t[0]))]
    return priority + rest_sorted


def _count_entry_certs(rec, counts: "dict[str, int]") -> None:
    """单条目 killed_by 证书 → 脚本计数（每证 = 一个 killer test）。

    非 dict 条目 / 非 list killed_by / 缺 script_path 一律跳过；显式携带
    非现行 schema（killer-cert/4）的旧证书不参与调度（下轮必重跑）。"""
    killed_by = rec.get("killed_by") if isinstance(rec, dict) else None
    if not isinstance(killed_by, list):
        return
    for cert in killed_by:
        if not isinstance(cert, dict):
            continue
        schema = cert.get("schema")
        if schema is not None and schema != _CERT_SCHEMA:
            continue
        script = cert.get("script_path")
        if script:
            counts[script] = counts.get(script, 0) + 1


def kill_history(project_root: str, target_file: str) -> "dict[str, int]":
    """resume v2 store → 每脚本历史击杀数（killed_by 证书聚合，只读）。

    扫描 `gqt-mutation-resume-v2/*/manifest.json`，rel 命中的 store 逐条目
    聚合 `killed_by[].script_path` 计数——**每条 certificate = 一个 killer
    test**，同一脚本多证书即多杀手（SEE-1726 §SPEC-002 的「逐测试计数聚合
    到脚本」）。显式携带非 `killer-cert/4` schema 的证书（旧版下轮必重跑）
    不参与调度。任何读失败/损坏/无条目 = 该数据缺席（诚实降级 → 确定性
    原序），绝不抛出。"""
    import json
    from ..timing import project_relative
    from .resume2 import RESUME_V2_DIRNAME
    try:
        rel = project_relative(project_root, target_file)
        base = Path(project_root) / ".qa-cache" / RESUME_V2_DIRNAME
        counts: dict[str, int] = {}
        for manifest in base.glob("*/manifest.json"):
            try:
                doc = json.loads(manifest.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if doc.get("rel") != rel:
                continue
            for entry in manifest.parent.glob("*.json"):
                if entry.name == "manifest.json":
                    continue
                try:
                    rec = json.loads(entry.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                _count_entry_certs(rec, counts)
        return counts
    except OSError:
        return {}

FACE_SELECTION_DIR = "selection_dir"
FACE_SINGLE_SCRIPT = "single_script"
FACE_UNSUPPORTED = "unsupported_explicit_or_full"

_OFF_VALUES = ("0", "false", "no")

_BAIL_MARKER_RE = re.compile(
    rf"{BAIL_MARKER} scripts=(\d+)/(\d+) new_fail=(\S+)")


def resolve_kill_bail(flag: bool | None = None) -> bool:
    """有效开关：显式 flag 最高优先；env 关断逃生门；默认开启。"""
    if flag is not None:
        return bool(flag)
    return os.environ.get(ENV_KILL_BAIL, "").strip().lower() \
        not in _OFF_VALUES


def disabled_by(flag: bool | None = None) -> str | None:
    """开关关闭时的归因（具名披露用）：flag / env / None。"""
    if flag is False:
        return "flag"
    if flag is None and os.environ.get(ENV_KILL_BAIL, "").strip().lower() \
            in _OFF_VALUES:
        return "env"
    return None


def face_scripts(project_root: str,
                 tests_glob: str | None) -> tuple[list[str] | None, str]:
    """(脚本清单, face 种类)。None = 该面不支持顺序执行（具名禁用）。

    - 选择目录（`.gqt-attr-select/<id>/`）：平面 wrapper 集，枚举 = 顶层
      `*.gd` 排序——与 gut_cmdln 对该目录的非递归收集一致（wrapper 名继承
      原脚本名，天然满足 prefix 过滤）。
    - 单脚本 glob：清单就是它本身。
    - 其余（显式 --tests 目录 / None 全脸）：GUT 收集语义依赖 gutconfig 的
      prefix/include_subdirs，本模块不复制 → 具名不支持。
    """
    if not tests_glob:
        return None, FACE_UNSUPPORTED
    g = tests_glob.replace("\\", "/")
    if g.endswith(".gd"):
        return [g], FACE_SINGLE_SCRIPT
    root = str(Path(project_root).resolve())
    # res:// 相对项目根，不相对 CWD——必须先拼项目根再 resolve。
    real = str((Path(root) / g.removeprefix("res://")).resolve()) \
        if not g.startswith("/") else g
    sel_marker = f"/{SELECT_ROOT}/"
    if sel_marker in real.replace("\\", "/") and real.startswith(root):
        sel_dir = Path(real)
        if sel_dir.is_dir():
            scripts = sorted(
                f"res://{p.relative_to(Path(root)).as_posix()}"
                for p in sel_dir.glob("*.gd") if p.suffix == ".gd")
            return scripts, FACE_SELECTION_DIR
    return None, FACE_UNSUPPORTED


_SKIP_RED_RE = re.compile(
    rf"{SKIP_RED_MARKER} marked=(\d+) requested=(\d+) names=(\S*)")

_TEST_FACE_RE = re.compile(
    rf"{TEST_FACE_MARKER} requested=(\d+) kept=(\d+) removed=(\d+) "
    rf"whole=(\d+)")
_TEST_FACE_RE_V2 = re.compile(
    rf"{TEST_FACE_MARKER} requested=(\d+) kept=(\d+) removed=(\d+) "
    rf"whole=(\d+) matched=(\d+) overlap_red=(\d+)")


def parse_skip_red_marker(tail: str) -> dict | None:
    """红测试物理跳过 marker → 披露 dict；缺席 = 本腿未发生跳过（None）。"""
    m = _SKIP_RED_RE.search(tail or "")
    if m is None:
        return None
    names = [n for n in m.group(3).split(",") if n]
    return {"marked": int(m.group(1)), "requested": int(m.group(2)),
            "names": names}


def parse_test_face_marker(tail: str) -> dict | None:
    """test 级 allowlist 过滤 marker → 披露 dict（§SPEC-JSON test_face）；
    缺席 = 本腿未启用过滤（None）。"""
    m = _TEST_FACE_RE_V2.search(tail or "")
    if m is not None:
        return {"requested": int(m.group(1)), "kept": int(m.group(2)),
                "removed": int(m.group(3)),
                "whole_script_fallback": int(m.group(4)),
                # SEE-1610 L1：对账闭合桶（matched + overlap_red == requested
                # 的配对数口径；red 先删后留的重叠单列）。
                "matched_pairs": int(m.group(5)),
                "overlap_red": int(m.group(6))}
    m = _TEST_FACE_RE.search(tail or "")
    if m is None:
        return None
    return {"requested": int(m.group(1)), "kept": int(m.group(2)),
            "removed": int(m.group(3)), "whole_script_fallback":
                int(m.group(4))}


# SEE-1610 §SPEC-IMPL：test 筛选开关（照 kill 即退先例：默认开启，显式
# flag 最高优先，env 关断逃生门）。仅对 line 选面且有组内映射的腿生效。
ENV_TEST_FILTER = "GQT_MUTATION_TEST_FILTER"


def resolve_test_filter(flag: bool | None = None) -> bool:
    if flag is not None:
        return bool(flag)
    return os.environ.get(ENV_TEST_FILTER, "").strip().lower() \
        not in _OFF_VALUES


def test_filter_disabled_by(flag: bool | None = None) -> str | None:
    if flag is False:
        return "flag"
    if flag is None and os.environ.get(ENV_TEST_FILTER, "").strip().lower() \
            in _OFF_VALUES:
        return "env"
    return None


def parse_bail_marker(tail: str) -> dict | None:
    """宿主早停 marker → 披露 dict；缺席 = 未早停（None）。"""
    m = _BAIL_MARKER_RE.search(tail or "")
    if m is None:
        return None
    return {"scripts_run": int(m.group(1)), "scripts_total": int(m.group(2)),
            "new_failure": m.group(3)}


def disclosure(enabled: bool, face_kind: str, scripts_n: int | None,
               disabled_by_reason: str | None) -> dict:
    """summary 级 kill_bail 披露（条件在场性由调用方决定，键恒给）。"""
    return {"enabled": bool(enabled), "face": face_kind,
            "scripts": scripts_n, "disabled_by": disabled_by_reason}
