"""SEE-1695 §SPEC-002/007/008：c3r6 门槛用例录制回放接缝单源。

case_b / case_d / case_e 改录制回放：场景步内的引擎调用（mutation 冷通道
GUT、measurement 建图 GUT、命中合并读回）经本模块统一包装——record 模式
包真引擎落录制件，replay 模式按条目 (site, sig) 命中未消费录制条目、
零引擎返回（顺序无关，运行时序列进披露）。录制件由真实引擎生成并带
来源（manifest.provenance），重录比对收敛到语义投影/判定不变量
（replay_compare.compare_recordings），篡改与过期均具名失败。

约束映射：
- 录制件真实性：record 只包真引擎（GQT_GODOT_BIN 解析的 real godot），
  录制入口要求调用方先行 `require_real_godot()`（marker 用例/驱动脚本侧）。
- 非空壳：replay 按序消费、签名不符即抛 ReplayMismatch；漏接缝落到
  conftest 的 stub 引擎（空输出）→ 断言失败显式暴露，不静默空过。
- 快车道零引擎：replay 不解析、不拉起任何引擎二进制。
"""

from __future__ import annotations

import hashlib
import inspect
import json
import re
import threading
from pathlib import Path
from types import SimpleNamespace

from tests.support.replay_contract import (  # noqa: F401 — 公开再导出
    REPLAY_FINGERPRINT_CONTRACT,
    contract_mismatch_message,
    sequence_diff,
    verdict_projection,
)
from tests.support.replay_store import (  # noqa: F401 — 公开再导出（单源 store）
    FINGERPRINT_SKIP_FILES as _FINGERPRINT_SKIP_FILES,
    FINGERPRINT_SKIP_PREFIXES as _FINGERPRINT_SKIP_PREFIXES,
    FINGERPRINT_VOLATILE_KEYS as _FINGERPRINT_VOLATILE_KEYS,
    PRUNE_GLOBS,
    PRUNE_KEEP,
    REPLAY_SCHEMA,
    _digest_normalized_entries,
    _is_runtime_lock,
    _normalize_map_json,
    _pid_rank_normalize,
    _sha256_text,
    _sub_slash_prefix,
    capture_provenance,
    denormalize_text,
    load_recording,
    materialize_template,
    normalize_text,
    semantic_digest,
    snapshot_content_digest,
    snapshot_template,
    template_fingerprint,
    verify_manifest,
    verify_template_state,
)


def _canonical_key(x) -> str:
    return json.dumps(x, ensure_ascii=False, sort_keys=True,
                      default=str)


def _digest_entries_of(manifest_or_entries):
    if isinstance(manifest_or_entries, dict):
        return _digest_normalized_entries(manifest_or_entries)
    return manifest_or_entries


def sequence_diverged(stored, fresh) -> bool:
    """归一化条目序列是否发散（stored/fresh 可为 manifest 或条目列表）。"""
    return _digest_entries_of(stored) != _digest_entries_of(fresh)

# ────────────────────────────── 接缝登记 ──────────────────────────────

