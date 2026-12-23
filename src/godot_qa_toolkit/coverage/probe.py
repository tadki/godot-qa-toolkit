"""coverage 探针/ sink 常量中立叶（SEE-1771 §SPEC-005 P1a）。

原先定义在 coverage/runner.py——instrument（插桩生成器）经 `_rt()`
运行时回指 runner 取常量，backup（measurement）为常量跨域 import
runner 执行模块，都是 P1a 要拆除的回指。常量提为本中立叶后：

- `instrument` 直取本叶（同域）；
- `measurement/backup` 只 import 本叶常量，不再触 runner；
- `runner` 保留 re-export（已插桩守卫自用 + 既有命名空间兼容）。

零依赖（标准库以外无 import）——D2 中立叶判据适用。
"""

PROBE_PREFIX = "__qa_cov_probe_"

# 探针 sink 统一写 Godot 管理的 user:// 应用数据目录（相对路径在
# win64/Linux 两侧对 FileAccess 的写入可见性/时序脆弱；user:// 是
# Godot 管理的应用数据目录，两侧 OS 均为本地可靠文件系统）。
_SINK_DIR_MARKER = "user://"
