"""§SPEC-019（工作项 K-1）：直驱宿主等待上限按选面推导。

- timing history：按选面键记录「正常跑完」的 GUT 耗时（毫秒，与宿主等待
  同一计时器、不含引擎启动）；进程内单源，不进 resume key。
- 推导：样本 ≥ 5 时 上限 = min(120s, max(30s, 4 × P90))；样本不足、毒
  run、拿不到样本一律沿用缺省 120 秒（没有证据不比现在更激进）。
- 优先级：显式参数 > 环境变量 > 推导 > 缺省（KOL 校准 §SPEC-019(d)，
  SEE-1733 ①g：vendor 面 16 脚本完整腿 10 样本，gut_ms P50=4705/P90=5205/
  最大 5380 → 4×P90≈20.8s 落在下限 30s；早停腿 2 样本 2259/2444ms——
  校准结论见 runbook）。
"""

from __future__ import annotations

import json
import math
import os
import sys
import uuid
from collections import deque
from pathlib import Path

# 缺省等待（毫秒）——单源在 host_gd（gutexec 叶包不 import mutation，无环）。
from godot_qa_toolkit.gutexec.host_gd import DEFAULT_HOST_WAIT_MS

MIN_WAIT_MS = 30000
MAX_WAIT_MS = 120000
COEFFICIENT = 4
MIN_SAMPLES = 5
WINDOW = 8

# §SPEC-024：样本跨进程保存——落盘在项目 `.qa-cache` 下、按选面键区分，
# 跨进程与跨次运行共享；文件缺失或损坏按空表处理（回落 120 秒）。
_SAMPLES_NAME = "host-wait-samples.json"
_STORE_ROOT: "Path | None" = None
_PERSIST_WARNED = False
_HISTORY: "dict[str, deque]" = {}
_LAST_RESOLUTION: "dict | None" = None


def configure(project_root: "str | Path | None") -> None:
    """绑定样本存储根并从磁盘装载（两个入口在建 run 时调用，装载即共享）。

    传 None = 仅解除绑定、不动进程内窗口（分片/测试的兜底形态）。"""
    global _STORE_ROOT
    if project_root is None:
        _STORE_ROOT = None
        return
    _STORE_ROOT = Path(project_root).resolve()
    _HISTORY.clear()
    for key, vals in (_load_disk() or {}).items():
        if not isinstance(vals, list):
            continue
        dq = _HISTORY.setdefault(str(key), deque(maxlen=WINDOW))
        for v in vals[-WINDOW:]:
            if isinstance(v, int) and v > 0:
                dq.append(v)


def _samples_path() -> "Path | None":
    if _STORE_ROOT is None:
        return None
    return _STORE_ROOT / ".qa-cache" / _SAMPLES_NAME


def _load_disk() -> dict:
    path = _samples_path()
    if path is None:
        return {}
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}  # 缺失 → 空表（回落 120 秒）
    except OSError:
        return {}  # 读不到 → 空表（读失败不猜）
    except ValueError:
        return {}  # 损坏 → 空表（回落 120 秒，不崩、不猜）
    return doc if isinstance(doc, dict) else {}


def _read_doc_for_append() -> "dict | None":
    """写前的整表读：None = 表不可用（读失败/损坏）——此时**不得覆写**
    整表（R2-返修 H：读失败不是缺失，覆写会把别的选面的样本抹掉）。"""
    path = _samples_path()
    if path is None:
        return None
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        return None
    return doc if isinstance(doc, dict) else None


def _persist_sample(key: str, elapsed_ms: int) -> None:
    """锁内追加一条样本（跨进程同一张表）——**追加**而不是整键覆盖：
    多个进程写同一选面时先写的不会被冲掉（R2-返修 B）。

    写失败（只读项目根 / 磁盘不可写）→ 样本只留在进程内窗口（本轮推导
    照常，跨进程共享失效）——具名披露一次，不静默、不打断运行。"""
    path = _samples_path()
    if path is None:
        return
    tmp = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        lock = path.parent / (_SAMPLES_NAME + ".lock")
        fh = open(lock, "a+")
    except OSError as e:
        _disclose_persist_failure(e)
        return
    try:
        try:
            import fcntl
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        except (ImportError, OSError):
            pass
        doc = _read_doc_for_append()
        if doc is None:
            return  # 读失败 → 不覆写整表
        doc[key] = (list(doc.get(key) or []) + [int(elapsed_ms)])[-WINDOW:]
        tmp = path.with_suffix(f".tmp-{os.getpid()}-{uuid.uuid4().hex[:8]}")
        tmp.write_text(json.dumps(doc, ensure_ascii=False),
                       encoding="utf-8")
        os.replace(tmp, path)
        tmp = None
    except OSError as e:
        _disclose_persist_failure(e)
    finally:
        try:
            import fcntl
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        except (ImportError, OSError):
            pass
        fh.close()
        if tmp is not None:
            try:
                tmp.unlink()
            except OSError:
                pass