# (site 名, 模块点, 属性)——同 site 多绑定点全补（晚绑定/导入期绑定并存）。
# worker_leg 打在 WorkerSession.run_leg 类方法上：常驻直驱会话的逐腿
# 引擎结果（WorkerLegResult 全字段）录制/回放；会话状态机（parity、
# canary、致命处置、冷降级）仍由产品代码真实运行。
SEAM_TARGETS: list[tuple[str, str, str]] = [
    ("mutation_cold_gut", "godot_qa_toolkit.mutation.runner",
     "_run_gut_on_project"),
    ("measurement_gut", "godot_qa_toolkit.measurement.baseline",
     "_run_one_gut"),
    ("measurement_gut", "godot_qa_toolkit.measurement.increment_runner",
     "_run_one_gut"),
    ("measurement_gut", "godot_qa_toolkit.measurement.diagnose",
     "_run_one_gut"),
    ("measurement_gut", "godot_qa_toolkit.measurement.shadowio",
     "_run_one_gut"),
    ("hits_merged", "godot_qa_toolkit.measurement.shadowio",
     "_read_hits_merged"),
    # 探针 sink 读取（引擎内 pre-run hook 写 user:// 命中文件，回放无
    # 引擎则文件不存在——命中集必须随录制件回放，否则行事实缺失把
    # 通过测试挤出判定表宇宙（case_d 实证）。
    ("probe_hits", "godot_qa_toolkit.coverage.runner", "read_hits"),
    ("probe_hits", "godot_qa_toolkit.measurement.orchestrator",
     "read_hits"),
    ("probe_hits", "godot_qa_toolkit.measurement.diagnose", "read_hits"),
    # 归属证据/注册表 sink 读取（增量臂行事实与身份表的真正来源；
    # case_d 实证：缺这条接缝时 mixed_pass 的行事实丢失、不进判定表）。
    ("attr_merged", "godot_qa_toolkit.measurement.shadowio",
     "_read_attr_merged"),
    ("attr_merged", "godot_qa_toolkit.measurement.attribution",
     "_read_attr_merged"),
    ("attr_merged", "godot_qa_toolkit.measurement.increment",
     "_read_attr_merged"),
    ("registries", "godot_qa_toolkit.measurement.shadowio",
     "_read_registries"),
    ("registries", "godot_qa_toolkit.measurement.attribution",
     "_read_registries"),
    ("registries", "godot_qa_toolkit.measurement.increment",
     "_read_registries"),
    ("worker_leg", "godot_qa_toolkit.gutexec.resident", "WorkerSession"),
]


def _import_attr(module_name: str, attr: str):
    import importlib

    mod = importlib.import_module(module_name)
    return mod, getattr(mod, attr)


def _norm_exec_root(v, root: str, home: str) -> str:
    """槽化执行根身份归一（SEE-1810 DEF-5 保真度）：D12 后引擎腿在
    `<ROOT>/.qa-cache/gqt-exec-slots/…` 槽内拉起，录制件的语义身份是
    项目根——槽副本路径折叠回 {ROOT}；其余路径归一不变。站点顺序、
    gut_args、输出回放校验全部保持。"""
    v = str(v)
    marker = str(root).rstrip("/") + "/.qa-cache/gqt-exec-slots/"
    if v.startswith(marker):
        v = root
    return normalize_text(v, root, home)


def _sig_mutation_cold_gut(args, kwargs, root: str, home: str) -> dict:
    proj = args[0] if args else kwargs.get("project_root", "")
    tests_glob = args[2] if len(args) > 2 else kwargs.get("tests_glob")
    return {"root": _norm_exec_root(proj, root, home),
            "tests_glob": tests_glob}


def _sig_measurement_gut(args, kwargs, root: str, home: str) -> dict:
    proj = args[0] if args else kwargs.get("project_root", "")
    gut_args = args[1] if len(args) > 1 else kwargs.get("gut_args", [])
    return {"root": _norm_exec_root(proj, root, home),
            "gut_args": [normalize_text(str(a), root, home)
                         for a in (gut_args or [])]}


def _sig_hits_merged(args, kwargs, root: str, home: str) -> dict:
    rel = args[2] if len(args) > 2 else kwargs.get("rel")
    return {"rel": rel}


def _sig_worker_leg(args, kwargs, root: str, home: str) -> dict:
    # run_leg(self, leg, target_res, mutant_sha256, closure, tests_glob, ...)
    return {"leg": args[1] if len(args) > 1 else kwargs.get("leg"),
            "target_res": args[2] if len(args) > 2 else kwargs.get(
                "target_res"),
            "mutant_sha": args[3] if len(args) > 3 else kwargs.get(
                "mutant_sha256"),
            "closure": list(args[4] or []) if len(args) > 4 else None}


