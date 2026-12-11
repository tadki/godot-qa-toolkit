"""SEE-1684 运行态门探针（G4/G5 观察面；isolation_runner 以
`-p tests.ci.isolation_probe` 加载）。

仅在环境变量 `GQT_ISOLATION_REPORT` 指向账本文件（JSONL）时工作，
其余进程零作用：

- G5：每条用例（pytest_runtest_protocol 包络）前后对 `GQT_*` 环境键与
  登记的产品模块全局（`_GLOBALS_REGISTRY`）快照比对，差异逐条落账本；
- G4：包一层 `tests.support.real_godot.RealProjectTemplate`——模板冻结
  完成即快照（逐文件 sha256+权限位），session 结束复点比对（对模板零
  写入即零差异）；`clone()` 记录克隆对并校验克隆树与模板树无同
  (dev, ino) 文件（硬链接 / 写穿模板检测）。
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

import pytest

# 登记的产品模块全局（有泄漏史的共享可变状态；conftest 的 autouse 已
# 复位 truth_select 台账，此处不重复登记）。SEE-1738 Harden 补登：腿尾
# 输出、timing history、变异/测量两条诊断账本。
GLOBALS_REGISTRY = (
    ("godot_qa_toolkit.mutation.runner", "_BASELINE_RED_MAP"),
    ("godot_qa_toolkit.mutation.runner", "_FACE_SCRIPT_BY_BASENAME"),
    ("godot_qa_toolkit.mutation.runner", "_LAST_LEG_TAIL"),
    ("godot_qa_toolkit.mutation.host_wait", "_HISTORY"),
    ("godot_qa_toolkit.mutation.runner", "_LAST_GUT_DIAGNOSTICS"),
    ("godot_qa_toolkit.measurement.shadowio", "GUT_DIAGNOSTICS_LEDGER"),
)

probe = None  # type: "_Probe | None"


def _canonical(value) -> str:
    if isinstance(value, (set, frozenset)):
        return "set:" + repr(sorted(map(str, value)))
    if isinstance(value, dict):
        return "dict:" + repr(sorted(
            (str(k), repr(v)) for k, v in value.items()))
    return repr(value)


def _env_snapshot() -> dict:
    return {k: v for k, v in os.environ.items() if k.startswith("GQT_")}


def _globals_snapshot() -> dict:
    import importlib

    out = {}
    for mod_name, attr in GLOBALS_REGISTRY:
        key = f"{mod_name}.{attr}"
        try:
            mod = importlib.import_module(mod_name)
            out[key] = _canonical(getattr(mod, attr))
        except (ImportError, AttributeError) as exc:
            out[key] = f"registry-error: {exc}"
    return out


def _tree_snapshot(root: Path) -> dict:
    """逐文件 sha256 + 权限位（含目录位）快照。"""
    out = {}
    for p in sorted(root.rglob("*")):
        rel = str(p.relative_to(root))
        st = p.stat()
        if p.is_dir():
            out[rel + "/"] = oct(st.st_mode)
        else:
            digest = hashlib.sha256(p.read_bytes()).hexdigest()
            out[rel] = f"{digest}:{oct(st.st_mode)}"
    return out


def _shared_inodes(template_root: Path, clone_root: Path) -> list:
    def _inos(root: Path) -> set:
        return {(p.stat().st_dev, p.stat().st_ino)
                for p in root.rglob("*") if p.is_file()}
    return sorted(str(i) for i in _inos(template_root) & _inos(clone_root))


class _Probe:
    def __init__(self, report_path: str):
        self.path = Path(report_path)
        self.templates: dict = {}
        self.clones: list = []

    def emit(self, record: dict) -> None:
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")

    def register_template(self, root: Path, snapshot: dict) -> None:
        self.templates[str(root)] = {"snapshot": snapshot, "verified": False}

    def verify_template(self, root: Path, released: bool) -> None:
        entry = self.templates.get(str(root))
        if entry is None or entry["verified"]:
            return
        now = _tree_snapshot(root)
        snap = entry["snapshot"]
        changed = sorted((set(snap) | set(now))
                         - {p for p in set(snap) & set(now)
                            if snap.get(p) == now.get(p)})
        self.emit({"kind": "template", "root": str(root),
                   "files": len(snap), "changed": changed[:20],
                   "released": released, "ok": not changed})
        entry["verified"] = True


def pytest_configure(config):
    global probe
    report_path = os.environ.get("GQT_ISOLATION_REPORT")
    if not report_path:
        return
    probe = _Probe(report_path)
    probe.emit({"kind": "session-start", "cwd": os.getcwd()})
    from tests.support import real_godot as _rg

    orig_init = _rg.RealProjectTemplate.__init__

    def _init_wrapper(self, root, godot_bin):
        orig_init(self, root, godot_bin)
        if probe is not None:
            probe.register_template(Path(root), _tree_snapshot(Path(root)))
    _rg.RealProjectTemplate.__init__ = _init_wrapper

    orig_clone = _rg.RealProjectTemplate.clone

    def _clone_wrapper(self, dest):
        out = orig_clone(self, dest)
        if probe is not None:
            probe.clones.append((self.root, Path(dest)))
        return out
    _rg.RealProjectTemplate.clone = _clone_wrapper

    orig_release = _rg.RealProjectTemplate.release

    def _release_wrapper(self):
        # 比对必须在解冻之前——release 的语义就是恢复可写位
        if probe is not None:
            probe.verify_template(self.root, released=True)
        return orig_release(self)
    _rg.RealProjectTemplate.release = _release_wrapper


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_protocol(item, nextitem):
    if probe is None:
        yield
        return
    before = (_env_snapshot(), _globals_snapshot())
    yield
    after = (_env_snapshot(), _globals_snapshot())
    env_before, glob_before = before
    env_after, glob_after = after
    env_diff = {}
    for k in sorted(set(env_before) | set(env_after)):
        if env_before.get(k) != env_after.get(k):
            env_diff[k] = [env_before.get(k), env_after.get(k)]
    glob_diff = sorted(k for k in set(glob_before) | set(glob_after)
                       if glob_before.get(k) != glob_after.get(k))
    # 每条用例都落一条（干净 = 差异为空）——观察面完整性由运行器对账
    probe.emit({"kind": "case", "nodeid": item.nodeid,
                "env_diff": env_diff, "globals_diff": glob_diff})


@pytest.hookimpl(hookwrapper=True)
def pytest_sessionfinish(session, exitstatus):
    """未走 release 的模板（异常路径）在 session 收尾兜底比对一次。"""
    if probe is not None:
        for root in list(probe.templates):
            probe.verify_template(Path(root), released=False)
        for troot, croot in probe.clones:
            shared = _shared_inodes(troot, croot)
            probe.emit({"kind": "clone-inode", "clone": str(croot),
                        "shared": shared[:10], "ok": not shared})
        probe.emit({"kind": "session-end"})
    yield
