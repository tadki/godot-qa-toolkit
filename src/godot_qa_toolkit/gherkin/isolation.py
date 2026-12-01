"""真实 Godot 启动的一次性环境隔离兼容面（SEE-1679 M3 零行为抽取）。

本体物理迁至叶包 ``gutexec.engine``（§3 隔离环境段；函数体逐字节一致）。
本模块按名再导出全部旧命名空间成员——``gherkin.isolation.*`` 的既有
import 与消费点（gherkin.addon / gherkin.run / gherkin.suite /
gherkin.mutate_runner / tests）不变。该模块面无可补丁的模块全局（测试
补丁清单为零行），按名转发即可维持调用链。

平台语义（与启动层 WSLENV 放行纪律一致，不解析二进制、不调用外部工具
——隔离路径必须零子进程副作用）：

- **Linux 原生**（非 WSL）：仅 Linux 路径隔离；APPDATA 属 win64 语义
  不设；WSLENV 原样继承——不清空、不追加（无副作用）。
- **WSL**（`WSL_DISTRO_NAME` 存在，可经 interop 拉起 Windows Godot）：
  Windows 侧只认 Windows 路径且**必须**经 WSLENV 显式放行（`/w` = 仅
  Windows 侧可见），否则 Windows 侧回落到宿主 %APPDATA%（真实用户
  目录）。隔离值以 `\\wsl.localhost\\<distro>\\...` UNC 形态给出（纯
  函数构造），**绝不透传宿主 Windows 用户路径**；已有 WSLENV 追加不
  覆写（LOW-4 纪律）。

隔离根放在系统临时目录（不在项目树内），因此交付树与生成暂存区零写入。
"""

from __future__ import annotations

from ..gutexec.engine import (  # noqa: F401 — 同名转发（零行为抽取）
    _LINUX_SIDE_VARS,
    _PID_TAGGED_SUFFIX_RE,
    _WIN_SHARED_VARS,
    _sweep_pid_tagged_dirs,
    _sweep_stale_iso_roots,
    _unc_path,
    _wsl_distro,
    isolated_godot_env,
    IR_OVERRIDE_ENV,
)