def _disclose_persist_failure(err) -> None:
    """落盘失败具名披露一次（不静默）。"""
    global _PERSIST_WARNED
    if _PERSIST_WARNED:
        return
    _PERSIST_WARNED = True
    print(f"mutation: host wait samples persist failed ({err}) — "
          "samples stay in-process (cross-process sharing off)",
          file=sys.stderr)


def face_key(tests_glob: "str | None", scripts: "list[str] | None" = None
             ) -> str:
    """选面键：显式脚本集优先（排序后拼接），否则目录 glob。"""
    if scripts:
        return "scripts:" + "|".join(sorted(scripts))
    return "glob:" + (tests_glob or "res://tests/")


def record_normal_run(key: str, elapsed_ms: int) -> None:
    """正常跑完的耗时入窗（毒 run 由调用方守卫不落库）；§SPEC-024：入窗
    即落盘，跨进程与跨次运行共享。"""
    if elapsed_ms is None or elapsed_ms <= 0:
        return
    dq = _HISTORY.setdefault(key, deque(maxlen=WINDOW))
    dq.append(int(elapsed_ms))
    _persist_sample(key, int(elapsed_ms))


def derive_wait_ms(key: str) -> "tuple[int, int] | None":
    """(推导上限, 样本数)；样本不足 → None（调用方沿用缺省）。"""
    dq = _HISTORY.get(key)
    if not dq or len(dq) < MIN_SAMPLES:
        return None
    sample = sorted(dq)
    p90 = sample[min(len(sample) - 1,
                     math.ceil(0.9 * len(sample)) - 1)]
    wait = min(MAX_WAIT_MS, max(MIN_WAIT_MS, COEFFICIENT * p90))
    return wait, len(sample)


def resolve_for_face(key: str, explicit_ms: "int | None" = None,
                     env_ms: "int | None" = None) -> "tuple[int, str, int]":
    """优先级：显式 > 环境变量 > 推导 > 缺省。返回 (ms, 来源, 样本数)。"""
    global _LAST_RESOLUTION
    if explicit_ms is not None and int(explicit_ms) > 0:
        _LAST_RESOLUTION = {"ms": int(explicit_ms), "source": "explicit",
                            "samples": 0}
        return int(explicit_ms), "explicit", 0
    if env_ms is not None and int(env_ms) > 0:
        _LAST_RESOLUTION = {"ms": int(env_ms), "source": "env",
                            "samples": 0}
        return int(env_ms), "env", 0
    derived = derive_wait_ms(key)
    if derived is not None:
        ms, samples = derived
        _LAST_RESOLUTION = {"ms": ms, "source": "derived",
                            "samples": samples}
        return ms, "derived", samples
    _LAST_RESOLUTION = {"ms": DEFAULT_HOST_WAIT_MS, "source": "default",
                        "samples": 0}
    return DEFAULT_HOST_WAIT_MS, "default", 0


def adopt_resolution(res: "dict | None") -> None:
    """§SPEC-019（K-R4）：父进程采纳并行分片回传的解析结果（summary 面）。"""
    global _LAST_RESOLUTION
    if res:
        _LAST_RESOLUTION = dict(res)


def last_resolution() -> "dict | None":
    """最近一次解析结果（summary 披露面：来源与样本数）。"""
    return _LAST_RESOLUTION


def transfer_resolution() -> "dict | None":
    """§SPEC-019（K-R4）：并行分片的解析结果随结果回传父进程的传输键
    （与 _gut_diag_transfer 同模式；父层取首个非空落 summary）。"""
    return _LAST_RESOLUTION


def reset_history() -> None:
    """进程内窗口清零并解除存储根绑定（J-R3 同款纪律；§SPEC-024：落盘
    样本跨次运行保留，入口在 reset 之后用 `configure` 重新装载）。"""
    global _LAST_RESOLUTION, _STORE_ROOT
    _HISTORY.clear()
    _LAST_RESOLUTION = None
    _STORE_ROOT = None
