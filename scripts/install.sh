#!/usr/bin/env bash
# godot-qa-toolkit editable 安装脚本（SEE-1319 缺陷2 治理）。
#
# 目的：把系统级 `gqt` 的 editable 安装固定到【当前】检出的 qa-toolkit，
# 消除多工作树机器上 gqt 执行旧代码（coverage 探针版本错配）的问题。
#
# 何时重跑：
#   1) 要把 editable 安装源换到另一个检出（含首次安装）：在目标检出根跑一次，
#      它把 `pip install -e` 指到该树。
#   2) 要刷新打包元数据时：发版 / 版本号变更、依赖声明或 `[project.scripts]`
#      入口点变化之后——`pip show` 的版本与 `importlib.metadata.version` 要到
#      重装后才更新（`measurement/instrument.py` 注入 recipe 的
#      `toolchain.gqt_version` 读的也是这个元数据）。
#   不需要重跑的情况：同一检出里 HEAD 普通前进（提交、pull、rebase 合并、
#   repo-sync 把远端 master 同步进主检出）——editable 安装读的就是当前树的
#   源码，`gqt doctor` 的 `gitlink_head` 只是该树 HEAD 的记录。
# `gqt doctor` 会在安装源与当前树不一致（mismatch）或解析不到 editable 安装
# （not_installed）时提示本脚本。
#
# 重入安全：pip install -e 幂等，可重复执行。
#
# 首装等效命令（未装过 gqt / 无本脚本时手动执行，SEE-1319 D2）：
#   python3 -m pip install -e <本目录> [--break-system-packages]
# （PEP 668 externally-managed 环境——Ubuntu 23.04+/Debian 12+/WSL Python 3.12
#   系统解释器——必须带 --break-system-packages，pip 否则拒绝安装。）
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TOOLKIT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

echo "[install.sh] toolkit root: $TOOLKIT_ROOT"

# 自检：确认脚本是从某个 gqt 检出根运行的（而非被拷贝到别处执行）。
if [ ! -f "$TOOLKIT_ROOT/pyproject.toml" ] || [ ! -d "$TOOLKIT_ROOT/src/godot_qa_toolkit" ]; then
    echo "[install.sh] ERROR: $TOOLKIT_ROOT is not a godot-qa-toolkit checkout" >&2
    exit 1
fi

# PEP 668 降级（SEE-1319 D1）：externally-managed 环境直接 install 被 pip 拒绝
# exit 1——先试常规安装，命中 PEP 668 拒绝时自动带 --break-system-packages 重试
# （重试仍失败则报错退出，不静默吞）。
if ! python3 -m pip install -e "$TOOLKIT_ROOT"; then
    echo "[install.sh] plain pip install failed — retrying with --break-system-packages (PEP 668 externally-managed environment)" >&2
    python3 -m pip install --break-system-packages -e "$TOOLKIT_ROOT"
fi

echo "[install.sh] verifying..."
# 路径经环境变量传入——不经字符串拼接进 Python 源码（LOW-1：$TOOLKIT_ROOT
# 含单引号时旧写法拼断单引号字符串导致 SyntaxError 伪失败）。
GQT_TOOLKIT_ROOT="$TOOLKIT_ROOT" python3 -c "
import os
p = os.path.dirname(__import__('godot_qa_toolkit').__file__)
print(f'import resolves to: {p}')
root = os.environ['GQT_TOOLKIT_ROOT'] + '/src'
assert p.startswith(root), 'import does NOT resolve to this worktree'
"

echo "[install.sh] done. Run 'gqt doctor' to confirm ok status."
