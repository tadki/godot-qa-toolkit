"""SEE-1831② test_see1728_k* 拆分共享 helper（逐字搬移）。"""

from godot_qa_toolkit.mutation import runner_batch  # noqa: E402,F401 — SEE-1831② 补丁宿主随定义模块（E4a 可见）

from godot_qa_toolkit.mutation.diffengine import (  # noqa: F401
    DiffPlan,
    _classify_by_verdict,
    plan_diff,
)



def mrunner_run(target, proj, mutate_all=False):
    """run_mutation 直调（产品循环；替身已由调用方钉在单腿层）。"""
    from godot_qa_toolkit.mutation import runner as mrunner
    return runner_batch.run_mutation(str(target), str(proj), budget=10,
                                tests_glob="res://tests/",
                                mutate_all=mutate_all)
