"""SEE-1356 L1 — cross-process timing store + timeout budget negotiation.

根因（SEE-1268 实证）：mutation/coverage 的默认 timeout 静态（60s/120s），KOL
GUT baseline ~108s；每个新进程从 0 学习，baseline 轮自身无预算保护。

定案（plan-debate 终裁，v2 适配）：
- 预算公式：``budget = min(cap=600, max(explicit, 2.0×anchor + 1))``；
  anchor = 有历史取 last，否则 bootstrap 180s（SEE-1268 封条，不许再砍）。
  explicit 只抬下限、不受 cap 截断；有历史不设额外 floor（低耗 chunk 不拍
  脑袋抬预算）；``+1`` 继承 mutation runner 的现行语义。
- 存储：``<project>/.qa-cache/gqt-timing/``（自含 .gitignore），key =
  sha1(realpath(file) + suite_kind + tests_glob)，TTL 7 天 + git_rev 失效。
- 统计量：samples tail-10 + p90 只落盘为观察字段（baseline_p90），待实证
  再升格为锚。
- 判定语义：baseline 永远实测、缓存只喂预算锚（killed/alive 差集对照基准
  不得来自缓存）；SPEC-009 dry-run 跳过读写。
- 双 env：GQT_TIMEOUT_SCALE（默认 2.0）/ GQT_BOOTSTRAP_TIMEOUT_S（默认 180）。
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import time
from pathlib import Path
from godot_qa_toolkit.gutexec.env_config import env_get

# 预算封顶（秒）：只有"无 explicit"的派生预算被截断到它；explicit 不受 cap。
BUDGET_CAP_S = 600
# bootstrap 锚（秒）：SEE-1268 封条——无历史时的唯一 floor 出处。
BOOTSTRAP_TIMEOUT_S = 180
# 缓存条目有效期（天）：超期视为无历史。
TTL_DAYS = 7
SAMPLES_TAIL = 10

DEFAULT_TIMEOUT_SCALE = 2.0
ENV_TIMEOUT_SCALE = "GQT_TIMEOUT_SCALE"
ENV_BOOTSTRAP_S = "GQT_BOOTSTRAP_TIMEOUT_S"


def timeout_scale() -> float:
    raw = env_get(ENV_TIMEOUT_SCALE, "")
    try:
        v = float(raw)
        return v if v > 0 else DEFAULT_TIMEOUT_SCALE
    except (TypeError, ValueError):
        return DEFAULT_TIMEOUT_SCALE


def bootstrap_timeout_s() -> int:
    raw = env_get(ENV_BOOTSTRAP_S, "")
    try:
        v = int(float(raw))
        return v if v > 0 else BOOTSTRAP_TIMEOUT_S
    except (TypeError, ValueError):
        return BOOTSTRAP_TIMEOUT_S


def resolve_budget(
    explicit: int | None,
    last_elapsed: float | None,
    scale: float | None = None,
    bootstrap: int | None = None,
) -> tuple[int, str]:
    """纯函数：预算协商四分支全覆盖。

    返回 ``(budget_s, timing_source)``，timing_source ∈ explicit|store|bootstrap
    ——归因给"最终决定预算的那一方"：
    - explicit 给定且高于派生值：explicit 赢（不受 cap 截断）→ "explicit"；
    - 其余情况归因 anchor 来源：有历史 "store"，无历史 "bootstrap"。
    - explicit 抬下限：budget = max(explicit, anchor×scale+1)；explicit 缺省：
      budget = min(cap, anchor×scale+1)；anchor：有历史取 last（不设额外
      floor），无历史取 bootstrap。``+1`` 继承 runner.py 现行语义（非新设计）。
    """
    # env 缺省实时读取（GQT_TIMEOUT_SCALE / GQT_BOOTSTRAP_TIMEOUT_S 双 env）。
    k = timeout_scale() if scale is None else scale
    b = bootstrap_timeout_s() if bootstrap is None else bootstrap
    anchor = last_elapsed if last_elapsed is not None else float(b)
    derived = int(anchor * k) + 1
    if explicit is not None and int(explicit) > derived:
        return int(explicit), "explicit"
    source = "store" if last_elapsed is not None else "bootstrap"
    if explicit is not None:
        return max(int(explicit), derived), source
    return min(BUDGET_CAP_S, derived), source


def explicit_timing_meta() -> dict:
    """timing store 未接入时的报告缺省：显式 timeout 即最终预算。"""
    return {"timing_source": "explicit", "samples_n": 0, "baseline_p90": None}


def suggested_action_kind(timeout_s: int) -> str:
    """补救动作类型：raise_timeout（未到上限）/ narrow_face（已到上限）。"""
    return "raise_timeout" if int(timeout_s) < BUDGET_CAP_S else "narrow_face"


def suggested_action(timeout_s: int) -> str:
    """baseline 超时后的可执行补救指令（禁止自相矛盾）。

    SEE-1589 A-H1：旧实现恒回显 `rerun with --timeout 600`——当用户已经
    用 600 仍超时，该建议不可执行。到达/超过预算上限时改为窄面处置：
    `--select full` 是整套 GUT 审计，真实规模项目不可能在预算内完成。
    """
    if suggested_action_kind(timeout_s) == "raise_timeout":
        return f"rerun with --timeout {BUDGET_CAP_S}"
    return (f"full-face baseline exceeded the {int(timeout_s)}s budget cap: "
            "--select full runs the project's whole GUT suite, which does "
            "not fit this budget on real-scale projects; rerun with "
            "--select line|fn (default line) or a caliper face "
            "(--lines/--mutation), or reduce the project's .gutconfig.json "
            "dirs")


def project_relative(project_root: str, file_path: str) -> str:
    """SEE-1405 §SPEC-001：store key 路径成分归一为项目内相对路径。

    绝对 realpath 让同一份源码在不同检出（投影/非投影、跨机器）下产出
    不同 key——跨检出续跑与基线复用双双静默失效。项目外文件（异常输入）
    退回绝对 realpath，保持确定性但不承诺跨检出稳定。
    """
    root = str(Path(project_root).resolve())
    real = str(Path(file_path).resolve())
    try:
        return str(Path(real).relative_to(root)).replace("\\", "/")
    except ValueError:
        return real


def binary_kind_tag(binary_kind: str | None = None) -> str:
    """key 二进制成分（§SPEC-012 发现二）：None 时按目标二进制实时解析。"""
    if binary_kind is None:
        from godot_qa_toolkit.gutexec.engine import detect_binary_kind
        binary_kind = detect_binary_kind()
    return binary_kind


def store_key(project_root: str, file_path: str, suite_kind: str,
              tests_glob: str | None, binary_kind: str | None = None) -> str:
    kind = binary_kind_tag(binary_kind)
    rel = project_relative(project_root, file_path)
    payload = f"{rel}|{suite_kind}|{tests_glob or ''}|{kind}"
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()


class TimingStore:
    """``<project>/.qa-cache/gqt-timing/<key>.json`` — one sample per baseline run.

    key = sha1(项目内相对路径 + suite_kind + tests_glob)。SEE-1405 §SPEC-001
    迁移注记：路径成分由绝对 realpath 改为项目相对（跨检出/投影同 key），
    旧 store 条目一次性失效（显式披露，不脏合并）。失效判据：mtime 超 TTL
    天，或记录的 git_rev ≠ 当前 rev。读失败/损坏 = 无历史（诚实降级，
    绝不抛出）。
    """

    def __init__(self, project_root: str, file_path: str, suite_kind: str,
                 tests_glob: str | None = None, now: float | None = None,
                 binary_kind: str | None = None):
        self.project_root = str(Path(project_root).resolve())
        self.file_path = file_path
        self.suite_kind = suite_kind
        self.tests_glob = tests_glob
        self.binary_kind = binary_kind_tag(binary_kind)
        self.key = store_key(project_root, file_path, suite_kind, tests_glob,
                             binary_kind=self.binary_kind)
        self._now = time.time() if now is None else now

    def ensure_store_dir(self) -> None:
        """Create the store dir + self-ignoring .gitignore once per call site.

        LOW2 (Final Review): the .gitignore write used to ride every
        record() — a hot-path rewrite of a file that only needs to exist.
        Self-ignoring is an idempotent directory-initialization semantic:
        write it only when missing (never a per-record touch, never a
        second-guess of the existing file).
        """
        self.store_dir.mkdir(parents=True, exist_ok=True)
        gitignore = self.store_dir / ".gitignore"
        if not gitignore.exists():
            # 自含 ignore：缓存目录对目标项目 git 不可见（不改目标 .gitignore）。
            gitignore.write_text("*\n", encoding="utf-8")

    @property
    def store_dir(self) -> Path:
        return Path(self.project_root) / ".qa-cache" / "gqt-timing"

    @property
    def entry_path(self) -> Path:
        return self.store_dir / f"{self.key}.json"

    def _git_rev(self) -> str | None:
        try:
            out = subprocess.run(
                ["git", "rev-parse", "HEAD"],
                cwd=self.project_root, capture_output=True, text=True, timeout=10,
            )
            rev = out.stdout.strip()
            return rev or None
        except (OSError, subprocess.SubprocessError):
            return None

    def read(self) -> dict | None:
        """有效条目 {last, p90, samples_n, samples, git_rev} 或 None（无历史）。"""
        try:
            raw = json.loads(self.entry_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        age_s = self._now - float(raw.get("updated_at", 0))
        if age_s > TTL_DAYS * 86400:
            return None
        if raw.get("git_rev") != self._git_rev():
            return None
        samples = [float(s) for s in raw.get("samples", []) if isinstance(s, (int, float))]
        if not samples:
            return None
        return {
            "last": samples[-1],
            "p90": _p90(samples),
            "samples_n": len(samples),
            "samples": samples,
        }

    def record(self, elapsed_s: float) -> bool:
        """Append one baseline sample (tail-10 kept). Returns True on write.

        best-effort：写失败静默返回 False（预算锚是增强，不是契约）。
        """
        try:
            self.ensure_store_dir()
            samples: list[float] = []
            try:
                old = json.loads(self.entry_path.read_text(encoding="utf-8"))
                samples = [float(s) for s in old.get("samples", [])]
            except (OSError, ValueError):
                samples = []
            samples.append(round(float(elapsed_s), 3))
            samples = samples[-SAMPLES_TAIL:]
            doc = {
                "schema": "see1356-l1-timing/1",
                "suite_kind": self.suite_kind,
                "tests_glob": self.tests_glob,
                "git_rev": self._git_rev(),
                "updated_at": self._now,
                "samples": samples,
                "last": samples[-1],
                "p90": _p90(samples),
                "samples_n": len(samples),
            }
            tmp = self.entry_path.with_suffix(f".tmp.{os.getpid()}")
            tmp.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
            os.replace(tmp, self.entry_path)
            return True
        except OSError:
            return False


def _p90(samples: list[float]) -> float:
    """Nearest-rank p90 over the tail-10 sample set（观察字段，非锚）。"""
    if not samples:
        return 0.0
    ordered = sorted(samples)
    idx = max(0, min(len(ordered) - 1, -(-len(ordered) * 9 // 10) - 1))
    return ordered[idx]


# 运行通道身份词汇（SEE-1771 H2 中立化）：mutation 通道身份与 coverage
# 缓存身份戳共用同一 canonical cold 方言常量——原定义在 mutation.identity，
# coverlink 为消费它而反向依赖 mutation 内部子模块；提为中立叶词汇后
# 双方只依赖本叶（唯一定义点，防字面量漂移）。
COLD_SCHEME = "cold-shadow/1"
