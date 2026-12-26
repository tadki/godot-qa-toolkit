"""SEE-1695 §SPEC-002/007/008：c3r6 门槛用例录制回放接缝单源。

case_b / case_d / case_e 改录制回放：场景步内的引擎调用（mutation 冷通道
GUT、measurement 建图 GUT、命中合并读回）经本模块统一包装——record 模式
包真引擎落录制件，replay 模式按 (site, 序) 消费录制件、零引擎返回。录制件
由真实引擎生成并带来源（manifest.provenance），重录比对按 semantic_digest
判一致，篡改与过期均具名失败。

约束映射：
- 录制件真实性：record 只包真引擎（GQT_GODOT_BIN 解析的 real godot），
  录制入口要求调用方先行 `require_real_godot()`（marker 用例/驱动脚本侧）。
- 非空壳：replay 按序消费、签名不符即抛 ReplayMismatch；漏接缝落到
  conftest 的 stub 引擎（空输出）→ 断言失败显式暴露，不静默空过。
- 快车道零引擎：replay 不解析、不拉起任何引擎二进制。
"""


from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from types import SimpleNamespace

REPLAY_SCHEMA = "gqt-replay/1"

# 挥发态剪除：影子槽/池/引擎槽位锁按 PID+时间戳命名，逐 run 不同；
# 逐 run 自行重建，不在录制快照内（重录比对也不比它们）。
# addons/gut 主体是引擎侧资源——回放零引擎、产品路径只消费项目文件与
# map。例外（PRUNE_KEEP）：plugin.cfg / version.cfg 进入 recipe 工具链
# 面哈希（_probe_toolchain 按文件字节哈希）；gut.gd 是直驱宿主可用性
# 检查位。.godot 必须保留：prewarm 证明的 input/output digest 覆盖导入
# 缓存树，剪掉会把回放侧的 fresh_skip 打成 re-import 双导入腿（实证）。
PRUNE_GLOBS = (
    "addons/gut", ".qa-cache/mutation-pool",
    ".qa-cache/gqt-godot-slots", ".qa-cache/gqt-mutation-progress",
    # SEE-1813 D-017：隔离槽/插桩备份同属运行期目录——不进模板快照
    ".qa-cache/gqt-exec-slots", ".qa-cache/gqt-canonical-backups",
)


def _is_runtime_lock(rel: str) -> bool:
    """`.qa-cache` 下运行时伴生的锁文件——按 `.lock` 后缀收口（不逐个
    枚举）：§SPEC-023/024 的 `hang-registry.json.lock` /
    `host-wait-samples.json.lock` 与旧的 `probe-rw.lock` /
    `attribution-map.json.lock` / `gqt-prewarm/prewarm.lock` 同面，
    逐 run 创建、不属于模板语义（§SPEC-031 D-1）。"""
    return rel.startswith(".qa-cache/") and rel.endswith(".lock")
PRUNE_KEEP = ("addons/gut/plugin.cfg", "addons/gut/version.cfg",
              "addons/gut/gut.gd")

_SLOT_RE = re.compile(r"slot-\d+-\d+-[0-9a-f]+")
# 影子根/临时根归一：连同任意前置路径一起吞掉；前缀字符类 = 非引号/
# 方括号/换行（SEE-1705 收口一）。SEE-1813 线性化：原单体正则的可选
# 前缀对不含匹配的长单行是平方级回溯（干跑卡死根因）——匹配语义不变，
# 拆为 tail 锚定匹配 + `_sub_slash_prefix` 线性展开（差分测试见证等价）。
_SHADOW_TAIL_RE = re.compile(
    r"gqt-shadow-[A-Za-z0-9_]+-\d+-[A-Za-z0-9_]+")
