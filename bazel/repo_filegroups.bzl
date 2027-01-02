"""类别文件包与 py_library 载体的 Starlark 生成宏（被根 BUILD 调用一次）。

输入 ``CAT_SPECS`` 由 ``tools/lint/gen_repo_filegroups.py`` 从磁盘包/目录结构自动生成。
"""

load("//bazel:repo_pkg_filegroups.bzl", "CAT_SPECS")

_GLOB_EXCL = [
    "**/__pycache__/**",
    "**/*.pyc",
    "third_party/**",
]


def repo_category_targets():
    for cat_key, spec in CAT_SPECS.items():
        if "labels" in spec:
            srcs = spec["labels"]
        else:
            srcs = native.glob(spec["globs"], allow_empty = True, exclude = _GLOB_EXCL)
        native.filegroup(
            name = "cat_" + cat_key + "_files",
            srcs = srcs,
            visibility = ["//:__subpackages__"],
        )
        native.py_library(
            name = "cat_" + cat_key + "_info",
            srcs = [],
            data = [":cat_" + cat_key + "_files"],
            imports = ["src"],
            visibility = ["//:__subpackages__"],
        )
    # §SPEC-055 CLI 子进程辅助库载体：测试在 .py import 行尾用
    # `# gazelle:include_dep //:cli_subproc_py_info` 自声明后，Gazelle 把它写进目标
    # deps，runfiles 即带上 gqt_cli py_binary（含完整 src 闭包）。替代原手抄 CLI 名单。
    native.py_library(
        name = "cli_subproc_py_info",
        srcs = [],
        data = ["//tools/gates:gqt_cli"],
        imports = ["src"],
        visibility = ["//:__subpackages__"],
    )
