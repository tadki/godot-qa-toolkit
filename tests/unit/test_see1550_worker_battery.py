"""SEE-1550 §SPEC-020 ③——W 通道等价电池（真实引擎，资格期判据）。

worker-eligible 形态（R-DW4 Owner 裁决后收敛为三：runtime_load /
class_name / inner_class）：worker 通道与冷 oracle 逐位对比——verdict /
kill 集合 / stable-id 必须全等（§SPEC-020 DoD）。scene_script /
composition_root（场景缓存持有）与 preload_late（闭包传递场景持有）按
closure_scene_cached 谓词回退归冷（路由单测已钉，此处不重跑）。

真机组（SEE-1658 §SPEC-004）：无引擎时 require_real_godot 具名失败
（不 skip），与 forms BDD 同型。项目面为只读模板 + 每条用例真拷贝
（SEE-1684 原子化 A2/A3）。
"""

import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from godot_qa_toolkit.mutation.runner import run_mutation

REPO = Path(__file__).resolve().parents[2]
FIXTURE_TEMPLATE = REPO / "tests" / "fixtures" / "see1550_forms"

pytestmark = pytest.mark.real_godot  # SEE-1658 §SPEC-004

ELIGIBLE_FORMS = (
    "res://forms/runtime_load.gd",
    "res://forms/class_name_form.gd",
    "res://forms/inner_class_form.gd",
)


from tests.support.real_godot import (  # noqa: E402 — S6/S7 单源
    build_real_project_template,
    engine_subprocess_env,
    gut_addon_src,
    require_real_godot,
)


@pytest.fixture(scope="module")
def worker_battery_template(tmp_path_factory):
    """只读模板工厂（SEE-1684 A2/S3 白名单）：模板 + GUT + 引擎导入
    一次，冻结只读。"""
    require_real_godot()  # A1：显式选择真机组时引擎必须在场，不 skip
    root = tmp_path_factory.mktemp("see1550_worker_tpl") / "proj"
    shutil.copytree(FIXTURE_TEMPLATE, root)
    shutil.copytree(gut_addon_src(), root / "addons" / "gut")
    godot = require_real_godot()  # §SPEC-023：S2 (d)(e) 单源化
    tpl = build_real_project_template(
        root, godot_bin=godot, timeout=300, cwd=root,
        env=engine_subprocess_env(godot_bin=godot,
                                  home_root=tmp_path_factory.mktemp(
                                      "see1550_worker_tpl_home")))
    yield tpl
    tpl.release()


@pytest.fixture
def battery_project(worker_battery_template, tmp_path):
    """每条用例一份真拷贝（同文件用例互不共享可变状态）。"""
    return worker_battery_template.clone(tmp_path / "proj")


def _verdict_map(payload: dict) -> dict:
    """(id → verdict) 全息面：failures 记录 + killed 证书 id。"""
    results = payload.get("results") or [payload]
    out = {}
    for r in results:
        for f in r.get("failures", []):
            if "verdict" in f:
                out[f.get("id", f.get("file"))] = f["verdict"]
        for cert in r.get("summary", {}).get("killed_by_certificates", []):
            out[cert["id"]] = "killed"
    return out


@pytest.mark.parametrize("target_res", ELIGIBLE_FORMS)
def test_worker_matches_cold_oracle(battery_project, target_res):
    """worker 通道 vs 冷 oracle：verdict 分区/kill 集合/stable-id 逐位一致。"""
    target_fs = str(battery_project / target_res.removeprefix("res://"))
    common = dict(budget=30, timeout_s=180, mutate_all=True)
    cold = run_mutation(target_fs, str(battery_project),
                        worker_channel=False, **common)
    worker = run_mutation(target_fs, str(battery_project),
                          worker_channel=True, **common)
    assert cold["ok"] is True, cold["summary"]
    assert worker["ok"] is True, worker["summary"]
    # scheme 标签
    assert cold["summary"].get("exec_scheme") == "cold-shadow/1"
    assert worker["summary"].get("exec_scheme") == "worker-reset/1"
    # kill 面逐位一致（stable-id 级）
    c_map, w_map = _verdict_map(cold), _verdict_map(worker)
    assert c_map == w_map, (target_res, c_map, w_map)
    assert cold["summary"]["mutants"] == worker["summary"]["mutants"]
    assert cold["summary"]["killed"] == worker["summary"]["killed"]
