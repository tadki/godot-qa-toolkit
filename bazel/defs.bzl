"""统一测试入口宏（大计划 §2「我们自己写的只有统一入口宏」）。

SEE-1819 返修 1（H1）：宏回到薄封装——
- tags：`fast` + 名单（KOL 三标签 / 纯真机 real_godot+manual）。
- env：PYTHONDONTWRITEBYTECODE / PYTHONNOUSERSITE。
- deps：仅包初始化入口（`//src/godot_qa_toolkit:__init__`，任何
  `import godot_qa_toolkit.*` 都会先执行它；属语义必需）与
  `@pypi//pytest_timeout`（pytest 插件基座，`pytest.mark.timeout` 在
  strict-markers 下需注册）。
- data：仅 `//:gqt_pyproject`（pytest 的配置文件，官方文档要求入
  runfiles）与 KOL tar（KOL 目标）。

**不再**给所有测试挂全树 data 或 `cli`/`increment` 等公共 deps（那会把
「改哪儿跑哪儿」废掉）。`data` 按真实读取挂在读取它的测试/helper 上：
见各测试 BUILD 或 `//tests:data_*` helper 目标。

注意：Starlark 无法读仓库文件，KOL / 纯真机 / 扫描 / CLI / 补挂名单以显式
常量维护（`KOL_TARGET_LABELS` 在本文件，其余见 `bazel/test_tables.bzl`；
与 `bazel/kol_targets_see1819.txt` 等清单一致，由 manifest_test 核对）。
"""

load("@rules_python//python:pytest_test.bzl", _official_pytest_test = "pytest_test")
load("//bazel:test_tables.bzl", "REAL_GODOT_LABELS", "SCAN_TEST_LABELS", "CLI_SUBPROC_TEST_LABELS", "EXTRA_DATA_BY_LABEL", "EXTRA_DEPS_BY_LABEL")

# 依赖 KOL 的测试目标（`bazel/kol_targets_see1819.txt` 同源）。
KOL_TARGET_LABELS = [
    "//tests/bdd:test_see1288_fork_cli",
    "//tests/bdd:test_see1546_wp1a_kol",
    "//tests/unit:test_complexity_wp1a_see1546",
    "//tests/unit:test_risk_see1546",
    "//tests/unit:test_risk_crap_contract",
    "//tests/unit:test_risk_identity_shadow",
]


def _matches(label, names):
    return label in names or ("//" + label.split("//", 1)[-1]) in names


def _extra_for(label, table):
    hit = table.get(label)
    if hit == None:
        hit = table.get("//" + label.split("//", 1)[-1])
    return hit if hit != None else []


def pytest_test(
        name,
        data = None,
        tags = None,
        env = None,
        deps = None,
        imports = None,
        **kwargs):
    """gqt 测试目标统一入口（map_kind 目标，薄封装）。"""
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
    is_kol = _matches(label, KOL_TARGET_LABELS)
    is_real = _matches(label, REAL_GODOT_LABELS)
    is_cli_subproc = _matches(label, CLI_SUBPROC_TEST_LABELS)
    is_scantest = _matches(label, SCAN_TEST_LABELS)
    is_bdd_pkg = native.package_name() == "tests/bdd"
    full_tags = list(tags) + ["fast"]
    if is_kol:
        full_tags = full_tags + ["local", "no-cache", "no-remote-exec"]
    if is_real:
        full_tags = [x for x in full_tags if x not in ("fast", "manual")] + ["real_godot"]
    full_data = list(data) + ["//:gqt_pyproject"]
    if is_real:
        full_data = full_data + ["@godot_engine//:godot", "@gut//:gut", "@gut//:gut_cmdln"]
    if is_bdd_pkg:
        full_data = full_data + ["//:gqt_features"]
    if is_cli_subproc:
        # P-2：纯子进程调 gqt 的目标把 py_binary 放 data（语义如实：不是
        # 测试自身的 Python import deps），其 runfiles 带上完整 CLI 树。
        full_data = full_data + ["//tools/gates:gqt_cli"]
    if is_scantest:
        full_data = full_data + [
            "//:gqt_all_py_tree",
            "//:gqt_repo_data_tree",
            "//:gqt_features",
            "//:github_tree",
        ]
    full_data = full_data + _extra_for(label, EXTRA_DATA_BY_LABEL)
    if is_kol:
        full_data = full_data + [
            "//:third_party/kol-232a1580.tar.gz",
            "//:third_party/kol-fork-cli-tree.tar.gz",
        ]
    if is_real:
        if "timeout" not in kwargs:
            kwargs["timeout"] = "long"
        env = dict(env, **{
            "GQT_GODOT_BIN": "$(rootpath @godot_engine//:godot)",
            "GQT_FORMS_GUT_CMDLN": "$(rootpath @gut//:gut_cmdln)",
        })
    real_args = ["-m", "real_godot"] if is_real else []
    _official_pytest_test(
        name = name,
        args = ["-p", "no:randomly"] + real_args + list(kwargs.pop("args", [])),
        data = full_data,
        deps = depset(list(deps) + [
            "//src/godot_qa_toolkit:__init__",
            "@pypi//pytest_timeout",
        ] + _extra_for(label, EXTRA_DEPS_BY_LABEL)).to_list(),
        imports = imports,
        tags = full_tags,
        env = dict(env, **{
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONNOUSERSITE": "1",
        }),
        **kwargs
    )