def _sig_probe_hits(args, kwargs, root: str, home: str) -> dict:
    # _read_hits(project_root, sink_name, manifest)
    proj = args[0] if args else kwargs.get("project_root", "")
    sink = args[1] if len(args) > 1 else kwargs.get("sink_name")
    return {"root": _norm_exec_root(proj, root, home),
            "sink": sink}


def _sig_attr_merged(args, kwargs, root: str, home: str) -> dict:
    # _read_attr_merged(root, run_uuid, rel, xdg_homes, consume)
    rel = args[2] if len(args) > 2 else kwargs.get("rel")
    return {"rel": rel}


def _sig_registries(args, kwargs, root: str, home: str) -> dict:
    # _read_registries(root, run_uuid, xdg_homes, consume=True)——SEE-1705
    # 收口三（§SPEC-005④）：真实签名（root 归一 + run_uuid 归一 +
    # consume 口径），换参回放具名失败，不再是无差别空签名。
    proj = args[0] if args else kwargs.get("project_root", "")
    run_uuid = args[1] if len(args) > 1 else kwargs.get("run_uuid", "")
    consume = args[3] if len(args) > 3 else kwargs.get("consume", True)
    return {"root": _norm_exec_root(proj, root, home),
            "run_uuid": normalize_text(str(run_uuid), root, home),
            "consume": bool(consume)}


LEDGER_LEG_SITE_NAMES = (
    "ledger_gut_inst",
    "ledger_gut_uninst",
    "ledger_gh",
)

# 原生账本闭环 GUT 插桩/非插桩/Gherkin 三腿公开方法（LedgerLegRunner）
LEDGER_LEG_METHODS = (
    ("ledger_gut_inst", "measure_gut_instrumented"),
    ("ledger_gut_uninst", "measure_gut_uninstrumented"),
    ("ledger_gh", "measure_gherkin"),
)


def _leg_arg(args, kwargs, idx, name, default=None):
    if len(args) > idx:
        return args[idx]
    return kwargs.get(name, default)


def _norm_str_seq(seq, root: str, home: str) -> list:
    return sorted(normalize_text(str(x), root, home) for x in (seq or []))


def _norm_opt_str_seq(seq, root: str, home: str):
    if seq is None:
        return None
    if isinstance(seq, (list, tuple, set, frozenset)):
        return _norm_str_seq(seq, root, home)
    return normalize_text(str(seq), root, home)


def _sig_ledger_gut_inst(args, kwargs, root: str, home: str) -> dict:
    # measure_gut_instrumented(self, project_root, instrument_rels, script_names, timeout_s, ...)
    # 并发宽度 workers/分片数与派生插桩模板字典属执行调度/可从目标文件重算信息；
    # run_uuid/csv 输出路径/执行器句柄是本次运行临时句柄——均不进语义签名。
    # 目标脚本/插桩文件集排序保多重集归一（不同目标集绝不折叠成相同 sig）。
    return {
        "m": "inst",
        "root": _norm_exec_root(_leg_arg(args, kwargs, 1, "project_root"), root, home),
        "inst": _norm_str_seq(_leg_arg(args, kwargs, 2, "instrument_rels"), root, home),
        "scripts": _norm_str_seq(_leg_arg(args, kwargs, 3, "script_names"), root, home),
        "timeout_s": _leg_arg(args, kwargs, 4, "timeout_s"),
        "gut_dirs": _norm_opt_str_seq(kwargs.get("gut_dirs"), root, home),
    }


def _sig_ledger_gut_uninst(args, kwargs, root: str, home: str) -> dict:
    # measure_gut_uninstrumented(self, project_root, script_rels, timeout_s, *, csv_log_path=None, ...)
    return {
        "m": "uninst",
        "root": _norm_exec_root(_leg_arg(args, kwargs, 1, "project_root"), root, home),
        "scripts": _norm_str_seq(_leg_arg(args, kwargs, 2, "script_rels"), root, home),
        "timeout_s": _leg_arg(args, kwargs, 3, "timeout_s"),
        "mark_current_test": kwargs.get("mark_current_test", True),
        "gut_dirs": _norm_opt_str_seq(kwargs.get("gut_dirs"), root, home),
    }


