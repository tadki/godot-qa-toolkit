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