_GQT_TAIL_RE = re.compile(r"gqt-(?:incr|shard|user)-[A-Za-z0-9_-]+")
_UUID_RE = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_GUT_TIME_RE = re.compile(r"\bTime\s+[0-9]+\.[0-9]+s")
# 两类宿主脚本按 PID 隔离命名：beacon 宿主（mutation/beacon.py：
# `.gqt_beacon_host_{pid}.gd`）与直驱宿主（mutation/directdrive.py：
# `.gqt_direct_host_{pid}.gd`）——GDScript backtrace 会把各自的 res://
# 路径写进捕获 out；PID 逐 run 不同，不归一即导致同代码连录
# semantic_digest 漂移（§SPEC-004 M3 / D-001 实证根因：case_b/case_d
# 由 beacon 形态触发、case_e 直驱路径另由 direct_host 形态触发）。
_HOST_SCRIPT_RE = re.compile(r"\.gqt_(beacon|direct)_host_[0-9]+\.gd")
# 直驱宿主回报本组实际耗时的 marker（§SPEC-019 K-1）——每次运行都不同，
# 与 GUT 耗时行同类：数值换占位符、标记行保留，否则冷直驱输出文本
# 无法跨 run 比对（c3r6 case_e 的 semantic_digest 漂移根因）。
_GUT_TIMING_MARKER_RE = re.compile(r"(GQT_GUTTIMING gut_ms=)[0-9]+")


def _sub_slash_prefix(text: str, tail: "re.Pattern[str]", repl: str) -> str:
    """`(?:[^"'\\n\\[\\]]*/)?<tail>` 的线性等价 sub：最左起点、贪婪前缀
    回溯至最右「`/` 紧邻 tail 命中」；逐字节等价 re.sub（差分见证）。"""
    out, pos, n = [], 0, len(text)
    while pos < n:
        if text[pos] in "\"'\n[]":
            out.append(text[pos])
            pos += 1
            continue
        end = pos
        while end < n and text[end] not in "\"'\n[]":
            end += 1
        occ = []
        for q in range(pos, end):
            if text[q] == "g" and text.startswith("gqt-", q):
                m = tail.match(text, q)
                if m:
                    occ.append((q, m.end()))
        slash = [len(occ)] * (len(occ) + 1)
        for i in range(len(occ) - 1, -1, -1):
            q = occ[i][0]
            nxt = slash[i + 1]
            slash[i] = nxt if nxt < len(occ) else (
                i if q > pos and text[q - 1] == "/" else nxt)
        cur = pos
        lo = 0
        while True:
            j = slash[lo]
            if j < len(occ) and occ[j][0] > cur:
                out.append(repl)
                cur = occ[j][1]
            elif lo < len(occ):
                out.append(text[cur:occ[lo][0]] + repl)
                cur = occ[lo][1]
            else:
                break
            while lo < len(occ) and occ[lo][0] < cur:
                lo += 1
        out.append(text[cur:end])
        pos = end
    return "".join(out)


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def normalize_text(text: str, root: str, home: str) -> str:
    """路径/时间归一：项目根/HOME 根换占位符；影子槽、影子根、增量/
    分片/user 隔离临时根（连同各自的临时目录前缀）换占位符；uuid4 与
    GUT Run Summary 墙钟行各自换占位符——录制件与语义摘要因此跨机器、
    跨临时目录、跨 HOME 稳定。"""
    text = text.replace(root, "{ROOT}").replace(home, "{HOME}")
    text = _SLOT_RE.sub("{SLOT}", text)
    text = _sub_slash_prefix(text, _SHADOW_TAIL_RE, "{SHADOW}")
    text = _sub_slash_prefix(text, _GQT_TAIL_RE, "{GQT-TMP}")
    text = _UUID_RE.sub("{UUID}", text)
    text = _GUT_TIME_RE.sub("Time {T}s", text)
    text = _HOST_SCRIPT_RE.sub(r".gqt_\1_host_{PID}.gd", text)
    return _GUT_TIMING_MARKER_RE.sub(r"\1{GUT-MS}", text)


def denormalize_text(text: str, root: str, home: str) -> str:
    return text.replace("{ROOT}", root).replace("{HOME}", home)


def _pid_rank_normalize(v):
    """pid 键的 dict（JSON 编码为 __pairs__）→ 按 pid 升序秩重键——引擎
    进程号逐 run 不同，载荷的归属结构按秩对齐后才可跨 run 比对。"""

    def walk(x):
        if isinstance(x, dict):
            if "__pairs__" in x:
                pairs = x["__pairs__"]
                keys = [p[0] for p in pairs]
                order = sorted(range(len(pairs)),
                               key=lambda i: json.dumps(keys[i],
                                                        sort_keys=True))
                return {"__pidmap__": [
                    [f"PID-{rank}", walk(pairs[i][1])]
                    for rank, i in enumerate(order)]}
            return {k: walk(v2) for k, v2 in x.items()}
        if isinstance(x, list):
            return [walk(i) for i in x]
        return x

    return walk(v)