def _sig_ledger_gh(args, kwargs, root: str, home: str) -> dict:
    # measure_gherkin(self, project_root, feature_keys, instrument_rels, timeout_s, ...)
    return {
        "m": "gh",
        "root": _norm_exec_root(_leg_arg(args, kwargs, 1, "project_root"), root, home),
        "feature_keys": _norm_str_seq(_leg_arg(args, kwargs, 2, "feature_keys"), root, home),
        "inst": _norm_str_seq(_leg_arg(args, kwargs, 3, "instrument_rels"), root, home),
        "timeout_s": _leg_arg(args, kwargs, 4, "timeout_s"),
    }


_MATCH_PROJECTION_DROP = ("workers", "shards", "templates")


def _sig_for_match(site: str, sig):
    """回放匹配键归一投影：对录制条目 sig 与运行时 sig 对称应用，剔除纯并发
    宽度与可从目标集重算的插桩模板文本字段（与 `mutation_cold_gut` 签名不含
    `--jobs` 同理）；目标脚本/feature/插桩文件集、root、timeout_s、gut_dirs
    等语义输入全部保留，绝不把不同目标集折叠成相同签名。"""
    if not isinstance(sig, dict) or site not in LEDGER_LEG_SITE_NAMES:
        return sig
    return {k: v for k, v in sig.items() if k not in _MATCH_PROJECTION_DROP}


def _map_strings(v, fn):
    if isinstance(v, str):
        return fn(v)
    if isinstance(v, dict):
        return {k: _map_strings(x, fn) for k, x in v.items()}
    if isinstance(v, list):
        return [_map_strings(x, fn) for x in v]
    if isinstance(v, tuple):
        return tuple(_map_strings(x, fn) for x in v)
    if isinstance(v, (set, frozenset)):
        return type(v)(_map_strings(x, fn) for x in v)
    return v


def _capture_ledger_csv_files(result, kwargs, root: str, home: str) -> dict:
    paths = []
    if isinstance(result, dict):
        for p in (result.get("csv_log_paths") or []):
            if p:
                paths.append(str(p))
    cp = kwargs.get("csv_log_path")
    if cp:
        paths.append(str(cp))
    out = {}
    for p in paths:
        fp = Path(p)
        if fp.is_file():
            key = normalize_text(str(fp.resolve()), root, home)
            out[key] = normalize_text(
                fp.read_text(encoding="utf-8", errors="replace"), root, home)
    return out


def _restore_ledger_csv_files(entry: dict, root: str, home: str) -> None:
    for norm_path, text in (entry.get("files") or {}).items():
        real_p = Path(denormalize_text(norm_path, root, home))
        real_p.parent.mkdir(parents=True, exist_ok=True)
        real_p.write_text(denormalize_text(text, root, home), encoding="utf-8")


def _pack_ledger_result(result, root: str, home: str):
    return _to_jsonable(_map_strings(result, lambda s: normalize_text(s, root, home)))


def _unpack_ledger_result(entry: dict, root: str, home: str):
    raw = _from_jsonable(entry["payload"])
    return _map_strings(raw, lambda s: denormalize_text(s, root, home))


_SIG_BY_SITE = {
    "mutation_cold_gut": _sig_mutation_cold_gut,
    "measurement_gut": _sig_measurement_gut,
    "hits_merged": _sig_hits_merged,
    "worker_leg": _sig_worker_leg,
    "probe_hits": _sig_probe_hits,
    "attr_merged": _sig_attr_merged,
    "registries": _sig_registries,
    "ledger_gut_inst": _sig_ledger_gut_inst,
    "ledger_gut_uninst": _sig_ledger_gut_uninst,
    "ledger_gh": _sig_ledger_gh,
}


