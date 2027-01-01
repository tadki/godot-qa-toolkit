"""SEE-1836-s3 §SPEC-010：GQT_GODOT_BIN 覆盖的显式会话槽。

历史通道是入口层把解析出的绝对路径写进 ``os.environ``（进程级黑板，
``cli.main()`` 手工枚举恢复）——写点经 E1 零容忍退役。本模块把该值
收口为单一持有者：入口层（cli_preflight 的 --godot-bin / env 相对路径
解析门）经 :func:`set_godot_bin` 注入解析后的绝对路径，域消费点
（engine.resolved_godot_path、各子进程 env 构造点）按
「会话槽优先、回退外部环境变量」取值；派生子进程经
:func:`merge_into_env` 把该路径并入子进程自己的环境字典——进程级
``os.environ`` 全程零写点。

所有权与生命周期（SEE-1773 lint 规则2 的登记事实）：

- 持有者：本模块 ``_ACTIVE_GODOT_BIN``（唯一真身）。
- 写者：``cli_preflight._apply_godot_bin_or_contract``（入口门后 set；
  值 = --godot-bin / GQT_GODOT_BIN env 两通道按子进程 cwd 解析出的
  绝对路径）。
- 读者：``gutexec.engine.resolved_godot_path``（解析链单一出处）、
  ``measurement.recipe`` 工具链探测、各 godot/GUT 子进程 env 构造点
  （经 :func:`merge_into_env`）。
- 生命周期：CLI 单次调用即完整 run（进程随命令结束退出，无跨命令
  泄漏面；库直调多 run 场景由调用方显式 reset）。
"""

from __future__ import annotations

__all__ = ["set_godot_bin", "get_godot_bin", "reset_godot_bin",
           "merge_into_env", "session_godot_bin", "use_godot_bin",
           "init_worker", "pool_initargs"]

# 会话槽：None = 当前无显式解析路径（下游全量回退 env 用户配置面）。
# 只经 set_godot_bin 重绑；get_godot_bin 只读。
_ACTIVE_GODOT_BIN: "str | None" = None


def set_godot_bin(path: str) -> None:
    """注入当前 run 解析后的 godot 二进制绝对路径（入口解析门专用）。"""
    global _ACTIVE_GODOT_BIN
    _ACTIVE_GODOT_BIN = path


def get_godot_bin() -> "str | None":
    """当前会话槽里的显式路径；未注入时 None（下游回退 env/PATH）。"""
    return _ACTIVE_GODOT_BIN


def reset_godot_bin() -> None:
    """复位会话槽（库直调多 run 场景显式收口用）。"""
    global _ACTIVE_GODOT_BIN
    _ACTIVE_GODOT_BIN = None


def session_godot_bin(env_override: "str | None") -> "str | None":
    """会话槽优先、回退外部环境变量（用户 shell 配置面）的取值 helper。

    ``env_override`` 传调用方已读到的外部环境值（保持读点在调用侧，
    便于注入测试）；两处均无时 None。"""
    if _ACTIVE_GODOT_BIN is not None:
        return _ACTIVE_GODOT_BIN
    return env_override


def merge_into_env(env: dict) -> dict:
    """把会话槽里的显式路径并入子进程环境字典（就地写 ``GQT_GODOT_BIN``）。

    历史通道靠入口层写 ``os.environ`` 让 ``dict(os.environ)`` 自然携带；
    写点清零后子进程不再天然继承，各派生点构造 env 后调用本函数补上。
    槽为空时零动作（子进程回退自身 PATH 语义）。"""
    if _ACTIVE_GODOT_BIN is not None:
        env["GQT_GODOT_BIN"] = _ACTIVE_GODOT_BIN
    return env


def use_godot_bin(value: "str | None"):
    """任务作用域装载/恢复上下文（worker 分片/任务入口专用）：进入装载
    payload 携带的槽快照、退出恢复调用前态——池复用 worker 不跨任务
    泄漏（镜像 run_switches.use_active_switches 的既有模式）。"""
    from contextlib import contextmanager

    @contextmanager
    def _ctx():
        saved = _ACTIVE_GODOT_BIN
        set_godot_bin(value)
        try:
            yield _ACTIVE_GODOT_BIN
        finally:
            set_godot_bin(saved)

    return _ctx()


def init_worker(value: "str | None") -> None:
    """ProcessPoolExecutor initializer 形参（模块级函数保证 spawn 下可
    pickle）：worker 进程启动时装载父层会话槽快照——槽值传递不依赖
    fork/spawn/forkserver 启动方式。"""
    global _ACTIVE_GODOT_BIN
    _ACTIVE_GODOT_BIN = value


def pool_initargs() -> tuple:
    """建池时的 initializer 实参快照（父进程取值）。"""
    return (get_godot_bin(),)