def _digest_normalized_entries(manifest: dict) -> list:
    """语义摘要的 entries 归一面（worker 腿墙钟剔除、attr/registries
    pid 秩归一）——semantic_digest 与重录逐条 diff 共用。"""
    normalized = []
    for e in manifest.get("entries", []):
        if e.get("site") == "worker_leg":
            e = {k: v for k, v in e.items() if k not in ("timings",
                                                         "dir_wait_ms")}
            res = dict(e.get("result") or {})
            res.pop("timings", None)
            res.pop("dir_wait_ms", None)
            e = {**e, "result": res}
        elif e.get("site") in ("attr_merged", "registries"):
            e = {**e, "payload": _pid_rank_normalize(e.get("payload"))}
        normalized.append(e)
    return normalized


def semantic_digest(manifest: dict) -> str:
    """重录比对基准：entries（归一化后）+ 基线判定面 + 模板语义指纹。"""
    payload = json.dumps({
        "entries": _digest_normalized_entries(manifest),
        "base_counts": manifest.get("base_counts"),
        "template_fingerprint": manifest.get("template_fingerprint"),
    }, ensure_ascii=False, sort_keys=True)
    return _sha256_text(payload)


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


_SIG_BY_SITE = {
    "mutation_cold_gut": _sig_mutation_cold_gut,
    "measurement_gut": _sig_measurement_gut,
    "hits_merged": _sig_hits_merged,
    "worker_leg": _sig_worker_leg,
    "probe_hits": _sig_probe_hits,
    "attr_merged": _sig_attr_merged,
    "registries": _sig_registries,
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

    def wrap(self, site: str, real):
        sig_fn = _SIG_BY_SITE[site]

        def wrapper(*args, **kwargs):
            sig = sig_fn(args, kwargs, self.root, self.home)
            result = real(*args, **kwargs)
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
            else:  # hits_merged / probe_hits（命中集 + 探针点火数）
                hits, probes = result
                self.entries.append({
                    "site": site, "sig": sig,
                    "hits": sorted(int(h) for h in hits),
                    "probes_fired": int(probes)})
            return result

        return wrapper


class ReplayMismatch(AssertionError):
    """回放签名/序不匹配——具名失败（非空壳底线）。"""


class _SeamPlayer:
    """replay 模式包装器：按录制序（单一全局游标）消费、逐条验站点与
    签名，零引擎返回。"""

    def __init__(self, manifest: dict, root: str, home: str):
        self.entries = manifest["entries"]
        self.root = root
        self.home = home
        self.cursor = 0

    def wrap(self, site: str, _real):
        sig_fn = _SIG_BY_SITE[site]

        def wrapper(*args, **kwargs):
            idx = self.cursor
            if idx >= len(self.entries):
                raise ReplayMismatch(
                    f"replay entries exhausted at site={site} "
                    f"(recorded {len(self.entries)}); "
                    f"sig={sig_fn(args, kwargs, self.root, self.home)}")
            entry = self.entries[idx]
            if entry["site"] != site:
                raise ReplayMismatch(
                    f"replay site drift at entry {idx}: "
                    f"recorded {entry['site']}, wrapping {site} "
                    f"sig={sig_fn(args, kwargs, self.root, self.home)}")
            expected = sig_fn(args, kwargs, self.root, self.home)
            if entry["sig"] != expected:
                raise ReplayMismatch(
                    f"replay signature mismatch at {site}[{idx}]:\n"
                    f"  recorded: {entry['sig']}\n  replayed: {expected}")
            self.cursor = idx + 1
            if site == "mutation_cold_gut":
                return (entry["rc"],
                        denormalize_text(entry["out"], self.root, self.home))
            if site == "measurement_gut":
                return (SimpleNamespace(
                    returncode=entry["rc"],
                    stdout=denormalize_text(entry["out"],
                                            self.root, self.home),
                    stderr=denormalize_text(entry.get("err", ""),
                                            self.root, self.home)), 0.0)
            if site == "worker_leg":
                return _deserialize_leg(entry["result"])
            if site == "attr_merged":
                return _from_jsonable(entry["payload"])
            if site == "registries":
                return tuple(_from_jsonable(x) for x in entry["payload"])
            return set(entry["hits"]), entry["probes_fired"]

        return wrapper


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
        return self

    def __exit__(self, *exc):
        for owner, attr, real in reversed(self._backup):
            setattr(owner, attr, real)
        # §SPEC-028（M5 hardener）：replay 结束时游标必须恰好走完录制
        # 条目——产品少调一个接缝（漏调/条件分支早退）会让尾部条目不被
        # 消费而断言照常绿（空壳残留通道）；注册表类空签名挡不住换参，
        # 全消费是对齐底线。body 异常时保持原异常优先，不做本检查。
        if exc[0] is None and isinstance(self._impl, _SeamPlayer) \
                and self._impl.cursor < len(self._impl.entries):
            nxt = self._impl.entries[self._impl.cursor].get("site")
            raise ReplayMismatch(
                f"replay entries not fully consumed: "
                f"cursor={self._impl.cursor} "
                f"recorded={len(self._impl.entries)} "
                f"first_unconsumed={nxt} "
                f"— 回放未触达全部接缝条目（漏调或早退）")
        return False


def record_seams(entries: list, root: str, home: str) -> _SeamHarness:
    return _SeamHarness("record", entries, root, home)


def replay_seams(manifest: dict, root: str, home: str) -> _SeamHarness:
    return _SeamHarness("replay", manifest["entries"], root, home)


# ────────────────────────────── 录制件 IO ──────────────────────────────

def capture_provenance(godot_bin: str, gut_src: Path) -> dict:
    """来源三件：Godot 版本、GUT 版本（addon plugin.cfg）、gqt 提交
    （生成时间/命令调用方补）。§SPEC-028（M5 hardener）：GUT 来源缺
    plugin.cfg 或缺 version 时具名拒绝——原「写成 '?'」形态会让缺来源
    的录制件带着残缺 provenance 通过落盘自检。SEE-1705 §SPEC-004⑤：
    拉起经统一层 `engine.run_godot`（G6 门开启时可对账）。"""
    from godot_qa_toolkit.gutexec.engine import run_godot

    r = run_godot([godot_bin, "--version"], timeout=60)
    import subprocess as sp

    plugin_cfg = gut_src / "plugin.cfg"
    if not plugin_cfg.is_file():
        raise RuntimeError(
            f"gut addon provenance unavailable: plugin.cfg not found "
            f"under {gut_src} — 缺来源录制件不得生成")
    m = re.search(r'version\s*=\s*"([^"]+)"',
                  plugin_cfg.read_text(encoding="utf-8", errors="replace"))
    if not m:
        raise RuntimeError(
            f"gut addon provenance unavailable: no version= in "
            f"{plugin_cfg} — 缺来源录制件不得生成")
    gut_ver = m.group(1)
    commit = sp.run(["git", "rev-parse", "--short", "HEAD"],
                    capture_output=True, text=True, timeout=30)
    return {
        "godot_version": (r.stdout or "").strip(),
        "gut_version": gut_ver,
        "gqt_commit": (commit.stdout or "").strip() or "unknown",
    }


def snapshot_template(root: Path, prune: bool = True) -> dict:
    """模板态快照：prune 掉挥发态后的逐文件内容（相对路径 → 文本）。"""
    snap: dict = {}
    for p in sorted(root.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(root).as_posix()
        if prune and (rel not in PRUNE_KEEP
                      and (any(rel.startswith(g) for g in PRUNE_GLOBS)
                           or _is_runtime_lock(rel))):
            continue
        try:
            snap[rel] = p.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            snap[rel] = "___B64___" + __import__("base64").b64encode(
                p.read_bytes()).decode("ascii")
    return snap


def _current_toolchain_report_hash(root: Path) -> "str | None":
    """当前进程工具链身份的 report_recipe_hash（SEE-1726 CI 修复）。

    录制件的 map 嵌有录制时工具链哈希（含**已安装 gqt 包元数据版本**，
    `inject_toolchain`）；pyproject 版本 bump 后安装元数据随之变化，
    存面哈希与运行时计算必然漂移——物化时以当前身份重算对齐（仅替换
    该一字段；不可得时保持存面，不伪造）。真机重录比对（real-godot）
    不要求两侧该字段同值：跨 run 差异由模板指纹挥发键剔除
    （SEE-1751），不进指纹。"""
    try:
        from godot_qa_toolkit.attrmap.map_source import _current_report_recipe_hash_cached

        _current_report_recipe_hash_cached.cache_clear()
        return _current_report_recipe_hash_cached(str(root), "")
    except Exception:  # noqa: BLE001 — 不可得保持存面（不伪造身份）
        return None


def materialize_template(root: Path, snapshot: dict) -> None:
    """快照物化（真拷贝，无硬链接；二进制按 b64 前缀还原）。
    §SPEC-028（M5 hardener）：快照键必须是项目内相对路径——绝对路径或
    带 `..` 的键会写出目标目录之外，具名拒绝。"""
    import base64

    root.mkdir(parents=True, exist_ok=True)
    for rel, content in snapshot.items():
        rel_path = Path(rel)
        if (not rel_path.parts) or rel_path.is_absolute() \
                or ".." in rel_path.parts:
            raise RuntimeError(
                f"template snapshot key escapes project root: {rel!r} "
                f"— 拒绝物化（绝对路径、空键或路径穿越）")
        dest = root / rel_path
        dest.parent.mkdir(parents=True, exist_ok=True)
        if content.startswith("___B64___"):
            dest.write_bytes(base64.b64decode(content[len("___B64___"):]))
        else:
            dest.write_text(content, encoding="utf-8")


def realign_template_map_toolchain(root: Path) -> None:
    """SEE-1726 CI 修复：物化后的嵌入 map ``report_recipe_hash`` 重算为
    **当前进程工具链身份**（仅替换该一字段；不可得时保持存面）。

    与 `_version_stub` 同一适配哲学：录制件回放的环境身份保真由
    test-support 承担——stub 保 godot --version 身份（录制值），本函数
    保 gqt 安装元数据身份（运行值）。必须在回放环境（CaseEnv，版本
    stub 已生效）**之内**调用：godot/gut 面取录制值、gqt 包面取运行值，
    与回放体内产品自算哈希同源；否则物化期与体内两算不一致，回放
    开局即 stale → 走录制未覆盖的全量重建腿（PR #124 CI 三红根因）。
    产品新鲜判定语义零改动；真机重录比对的可比性来自模板指纹
    挥发键剔除该字段（SEE-1751），不要求两侧同函数对齐。"""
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


# 模板语义指纹的挥发键（逐 run 墙钟/计时字段）——进快照但不进指纹。
# SEE-1751：report_recipe_hash 同属运行机身份面——含已安装 gqt 包版本
# （版本 bump 即漂移；真机重录探针实测三例唯一语义漂移即此字段），进
# 快照但不进指纹；其产品新鲜判定仍由回放体内现算对账，不由指纹把守。
_FINGERPRINT_VOLATILE_KEYS = {
    "wall_s", "arm_exec_s", "gherkin_leg_exec_s", "import_wall_s",
    "probe_s", "timings", "dir_wait_ms", "leg_exec_s", "probe_wall_s",
    "report_recipe_hash",
}
# 指纹跳过的文件：引擎二进制缓存（.godot，prewarm 证明以自身 digest
# 钉它）、prewarm 证明（含逐 run digest）与 mutation resume-v2 台账
# （文件名嵌项目路径、内容含逐 run 计时）——语义面之外。
_FINGERPRINT_SKIP_PREFIXES = (".godot/",
                              ".qa-cache/gqt-mutation-resume-v2/",
                              ".qa-cache/ledger-v1/",
                              # SEE-1754 §SPEC-022：在线动态 ETA 随进度分片
                              # 落盘（逐 run/逐位点更新）——进度面整体不进
                              # 语义指纹（PRUNE_GLOBS 之外的双保险；SEE-1813 D-017 账本同面）。
                              ".qa-cache/gqt-mutation-progress/")
_FINGERPRINT_SKIP_FILES = (".qa-cache/gqt-prewarm/proof.json",
                           # §SPEC-023(c)/§SPEC-024：卡住登记表与等待上限
                           # 样本表含逐 run 的时间与运行号（挥发面）——
                           # 不进语义指纹，否则回放快照逐 run 抖动。
                           ".qa-cache/hang-registry.json",
                           ".qa-cache/host-wait-samples.json",
                           # SEE-1754 §SPEC-019②：正式 run 回填的逐文件
                           # ETA 腿样本（挥发计时缓存，逐 run 增长）——
                           # 与上同面，不进语义指纹；SEE-1813 D-017：耗时缓存同面。
                           ".qa-cache/gqt-mutation-file-timing.json", ".qa-cache/attr-durations-latest.json")


def _normalize_map_json(text: str, root: str, home: str) -> str:
    """map JSON 指纹归一：递归剔除挥发键 + 字符串路径归一。"""

    def walk(v):
        if isinstance(v, dict):
            return {k: walk(x) for k, x in v.items()
                    if k not in _FINGERPRINT_VOLATILE_KEYS}
        if isinstance(v, list):
            return [walk(x) for x in v]
        if isinstance(v, str):
            return normalize_text(v, root, home)
        return v

    try:
        doc = json.loads(text)
    except json.JSONDecodeError:
        return normalize_text(text, root, home)
    return json.dumps(walk(doc), ensure_ascii=False, sort_keys=True)


def template_fingerprint(snapshot: dict, root: str, home: str) -> dict:
    """语义指纹：逐文件归一化 sha256（挥发态已剪除；.godot 与 prewarm
    证明不进指纹，map 走 JSON 挥发键剔除）。"""
    out = {}
    for rel, text in sorted(snapshot.items()):
        if rel.startswith(_FINGERPRINT_SKIP_PREFIXES) \
                or rel in _FINGERPRINT_SKIP_FILES \
                or _is_runtime_lock(rel):
            continue
        if rel.endswith("attribution-map.json"):
            out[rel] = _sha256_text(_normalize_map_json(text, root, home))
        else:
            out[rel] = _sha256_text(normalize_text(text, root, home))
    return out


def load_recording(case_dir: Path) -> dict:
    return json.loads((case_dir / "manifest.json").read_text(
        encoding="utf-8"))


def snapshot_content_digest(snapshot: dict) -> str:
    """快照全文内容摘要（R3）：逐 (相对路径, 内容) 对的 sha256——快照里
    任一文件任何字节被改都会具名暴露，与语义指纹（跨 run 可比面）互补。"""
    payload = json.dumps(sorted(snapshot.items()), ensure_ascii=False,
                         sort_keys=True)
    return _sha256_text(payload)


def verify_template_state(template: dict, name: str) -> None:
    """模板态自检（R3，§SPEC-008）：从 template_snapshot 重算全文内容
    摘要与语义指纹，两者都必须与声明一致——只改指纹或只改快照任一文件
    都具名拒绝。"""
    if template.get("schema") != REPLAY_SCHEMA:
        raise RuntimeError(
            f"replay template {name}: schema {template.get('schema')!r}"
            f" != {REPLAY_SCHEMA!r}")
    snapshot = template.get("template_snapshot") or {}
    content = snapshot_content_digest(snapshot)
    if content != template.get("snapshot_content_sha256"):
        raise RuntimeError(
            f"replay template {name}: snapshot_content_sha256 mismatch "
            f"(declared={template.get('snapshot_content_sha256')!r} "
            f"recomputed={content!r}) — 模板快照被篡改")
    roots = template.get("normalize_roots") or {}
    fingerprint = template_fingerprint(snapshot, roots.get("root", ""),
                                       roots.get("home", ""))
    if fingerprint != template.get("template_fingerprint"):
        diff = [r for r in sorted(set(fingerprint) | set(
                    template.get("template_fingerprint") or {}))
                if fingerprint.get(r) != (template.get(
                    "template_fingerprint") or {}).get(r)]
        raise RuntimeError(
            f"replay template {name}: template_fingerprint mismatch "
            f"(recomputed vs declared differ at: {diff[:8]}) — 模板快照"
            f"与语义指纹不一致（篡改或指纹过期）")


def verify_manifest(manifest: dict, name: str) -> None:
    """用例件防篡改自检（§SPEC-008）：schema 与语义摘要逐项核对——内容
    被改而摘要未同步（篡改）或跨 schema 携带即具名拒绝。"""
    if manifest.get("schema") != REPLAY_SCHEMA:
        raise RuntimeError(
            f"replay recording {name}: schema {manifest.get('schema')!r}"
            f" != {REPLAY_SCHEMA!r}")
    digest = semantic_digest(manifest)
    if digest != manifest.get("semantic_digest"):
        raise RuntimeError(
            f"replay recording {name}: semantic_digest mismatch "
            f"(manifest={manifest.get('semantic_digest')!r} "
            f"recomputed={digest!r}) — 录制件被篡改或跨 schema 携带")