def _to_jsonable(v):
    """递归 JSON 化：set/tuple 与非字符串键 dict 全部带标签编码（pid /
    slot 的 int 键与 (probe, slot) 元组必须保形，消费方按原类型 join）。"""
    if isinstance(v, (set, frozenset)):
        return {"__set__": sorted((_to_jsonable(x) for x in v),
                                  key=lambda x: json.dumps(x,
                                                           sort_keys=True))}
    if isinstance(v, tuple):
        return {"__tuple__": [_to_jsonable(x) for x in v]}
    if isinstance(v, dict):
        if all(isinstance(k, str) for k in v):
            return {k: _to_jsonable(x) for k, x in v.items()}
        return {"__pairs__": [[_to_jsonable(k), _to_jsonable(x)]
                              for k, x in v.items()]}
    if isinstance(v, (list, int, float, str, bool)) or v is None:
        return v
    return str(v)


def _from_jsonable(v):
    if isinstance(v, dict):
        if "__set__" in v:
            return {_from_jsonable(x) for x in v["__set__"]}
        if "__tuple__" in v:
            return tuple(_from_jsonable(x) for x in v["__tuple__"])
        if "__pairs__" in v:
            return {_from_jsonable(k): _from_jsonable(x)
                    for k, x in v["__pairs__"]}
        return {k: _from_jsonable(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_from_jsonable(x) for x in v]
    return v


def _serialize_leg(r) -> dict:
    """WorkerLegResult → JSON 面载荷（set/tuple 保形）。"""
    out = {}
    for f in r.__dataclass_fields__:
        v = getattr(r, f)
        if f == "failing_tests":
            v = sorted(v)
        elif f == "failing_scripts":
            v = sorted([list(x) for x in v])
        out[f] = v
    return out


def _deserialize_leg(d: dict):
    from godot_qa_toolkit.gutexec.resident import WorkerLegResult

    kw = dict(d)
    kw["failing_tests"] = set(d.get("failing_tests") or [])
    kw["failing_scripts"] = {tuple(x)
                             for x in (d.get("failing_scripts") or [])}
    return WorkerLegResult(**kw)


class _SeamRecorder:
    """record 模式包装器：调真引擎、按 site 落一条 entry。"""

    def __init__(self, entries: list, root: str, home: str):
        self.entries = entries
        self.root = root
        self.home = home
        self._ledger_tls = threading.local()

    def wrap(self, site: str, real):
        sig_fn = _SIG_BY_SITE[site]

        def wrapper(*args, **kwargs):
            sig = sig_fn(args, kwargs, self.root, self.home)
            is_leg = site in LEDGER_LEG_SITE_NAMES
            depth = getattr(self._ledger_tls, "depth", 0)
            if is_leg:
                self._ledger_tls.depth = depth + 1
            try:
                result = real(*args, **kwargs)
            finally:
                self._ledger_tls.depth = depth
            if depth > 0:
                # 原生腿缝在边界录制；腿内 shadowio 内层读属该腿内部实现，
                # 不重复落录制清单，避免回放只走外缝时内层条目永久未消费。
                # 线程局部 depth 保证并发腿线程之间互不误抑制。
                return result
            if site == "mutation_cold_gut":
                rc, tail = result
                self.entries.append({
                    "site": site, "sig": sig, "rc": int(rc),
                    "out": normalize_text(tail or "", self.root, self.home)})
            elif site == "measurement_gut":
                completed, _wall = result
                self.entries.append({
                    "site": site, "sig": sig,
                    "rc": int(completed.returncode),
                    "out": normalize_text(completed.stdout or "",
                                          self.root, self.home),
                    "err": normalize_text(getattr(completed, "stderr", "")
                                          or "", self.root, self.home)})
            elif site == "worker_leg":
                self.entries.append({
                    "site": site, "sig": sig,
                    "result": _serialize_leg(result)})
            elif site == "attr_merged":
                self.entries.append({
                    "site": site, "sig": sig,
                    "payload": _to_jsonable(result)})
            elif site == "registries":
                self.entries.append({
                    "site": site, "sig": sig,
                    "payload": [_to_jsonable(x) for x in result]})
            elif site in LEDGER_LEG_SITE_NAMES:
                self.entries.append({
                    "site": site, "sig": sig,
                    "payload": _pack_ledger_result(result, self.root, self.home),
                    "files": _capture_ledger_csv_files(result, kwargs, self.root, self.home)})
            else:  # hits_merged / probe_hits（命中集 + 探针点火数）
                hits, probes = result
                self.entries.append({
                    "site": site, "sig": sig,
                    "hits": sorted(int(h) for h in hits),
                    "probes_fired": int(probes)})
            return result

        try:
            wrapper.__signature__ = inspect.signature(real)
        except (TypeError, ValueError):
            pass
        return wrapper


class ReplayMismatch(AssertionError):
    """回放签名/序不匹配——具名失败（非空壳底线）。"""


def _entry_bytes(entry: dict, site: str, root: str, home: str):
    """录制 entry → 回放返回值（同一 entry 字节的还原形态）。"""
    if site in LEDGER_LEG_SITE_NAMES:
        _restore_ledger_csv_files(entry, root, home)
        return _unpack_ledger_result(entry, root, home)
    if site == "mutation_cold_gut":
        return (entry["rc"], denormalize_text(entry["out"], root, home))
    if site == "measurement_gut":
        return (SimpleNamespace(
            returncode=entry["rc"],
            stdout=denormalize_text(entry["out"], root, home),
            stderr=denormalize_text(entry.get("err", ""), root, home)), 0.0)
    if site == "worker_leg":
        return _deserialize_leg(entry["result"])
    if site == "attr_merged":
        return _from_jsonable(entry["payload"])
    if site == "registries":
        return tuple(_from_jsonable(x) for x in entry["payload"])
    return set(entry["hits"]), entry["probes_fired"]


class ReplayUnrecordedInput(ReplayMismatch):
    """SEE-1823 D-002：回放调用到录制集中不存在（sig 不在任何剩余录制
    条目）的引擎输入——未录制输入具名失败，绝不返回其它 entry 字节。
    诊断消息同时点出未命中输入与最可能关联的未消费录制条目（exhausted
    / site drift / signature mismatch）供人判断原因。"""


def _unrecorded_message(site: str, expected, unconsumed: list,
                        entries: list) -> str:
    diag = ""
    if not unconsumed:
        diag = "; entries exhausted（录制条目已全部消费）"
    else:
        idx = unconsumed[0]
        nxt = entries[idx]
        same_site = [e for e in (entries[i] for i in unconsumed)
                     if e.get("site") == site]
        if nxt.get("site") != site:
            diag = (f"; nearest unconsumed entry #{idx} site drift: "
                    f"recorded={nxt.get('site')} wrapping={site}")
        elif same_site:
            diag = (f"; signature mismatch at {site}[{idx}]: recorded="
                    f"{same_site[0].get('sig')} replayed={expected}")
    return (f"未录制输入/未命中 site: replay has no unconsumed entry for "
            f"site={site} sig={expected} (recorded={len(entries)} "
            f"unconsumed={len(unconsumed)}){diag}")


class _SeamPlayer:
    """replay 模式包装器（SEE-1823 D-002 解耦）：在未消费条目里找
    **站点与签名均相等**的一条消费——无数据依赖的纯内部读调用顺序对调
    （或插入纯内存读）不因此误判；录制集里不存在的新引擎输入具名
    ReplayUnrecordedInput，绝不乱喂其它 entry 字节。每次消费把实际
    返回的条目记录到 ``runtime_entries``（回放运行时序列），供披露面
    与「录制序 vs 运行序」差异比对（HIGH-2 修复）。"""

    def __init__(self, manifest: dict, root: str, home: str):
        self.entries = manifest["entries"]
        self.root = root
        self.home = home
        self.consumed: set = set()
        self.consumed_order: list = []
        self.runtime_entries: list = []
        self._index: dict = {}
        for i, e in enumerate(self.entries):
            key = (e.get("site"), _canonical_key(_sig_for_match(e.get("site"), e.get("sig"))))
            self._index.setdefault(key, []).append(i)

    @property
    def unconsumed(self) -> list:
        return [i for i in range(len(self.entries))
                if i not in self.consumed]

    def wrap(self, site: str, _real):
        sig_fn = _SIG_BY_SITE[site]

        def wrapper(*args, **kwargs):
            expected = sig_fn(args, kwargs, self.root, self.home)
            key = (site, _canonical_key(_sig_for_match(site, expected)))
            bucket = self._index.get(key) or []
            idx = next((i for i in bucket if i not in self.consumed), None)
            if idx is None:
                raise ReplayUnrecordedInput(_unrecorded_message(
                    site, expected, self.unconsumed, self.entries))
            self.consumed.add(idx)
            self.consumed_order.append(idx)
            entry = self.entries[idx]
            self.runtime_entries.append(entry)
            return _entry_bytes(entry, site, self.root, self.home)

        try:
            wrapper.__signature__ = inspect.signature(_real)
        except (TypeError, ValueError):
            pass
        return wrapper


class ReplayDisclosure:
    """回放披露面（SEE-1823 D-002）：非语义序列差异不判红但可核查。

    ``runtime_entries`` 是回放实际消费的条目序列（录制序 vs 运行序的
    差异由此真实可比，HIGH-2 修复）。"""

    def __init__(self, entries: list, runtime_entries: "list | None" = None,
                 consumed_order: "list | None" = None):
        self.entries = entries
        self.runtime_entries = list(runtime_entries or [])
        self.consumed = list(consumed_order or [])

    def summary(self) -> dict:
        unconsumed = [i for i in range(len(self.entries))
                      if i not in self.consumed]
        order = self.consumed
        return {
            "total_entries": len(self.entries),
            "consumed_entries": len(self.consumed),
            "runtime_entries": len(self.runtime_entries),
            "unconsumed_entries": [
                {"index": i, "site": self.entries[i].get("site")}
                for i in unconsumed],
            "order_changed": any(
                order[i] > order[i + 1] for i in range(len(order) - 1)),
        }


class _SeamHarness:
    """安装/卸载全部接缝包装器。record 与 replay 共用安装面。"""

    def __init__(self, mode: str, entries: list, root: str, home: str):
        self.mode = mode
        self._backup: list = []
        self._entries = entries
        self._root = root
        self._home = home
        impl = _SeamRecorder(entries, root, home) if mode == "record" \
            else _SeamPlayer({"entries": entries}, root, home)
        self._impl = impl
        self.disclosure: "ReplayDisclosure | None" = None

    def __enter__(self):
        # 两阶段：先完成全部目标模块的导入/属性解析，再统一安装包装器。
        # 边装边导入会使后导入模块的导入期绑定（如 increment 的
        # `from .shadowio import _read_attr_merged`）捕获已装包装器，
        # 被下方 wrap 再次包裹——一次真实调用记两条（回放还会双消费
        # 录制条目）。导入前置后所有绑定均指向原函数。
        resolved = [
            (site, attr, *_import_attr(module_name, attr))
            for site, module_name, attr in SEAM_TARGETS]
        seen = set()
        for site, attr, mod, target in resolved:
            if site == "worker_leg":
                # 类方法补丁：attr 是类，接缝打在其 run_leg 方法上
                if site in seen:
                    continue
                seen.add(site)
                real = getattr(target, "run_leg")
                self._backup.append((target, "run_leg", real))
                setattr(target, "run_leg", self._impl.wrap(site, real))
                continue
            key = (id(mod), attr)
            if key in seen:
                continue
            seen.add(key)
            self._backup.append((mod, attr, target))
            setattr(mod, attr, self._impl.wrap(site, target))
        _, cls = _import_attr("godot_qa_toolkit.measurement.ledger_legs",
                              "LedgerLegRunner")
        for site, meth in LEDGER_LEG_METHODS:
            real_m = getattr(cls, meth)
            self._backup.append((cls, meth, real_m))
            setattr(cls, meth, self._impl.wrap(site, real_m))
        return self

    def __exit__(self, *exc):
        for owner, attr, real in reversed(self._backup):
            setattr(owner, attr, real)
        if exc[0] is None and isinstance(self._impl, _SeamPlayer):
            self.disclosure = ReplayDisclosure(
                self._impl.entries,
                runtime_entries=self._impl.runtime_entries,
                consumed_order=self._impl.consumed_order)
            if self._impl.unconsumed:
                first = self._impl.entries[self._impl.unconsumed[0]]
                raise ReplayMismatch(
                    f"replay entries not fully consumed: "
                    f"consumed={len(self._impl.consumed)} "
                    f"recorded={len(self._impl.entries)} "
                    f"first_unconsumed={first.get('site')} — 回放未触达"
                    f"全部接缝条目（漏调或早退）")
        return False


def record_seams(entries: list, root: str, home: str) -> _SeamHarness:
    return _SeamHarness("record", entries, root, home)


def replay_seams(manifest: dict, root: str, home: str) -> _SeamHarness:
    return _SeamHarness("replay", manifest["entries"], root, home)





def _current_toolchain_report_hash(root: Path) -> "str | None":
    """当前进程工具链身份的 report_recipe_hash（SEE-1726 CI 修复）。

    录制件的 map 嵌有录制时工具链哈希（含**已安装 gqt 包元数据版本**，
    `inject_toolchain`）；pyproject 版本 bump 后安装元数据随之变化，
    存面哈希与运行时计算必然漂移——物化时以当前身份重算对齐（仅替换
    该一字段；不可得时保持存面，不伪造）。真机重录比对（real-godot）
    不要求两侧该字段同值：跨 run 差异由模板指纹挥发键剔除
    （SEE-1751），不进指纹。"""
    try:
        from godot_qa_toolkit.attrmap.map_source import \
            _current_report_recipe_hash_cached

        _current_report_recipe_hash_cached.cache_clear()
        return _current_report_recipe_hash_cached(str(root), "")
    except Exception:  # noqa: BLE001 — 不可得保持存面（不伪造身份）
        return None


# SEE-1823 D-002：录制件存储/校验/归一化原语单源迁 replay_store（本模块
# 头部再导出，消费面 rs.* 形态不变；store 自包含归一化/摘要原语，无环）。
def realign_template_map_toolchain(root: Path) -> None:
    """SEE-1726 CI 修复：物化后的嵌入 map ``report_recipe_hash`` 重算为
    **当前进程工具链身份**（仅替换该一字段；不可得时保持存面）。

    必须在回放环境（CaseEnv，版本 stub 已生效）**之内**调用：godot/gut
    面取录制值、gqt 包面取运行值，与回放体内产品自算哈希同源；否则物化
    期与体内两算不一致，回放开局即 stale → 走录制未覆盖的全量重建腿
    （PR #124 CI 三红根因）。产品新鲜判定语义零改动。"""
    if not (root / ".qa-cache" / "attribution-map.json").is_file():
        return
    current = _current_toolchain_report_hash(root)
    if not current:
        return
    map_path = root / ".qa-cache" / "attribution-map.json"
    try:
        doc = json.loads(map_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if not isinstance(doc, dict) or not doc.get("report_recipe_hash"):
        return
    doc["report_recipe_hash"] = current
    map_path.write_text(json.dumps(doc, ensure_ascii=False),
                        encoding="utf-8")
