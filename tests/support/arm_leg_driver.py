"""臂/flow 外部条件腿驱动（装在 cold.run_once，不补丁任何 src 符号）。

区分两类 GUT 请求（均来自真身 `shadowio._run_one_gut` 的 raw_gut_args）：
- 插桩臂分片腿：`args` 带 `-gpre_run_script=`（由 arms_exec._run_shard_leg 拼接）；
  按 `-gdir` 找到编译产物目录，读取真实 `<key>.manifest.json` 的 `test_name` 生成
  对应 GUT 运行流（保证真身 reconcile 按脚本/条目/计数对账得到真实输入）。
- 未插桩对照腿：`_gherkin_uninstrumented_comparison` 的 argv 仅 `[-gdir=...]`（无 pre_run_script）。
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

from tests.support.gut_leg_fake import make_leg_result

PASS_OUT = "res://tests/test_a.gd\n* test_a\n\t[Passed]\nRun Summary\n"
CMP_RED_OUT = "res://tests/unit/test_x.gd\n* test_a\n[Failed] test_a\nRun Summary\n"
CMP_NOEV_OUT = "Run Summary\n"


class ArmLegObserver:
    def __init__(self) -> None:
        self.shard_reqs: list = []
        self.cmp_reqs: list = []
        self.active = 0
        self.max_active = 0
        self.lock = threading.Lock()

    @property
    def shard_gdirs(self) -> list[str]:
        dirs: set[str] = set()
        for r in self.shard_reqs:
            for a in r.raw_gut_args or ():
                s = str(a)
                if s.startswith("-gdir="):
                    dirs.add(s)
        return sorted(dirs)


def is_shard_leg(req) -> bool:
    return any("pre_run_script" in str(a) for a in req.raw_gut_args or ())


def _gdir_arg(req) -> str | None:
    for a in req.raw_gut_args or ():
        if str(a).startswith("-gdir="):
            return str(a)[len("-gdir="):]
    return None


def _shard_text(req, manifest_root, red_keys: set) -> tuple[str, int]:
    gdir = _gdir_arg(req)
    root = Path(manifest_root or req.project_root)
    lines: list[str] = []
    any_red = False
    if gdir and gdir.startswith("res://"):
        gen_rel = gdir[len("res://"):].strip("/")
        gen_dir = root / gen_rel
        if gen_dir.is_dir():
            for mf in sorted(gen_dir.glob("*.manifest.json")):
                key = mf.name[: -len(".manifest.json")]
                man = json.loads(mf.read_text(encoding="utf-8"))
                names = [a["test_name"] for a in (man.get("attribution") or [])
                         if isinstance(a, dict) and a.get("test_name")]
                if not names:
                    names = [f"test_{key}"]
                is_red = key in red_keys
                any_red = any_red or is_red
                lines.append(f"{gdir}/test_{key}.gd")
                for n in names:
                    tag = "[Failed]" if is_red else "[Passed]"
                    lines.append(f"* {n}\n\t{tag}")
    if not lines:
        return PASS_OUT, 0
    return "\n".join(lines) + "\nRun Summary\n", (1 if any_red else 0)


def write_compiled_suite(suite_dir, keys) -> dict:
    """外部编译桩落盘与真编译同形的脚本与 manifest 文件并返回选择集字典。"""
    sd = Path(suite_dir)
    gen = sd / "generated"
    gen.mkdir(parents=True, exist_ok=True)
    mans = {}
    for k in keys:
        (gen / f"test_{k}.gd").write_text("extends GutTest\n", encoding="utf-8")
        att = [{"test_name": f"test_{k}", "scenario": f"S_{k}", "scenario_line": 2}]
        (gen / f"{k}.manifest.json").write_text(
            json.dumps({"attribution": att}), encoding="utf-8")
        mans[k] = {"attribution": att}
    return {"keys": list(keys), "suite_dir": str(sd), "manifests": mans}


def make_mini_mutation_project(base_dir) -> tuple[str, str]:
    proj = Path(base_dir)
    (proj / "addons" / "gut").mkdir(parents=True, exist_ok=True)
    (proj / "tests").mkdir(parents=True, exist_ok=True)
    (proj / "project.godot").write_text("config_version=5\n", encoding="utf-8")
    (proj / "addons" / "gut" / "gut_cmdln.gd").write_text("# gut\n", encoding="utf-8")
    (proj / "addons" / "gut" / "gut.gd").write_text("extends Node\n", encoding="utf-8")
    (proj / "tests" / "test_calc.gd").write_text(
        "extends GutTest\nfunc test_add():\n\tpass\n", encoding="utf-8")
    target = proj / "calc.gd"
    target.write_text(
        "extends RefCounted\nfunc add(a, b):\n\treturn a + b\nfunc sub(a, b):\n\treturn a - b\n",
        encoding="utf-8")
    return str(proj), str(target)


def install_baseline_mut_counter(monkeypatch) -> tuple[list, list]:
    from tests.support.gut_leg_fake import in_baseline_context, make_leg_result
    base: list = []
    mut: list = []
    pass_t = "res://tests/test_calc.gd\n* test_add\n\t[Passed]\nRun Summary\n"
    kill_t = "res://tests/test_calc.gd\n* test_add\n\t[Failed]\nRun Summary\n"

    def _leg(req):
        if in_baseline_context():
            base.append(req)
            return make_leg_result(0, pass_t, stdout=pass_t, status="passed")
        mut.append(req)
        return make_leg_result(1, kill_t, stdout=kill_t, status="failed")

    monkeypatch.setattr("godot_qa_toolkit.gutexec.cold.run_once", _leg)
    return base, mut


def install_arm_legs(
    monkeypatch,
    *,
    manifest_root=None,
    red_keys=(),
    cmp_kind: str = "green",
    sleep_s: float = 0.0,
    raise_exc: Exception | None = None,
    on_shard=None,
) -> ArmLegObserver:
    """在 cold.run_once 安装臂分片腿与对照腿的外部替身，返回观测器 obs。"""
    obs = ArmLegObserver()
    reds = set(red_keys)

    def _leg(req):
        with obs.lock:
            obs.active += 1
            if obs.active > obs.max_active:
                obs.max_active = obs.active
        try:
            if is_shard_leg(req) and on_shard is not None:
                on_shard()
            if sleep_s:
                time.sleep(sleep_s)
            if raise_exc is not None:
                raise raise_exc
            if is_shard_leg(req):
                obs.shard_reqs.append(req)
                txt, rc = _shard_text(req, manifest_root, reds)
                return make_leg_result(rc, txt, stdout=txt,
                                       status="passed" if rc == 0 else "failed")
            obs.cmp_reqs.append(req)
            out, rc = {
                "green": (PASS_OUT, 0),
                "red": (CMP_RED_OUT, 1),
                "no_evidence": (CMP_NOEV_OUT, 3),
            }[cmp_kind]
            return make_leg_result(rc, out, stdout=out,
                                   status="passed" if rc == 0 else "failed")
        finally:
            with obs.lock:
                obs.active -= 1

    monkeypatch.setattr("godot_qa_toolkit.gutexec.cold.run_once", _leg)
    return obs
