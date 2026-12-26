"""统一测试入口宏（大计划 §2「我们自己写的只有统一入口宏」）。

map_kind 把 py_test 映射到本符号（符号名必须叫 pytest_test）：挂 fast
车道标签、运行期要读的文件、必需环境；KOL 目标按
bazel/kol_targets_see1819.txt 加 local/no-cache/no-remote-exec 三标签
（防私有内容落缓存，v1.1 §6）。

注意：本文件在 BUILD 实例化期不能读仓库文件（Starlark 无 IO）。KOL
清单以**显式名单**维护（与 bazel/kol_targets_see1819.txt 同步），由
//:bazel_target_files_test 核对两份一致。
"""

load("@rules_python//python:pytest_test.bzl", _official_pytest_test = "pytest_test")

# 依赖 KOL 的测试目标（与 bazel/kol_targets_see1819.txt 同源、两份一致由
# //:kol_targets_manifest_test 核对）。
# §SPEC-A19：纯真机文件（阶段 A 打 real_godot + manual 标签；阶段 2 接真机后去 manual）
REAL_GODOT_ONLY_LABELS = [
    "//tests/bdd:test_see1550_forms",
    "//tests/integration:test_see1691_mutation_e2e",
    "//tests/integration:test_see1726_caliper_parallel",
    "//tests/unit:test_c3r21_d2_same_basename_build_see1645",
    "//tests/unit:test_see1550_worker_battery",
    "//tests/unit:test_see1606_p2r1_d2_battery",
    "//tests/unit:test_see1738_hang_real_forms",
    "//tests/unit:test_see1738_wait_samples_real_forms",
    "//tests/unit:test_see1738_worker_leg_error_isolation",
    "//tests/unit:test_see1756_baseline_dirty_real",
]

KOL_TARGET_LABELS = [
    "//tests/bdd:test_see1288_fork_cli",
    "//tests/bdd:test_see1546_wp1a_kol",
    "//tests/unit:test_complexity_wp1a_see1546",
    "//tests/unit:test_risk_see1546",
]


def pytest_test(
        name,
        data = None,
        tags = None,
        env = None,
        deps = None,
        imports = None,
        **kwargs):
    """gqt 测试目标统一入口（map_kind 目标）。"""
    if data == None:
        data = []
    if tags == None:
        tags = []
    if env == None:
        env = {}
    if deps == None:
        deps = []
    if imports == None:
        imports = ["../.."]
    label = str(native.package_relative_label(":" + name))
    is_kol = label in KOL_TARGET_LABELS or ("//" + label.split("//", 1)[-1] in KOL_TARGET_LABELS)
    full_tags = tags + ["fast"]
    is_real_only = (label in REAL_GODOT_ONLY_LABELS
                    or ('//' + label.split('//', 1)[-1]) in REAL_GODOT_ONLY_LABELS)
    if is_kol:
        full_tags = full_tags + ["local", "no-cache", "no-remote-exec"]
    if is_real_only:
        full_tags = [x for x in full_tags if x != "fast"] + ["real_godot", "manual"]
    _official_pytest_test(
        name = name,
        data = data + [
            "//:gqt_test_runtime_files",
            "//:gqt_all_py_tree",
            "//:gqt_repo_data_tree",
        ] + ([
            "//:third_party/kol-232a1580.tar.gz",
            "//:third_party/kol-fork-cli-tree.tar.gz",
        ] if is_kol else []),
        deps = depset(deps + [
            "//tests/support:see1819_cap_rule",
            "//src/godot_qa_toolkit:cli",
            "//src/godot_qa_toolkit/measurement:increment",
            "//src/godot_qa_toolkit/measurement:increment_runner",
            "@pypi//pytest_timeout",
        ]).to_list(),
        imports = imports,
        tags = full_tags,
        env = dict(env, **{
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONNOUSERSITE": "1",
        }),
        **kwargs
    )
