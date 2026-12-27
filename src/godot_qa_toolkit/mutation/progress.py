"""SEE-1525 mutation 运行进度面（方案 A stderr 进度行 + 方案 B 机器可读进度）。

两条输出面共用**同一计数点**（每个变异体判定完成的瞬间，见
runner._run_mutant_loop），串行与并行路径都经过它；两者都只写 stderr /
`.qa-cache`，**绝不触碰 stdout**（contract §3：stdout 恰好一个 JSON）。

方案 B 的竞态规避（per-worker 分片 + 读取端聚合）：

- 每个执行进程只写**自己那个分片文件**——文件名含 file-key、worker 槽位与
  pid，任意两个写者永远不打开同一路径（同分片只有一个线程写，变异体循环
  本身串行），因此不存在「读-改-写」窗口，也没有跨进程共享写者。
- 分片落盘 = 同目录 tmp 文件 + `os.replace`（同卷 rename 原子语义）：读者
  要么看到旧的完整 JSON、要么看到新的完整 JSON，永不见半截文件。
- 聚合只发生在读侧（`read_progress`）：按 file 分组合计 done 与 verdict
  计数、取 `max(total)`（total 是整 run 的分母，各分片同值）、`max(elapsed)`、
  `max(updated_at)`。

结论：无共享写者、无文件锁、无读-改-写，故无并行写竞争；写失败（只读盘 /
`.qa-cache` 被占 / Windows 上读者持有目标文件）一次告警后放弃进度面，
绝不影响判定主流程。
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import shutil
import sys
import time
from pathlib import Path

from godot_qa_toolkit.mutation.eta_online import fold_run_eta

PROGRESS_DIRNAME = "gqt-mutation-progress"
SCHEMA = "see1525-progress/1"

# 旧 run 目录保留窗口（进度面是易失观测面，无跨 run 语义）。
_RETENTION_S = 24 * 3600

# verdict → 分片字段名（进度面字段集：done/total/killed/survived/timeout/
# run_errors/suspect/invalid_mutants + elapsed_s/updated_at）。
# SEE-1756 A5：退役的超时钉死档不再有进度面字段——卡住计数唯一活在卡住
# 登记表。
_VERDICT_FIELD = {
    "killed": "killed",
    "survived": "survived",
    "timeout": "timeout",
    "run_error": "run_errors",
    "suspect": "suspect",
    "invalid_mutant": "invalid_mutants",
}
_COUNT_KEYS = tuple(_VERDICT_FIELD.values())

# 每进程每项目根只清理一次过期 run 目录。
_pruned_roots: set[str] = set()


_run_seq_ms = -1
_run_seq = 0


def new_run_id() -> str:
    """可排序的 run 标识（毫秒时间戳 + pid + 进程内序号）。

    SEE-1769 ①h：此前「毫秒时间戳 + pid」在同进程两次调用落在同一毫秒时
    碰撞（QA 快车道实测 run 目录串台）——加固定宽度进程内序号：同步同
    毫秒递增、毫秒变化归零；时钟单调时进程内唯一，按名排序 = 创建时序，
    跨进程由 pid 区分。时钟回拨到本进程用过的毫秒时序号归零、id 可能与
    既有 run 复用（生产触发条件基本不存在；读端按 updated_at_ts 取最新，
    不受复用影响）。
    """
    global _run_seq_ms, _run_seq
    ms = int(time.time() * 1000)
    if ms == _run_seq_ms:
        _run_seq += 1
    else:
        _run_seq_ms = ms
        _run_seq = 0
    return f"{ms:013d}-{os.getpid()}-{_run_seq:06d}"


def progress_root(project_root: str) -> Path:
    """``<project>/.qa-cache/gqt-mutation-progress/``（自含 .gitignore）。"""
    return (Path(str(Path(project_root).resolve())) / ".qa-cache"
            / PROGRESS_DIRNAME)


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _file_slug(rel: str) -> str:
    return hashlib.sha1(rel.encode("utf-8")).hexdigest()[:12]


def _ensure_root(project_root: str) -> Path:
    """建根目录 + 自含 ignore（尽力而为，失败由调用方降级）。"""
    root = progress_root(project_root)
    root.mkdir(parents=True, exist_ok=True)
    gitignore = root / ".gitignore"
    if not gitignore.exists():
        # 与 resume v2 / timing store 同款：缓存目录对目标项目 git 不可见。
        gitignore.write_text("*\n", encoding="utf-8")
    return root


def _prune_once(project_root: str) -> None:
    """清理过期 run 目录（每进程每 root 一次；失败即放弃，绝不影响主流程）。"""
    if project_root in _pruned_roots:
        return
    _pruned_roots.add(project_root)
    cutoff = time.time() - _RETENTION_S
    try:
        for entry in progress_root(project_root).iterdir():
            if not entry.is_dir():
                continue
            try:
                if entry.stat().st_mtime < cutoff:
                    shutil.rmtree(entry, ignore_errors=True)
            except OSError:
                continue
    except OSError:
        return


class ProgressReporter:
    """单进程内单文件（或单分片）的进度写者。

    total 为**整 run 的分母**（并行分片由父层注入全局执行面；串行为本 worker
    自己的执行面）。worker 标识恒在的路径：并行分片 `worker=wN`、基线降级
    的串行分片 `worker=serial`；`--jobs 1` / 单点寻址的自建 reporter 不带。
    """

    def __init__(self, project_root: str, file_path: str,
                 total: int | None = None, run_id: str | None = None,
                 worker: str | None = None, resolved_before: int = 0,
                 eta_ctx: "dict | None" = None):

        from godot_qa_toolkit.timing import project_relative

        self.project_root = str(Path(project_root).resolve())
        self.rel = project_relative(self.project_root, file_path)
        self.run_id = run_id or new_run_id()
        self.worker = worker
        self.pid = os.getpid()
        self.total = int(total) if total is not None else 0
        # 已判定但从未进 GUT 的位点（静态 invalid 预检剔除）：分母含它们，
        # done 也从它们起算，每个 worker 才不会永远停在 [n-1/n]。同步记入
        # invalid_mutants 计数，保证恒等式 done == 各 verdict 计数之和。
        self.done = int(resolved_before)
        self.counts = {key: 0 for key in _COUNT_KEYS}
        # SEE-1754 §SPEC-020：在线动态 ETA——每完成一个有效位点 O(1) 更新，
        # 快照进分片 payload；eta_ctx = 父层注入的运行级事实（channel/jobs/
        # prior）。建不起来（缺 channel 等）→ None，进度面照常。
        self._eta = None
        if eta_ctx:
            try:
                from godot_qa_toolkit.mutation.eta_online import OnlineEta
                self._eta = OnlineEta(
                    total=eta_ctx.get("total") or self.total,
                    jobs=eta_ctx.get("jobs") or 1,
                    channel=str(eta_ctx.get("channel") or "unknown"),
                    prior_total_estimate_s=eta_ctx.get("prior_total_estimate_s"),
                    started_monotonic=(eta_ctx.get("started_monotonic")
                                       or eta_ctx.get(
                                           "command_started_monotonic")),
                    tail_s=eta_ctx.get("tail_s"),
                    tail_lo=eta_ctx.get("tail_lo"),
                    tail_hi=eta_ctx.get("tail_hi"),
                    tail_source=eta_ctx.get("tail_source"))
            except (TypeError, ValueError):
                self._eta = None
        self.counts["invalid_mutants"] = int(resolved_before)
        self.started_at = _now_iso()
        self.t0 = time.monotonic()
        self._shard = self._shard_path()
        self._warned = False
        _prune_once(self.project_root)
        # 建 run 即落一条零进展分片：轮询方立刻看到「新 run 已开始」，
        # 不会把上一 run 的终点数字误当本轮进度。
        self._write()

    # -- 写侧 ------------------------------------------------------------

    def record(self, mutant, verdict: dict, elapsed_s: float) -> None:
        """一个变异体判定完成：先出人眼进度行，再原子更新本进程分片。"""
        label = str(verdict.get("verdict") or "unknown")
        self.done += 1
        field = _VERDICT_FIELD.get(label)
        if field is not None:
            self.counts[field] += 1
        self._emit_line(mutant, label, elapsed_s)
        self._write()

    def _eta_note(self) -> str:
        """§SPEC-022：人读 ETA 合并进当次进度行（不另刷行）；1 秒内多个
        完成各自携带当时最新聚合值。"""
        if self._eta is None:
            return ""
        snap = self._eta.snapshot()
        if snap["status"] != "estimated" or snap["total_estimate_s"] is None:
            return ""
        lo, hi = snap["range_s"] or (None, None)
        return f" eta=~{snap['total_estimate_s']:.0f}s [{lo:.0f}~{hi:.0f}]"

    def _emit_line(self, mutant, label: str, elapsed_s: float) -> None:
        line = (f"[{self.done}/{max(self.total, self.done)}] {label} "
                f"L{getattr(mutant, 'line', 0)} "
                f"{getattr(mutant, 'stable_id', '?')} {elapsed_s:.1f}s")
        if self.worker:
            line += f" worker={self.worker}"
        if self._eta is not None:
            self._eta.record()
            line += self._eta_note()
        print(line, file=sys.stderr, flush=True)

    def _shard_path(self) -> Path:
        name = f"{_file_slug(self.rel)}.{self.worker or 'main'}.{self.pid}.json"
        return progress_root(self.project_root) / self.run_id / name

    def payload(self) -> dict:
        payload = {
            "schema": SCHEMA,
            "run_id": self.run_id,
            "file": self.rel,
            "worker": self.worker,
            "pid": self.pid,
            "total": self.total,
            "done": self.done,
            **self.counts,
            "elapsed_s": round(time.monotonic() - self.t0, 3),
            "started_at": self.started_at,
            "updated_at": _now_iso(),
            "updated_at_ts": time.time(),
        }
        # §SPEC-020：机器可读在线 ETA 随分片落盘（每完成位点即更新）。
        if self._eta is not None:
            payload["eta"] = self._eta.snapshot()
        return payload

    def eta_disclosure(self) -> "dict | None":
        """§SPEC-020/021：收尾判据快照——checkpoints（n12/p50/p75）+ 终态
        快照 + 逐完成点历史（§SPEC-023：run 级首跨 checkpoint 由父层从
        各分片历史重建），随 eta_actual 出报告；无跟踪器 → None。"""
        if self._eta is None:
            return None
        history = []
        for entry in self._eta.history():
            entry = dict(entry)
            entry["worker"] = self.worker
            history.append(entry)
        return {"checkpoints": self._eta.checkpoints(),
                "final": self._eta.snapshot(),
                "worker": self.worker,
                "history": history}

    def _write(self) -> None:
        """tmp + os.replace 原子替换本进程分片（非共享路径，无写竞争）。"""
        path = self._shard
        tmp = path.with_name(f"{path.name}.tmp{self.pid}")
        try:
            _ensure_root(self.project_root)
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps(self.payload(), ensure_ascii=False,
                                      indent=2), encoding="utf-8")
            os.replace(tmp, path)
        except OSError as e:
            # 清理本身也可能抛（Windows 上杀软/索引器持有刚建的 tmp 文件：
            # PermissionError 是 OSError 子类，missing_ok 只兜 FileNotFound）——
            # 进度面绝不允许把异常带回变异体循环（那会让整 run 无 JSON 崩掉）。
            with contextlib.suppress(OSError):
                tmp.unlink(missing_ok=True)
            if not self._warned:
                self._warned = True
                print(f"mutation progress: shard write failed for {path}: "
                      f"{e} — continuing without machine-readable progress",
                      file=sys.stderr)


def make_reporter(project_root: str, file_path: str, progress: dict | None,
                  fallback_total: int | None = None,
                  invalid_count: int = 0, jobs: "int | None" = None,
                  started_monotonic: "float | None" = None,
                  prior_total_estimate_s: "float | None" = None,
                  ) -> ProgressReporter:
    """按父层注入的 progress 上下文建 reporter（缺省自建 run_id/串行槽位）。

    invalid_count：本 worker 静态 invalid 预检剔除的位点数。父层注入全局
    分母（progress["total"] 在场，含这些位点）时 done 从它们起算，逐 worker
    才不会永远差一截；串行路径的分母自身已扣掉 invalid，故不计。
    SEE-1754 §SPEC-020：jobs/started_monotonic/prior 驱动在线动态 ETA
    （tracker 建在 ProgressReporter 内；channel 由 worker 标签推导）。

    建 reporter 失败（只读盘 / `.qa-cache` 被文件占位）→ None：进度是观测
    增强面，绝不能因其建不起来而中断判定主流程。
    """
    ctx = progress or {}
    worker_total = ctx.get("total")
    worker_label = ctx.get("worker")
    channel = "serial" if not worker_label or worker_label in ("main",
                                                               "serial") \
        else "parallel"
    tail = None
    if channel == "parallel":
        # 尾段数值与来源由父层经分片 ctx 下发（修正页 B，读侧/写侧都不
        # 再各自读史）；父层未下发时（旧编排 / 独立 reporter）就地读
        # 校准史，缺史 → 版本化缺省先验。
        if ctx.get("tail_s") is not None:
            tail = (float(ctx["tail_s"]),
                    float(ctx.get("tail_lo") if ctx.get("tail_lo")
                          is not None else float(ctx["tail_s"]) - 0.25),
                    float(ctx.get("tail_hi") if ctx.get("tail_hi")
                          is not None else float(ctx["tail_s"]) + 0.25),
                    str(ctx.get("tail_source") or "parent_ctx"))
        else:
            from godot_qa_toolkit.mutation.eta import tail_prior
            _res = "res://" + str(Path(project_root).resolve().joinpath(
                str(file_path)).relative_to(Path(project_root).resolve()))
            tail = tail_prior(project_root, _res, channel)
    # §SPEC-032 M1：分片在线 ETA 分母扣除 invalid 预检位点（已完成判定、
    # 不再产生完成事件）——否则 remaining 留幻影尾巴。
    _eta_base_total = (ctx.get("slice_total")
                       if ctx.get("slice_total") is not None
                       else (worker_total if worker_total is not None
                             else fallback_total))
    eta_ctx = {
        "channel": channel,
        "jobs": int(ctx.get("jobs") or jobs or 1),
        "prior_total_estimate_s": prior_total_estimate_s,
        # run 级单调起点（父层注入）优先——worker 分片的 elapsed 与整 run
        # 墙钟同基（§SPEC-024 消除 prepare 偏移）。
        "started_monotonic": (ctx.get("command_started_monotonic")
                              # §SPEC-029：动态 ETA 基点提前到命令入口
                              # （含 CLI 相位），与初始估算统一参照；
                              # 旧编排仅下发 run 起点时退回原值。
                              or ctx.get("run_started_monotonic")
                              or started_monotonic),
        "tail_s": tail[0] if tail else None,
        "tail_lo": tail[1] if tail else None,
        "tail_hi": tail[2] if tail else None,
        "tail_source": tail[3] if tail else None,
        # 分片在线 ETA 的分母 = 本分片位面（slice_total 在场时）——run 级
        # 视图由读侧聚合（Σcompleted/Σremaining，SEE-1525 同口径）。
        # §SPEC-032 M1：扣除 invalid 预检位点（已完成判定、不再产生完成
        # 事件）——否则 remaining 留幻影尾巴。
        "total": max(_eta_base_total - int(invalid_count or 0), 0),
    }
    try:
        return ProgressReporter(
            project_root, file_path,
            total=worker_total if worker_total is not None else fallback_total,
            run_id=ctx.get("run_id"), worker=worker_label,
            resolved_before=invalid_count if worker_total is not None else 0,
            eta_ctx=eta_ctx)
    except OSError as e:
        print(f"mutation progress: disabled for {file_path}: {e} — continuing",
              file=sys.stderr)
        return None


# -- 读侧：任意会话轮询入口 ------------------------------------------------


def _load_shard(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None  # 半截/损坏/被删 = 无该分片（聚合按在场分片算）
    return data if isinstance(data, dict) else None


def _newest_run(root: Path) -> tuple[str | None, list[dict]]:
    """取 updated_at 最新的 run 目录（并发多 run 时只报最近活动的那个）。"""
    try:
        entries = list(root.iterdir())
    except OSError:
        return None, []
    best: tuple[float, str, list[dict]] | None = None
    for entry in entries:
        if not entry.is_dir():
            continue
        shards = [s for s in (_load_shard(p) for p in entry.glob("*.json")) if s]
        if not shards:
            continue
        ts = max(float(s.get("updated_at_ts") or 0.0) for s in shards)
        if best is None or ts > best[0]:
            best = (ts, entry.name, shards)
    if best is None:
        return None, []
    return best[1], best[2]


def _empty_bucket(rel: str) -> dict:
    return {"file": rel, "total": 0, "done": 0,
            **{key: 0 for key in _COUNT_KEYS},
            "elapsed_s": 0.0, "started_at": None, "updated_at": None,
            "workers": []}


def _fold_shard(bucket: dict, shard: dict) -> None:
    """单分片并入 file 桶：done/计数求和，total/elapsed 取 max，时间取极值。"""
    bucket["total"] = max(bucket["total"], int(shard.get("total") or 0))
    bucket["done"] += int(shard.get("done") or 0)
    for key in _COUNT_KEYS:
        bucket[key] += int(shard.get(key) or 0)
    bucket["elapsed_s"] = max(bucket["elapsed_s"],
                              float(shard.get("elapsed_s") or 0.0))
    bucket["started_at"] = _extreme(bucket["started_at"],
                                    shard.get("started_at"), min)
    bucket["updated_at"] = _extreme(bucket["updated_at"],
                                    shard.get("updated_at"), max)
    bucket["workers"].append({
        "worker": shard.get("worker"), "pid": shard.get("pid"),
        "total": int(shard.get("total") or 0),
        "done": int(shard.get("done") or 0),
        "elapsed_s": float(shard.get("elapsed_s") or 0.0),
    })


def _extreme(current, candidate, pick):
    if candidate is None:
        return current
    return candidate if current is None else pick(current, candidate)


def _group_by_file(shards: list[dict]) -> dict[str, dict]:
    buckets: dict[str, dict] = {}
    for shard in shards:
        rel = str(shard.get("file") or "")
        _fold_shard(buckets.setdefault(rel, _empty_bucket(rel)), shard)
    return buckets


def _flatten(run_id: str, buckets: dict[str, dict]) -> dict:
    """file 桶 → 单 run 汇总（顶层字段是全 run 合计，files 保留每文件视图）。"""
    out = {"run_id": run_id, "total": 0, "done": 0,
           **{key: 0 for key in _COUNT_KEYS}, "elapsed_s": 0.0,
           "started_at": None, "updated_at": None,
           "files": buckets, "workers": []}
    for bucket in buckets.values():
        out["total"] += bucket["total"]
        out["done"] += bucket["done"]
        for key in _COUNT_KEYS:
            out[key] += bucket[key]
        out["elapsed_s"] = max(out["elapsed_s"], bucket["elapsed_s"])
        out["started_at"] = _extreme(out["started_at"], bucket["started_at"],
                                     min)
        out["updated_at"] = _extreme(out["updated_at"], bucket["updated_at"],
                                     max)
        out["workers"].extend(bucket["workers"])
    return out


def read_progress(project_root: str, file_path: str | None = None) -> dict | None:
    """聚合最新 run 的进度；无进度面（未跑过 / 写失败）返回 None。

    file_path 指定时只返回该文件（项目内相对路径）的桶，否则返回全 run
    合计（`files` 键保留每文件明细）。纯读、无副作用，可在任意会话轮询。
    """
    run_id, shards = _newest_run(progress_root(project_root))
    if run_id is None:
        return None
    buckets = _group_by_file(shards)
    # SEE-1754 §SPEC-026：run 级在线 ETA 读侧折叠 F——只用分片既有键
    # （eta 对象 + 分片文档的 updated_at_ts/worker；O(J)，每读 1 次），
    # channel=parallel 分片参与、main 分片不参与。
    eta_fold = fold_run_eta(
        [dict(sh["eta"], updated_at_ts=sh.get("updated_at_ts"),
              worker=sh.get("worker"))
         for sh in shards
         if isinstance(sh.get("eta"), dict)
         and str(sh.get("worker") or "").startswith(("w", "line:", "fn:",
                                                     "caliper"))],
        now_ts=time.time())
    if file_path is None:
        out = _flatten(run_id, buckets)
        if eta_fold is not None:
            out["eta"] = eta_fold
        return out
    from godot_qa_toolkit.timing import project_relative

    rel = project_relative(str(Path(project_root).resolve()), str(file_path))
    bucket = buckets.get(rel)
    if bucket is None:
        return None
    out = {"run_id": run_id, **bucket}
    if eta_fold is not None:
        out["eta"] = eta_fold
    return out
