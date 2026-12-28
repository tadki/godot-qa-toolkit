"""真机测试单源（SEE-1658 期A，§SPEC-004/017；SEE-1684 M4 原子化单点）。

引擎可用性探测、GUT addon 来源、真机子进程 env、引擎拉起
（`--headless --import`）与只读模板工厂的唯一构造点（lint S2 /
S6 / S7 的白名单模块）。真机组用例一律经本模块取真引擎与 GUT
来源；快车道未标记用例由 conftest 钉死 stub，不经过本模块。

约束（原子化 A1）：本模块不提供「引擎可用性 skip」——真机组
（`-m real_godot`）在无引擎机器上直接具名失败，不做静默跳过。
原子化（A2–A5，SEE-1684 §SPEC-016）：引擎拉起只经
`engine_import_project`（S5 单点豁免位）；`engine_subprocess_env`
缺省每次调用独立 HOME 根（不再共用）；只读模板经
`build_real_project_template` 建好并导入一次，每条用例以真拷贝
克隆（禁硬链接，A3）。
"""


from __future__ import annotations

import os
import shutil
import stat
import subprocess
import tempfile
import uuid
from pathlib import Path

STUB_VERSION_LINE = "4.6.2-stable.official.stub"


def real_godot_bin() -> "str | None":
    """真 Godot 二进制解析：GQT_GODOT_BIN 优先、其次 PATH。

    `--version` 输出含 "stub" 的假二进制（conftest 注入的快车道
    stub）不算真引擎——真机组探测唯一入口。SEE-1705 §SPEC-004⑤：
    拉起经统一层 `engine.run_godot`（G6 门开启时可对账）。"""
    cand = os.environ.get("GQT_GODOT_BIN") or shutil.which("godot")
    if not cand or not Path(cand).is_file():
        return None
    try:
        from godot_qa_toolkit.gutexec.engine import run_godot

        r = run_godot([str(cand), "--version"], timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if "stub" in (r.stdout or ""):
        return None
    return str(cand)


def require_real_godot() -> str:
    """真机组的显式前置：无真引擎时具名失败（不 skip，A1）。"""
    bin_ = real_godot_bin()
    if bin_ is None:
        raise RuntimeError(
            "real godot binary unavailable — 真机组需显式选择"
            "（pytest -m real_godot）且机器装有 Godot"
            "（GQT_GODOT_BIN 或 PATH）")
    return bin_


def gut_addon_src() -> "Path | None":
    """GUT addon 来源单源：GQT_FORMS_GUT_DIR 优先，其次
    ~/tools/KingOfLikes-Godot/addons/gut。不允许任何写死的
    本机盘符路径（S6）。"""
    cands = [os.environ.get("GQT_FORMS_GUT_DIR", "")]
    cmdln = os.environ.get("GQT_FORMS_GUT_CMDLN", "")
    if cmdln:
        cands.append(str(Path(cmdln).parent))
    cands.append(str(Path.home() / "tools" / "KingOfLikes-Godot"
                      / "addons" / "gut"))
    for cand in cands:
        p = Path(cand) if cand else None
        if p is not None and (p / "gut_cmdln.gd").is_file():
            return p
    return None


def require_gut_addon_src() -> Path:
    src = gut_addon_src()
    if src is None:
        raise RuntimeError(
            "real GUT addon unavailable — 设 GQT_FORMS_GUT_DIR 指向"
            "含 gut_cmdln.gd 的 GUT addon 目录")
    return src


def snapshot_gqt_env() -> dict:
    """GQT_* 环境键快照（SEE-1695 §SPEC-017 G5 探针同口径：仅 GQT_*
    前缀）——供逐用例还原，S7 单源出口（测试文件内禁止裸 os.environ
    整表操作）。"""
    return {k: v for k, v in os.environ.items() if k.startswith("GQT_")}


def restore_gqt_env(snapshot: dict) -> None:
    """还原 snapshot 里的 GQT_* 键，并清掉快照之后新增的 GQT_* 键
    （非 GQT_ 键不动——HOME/PATH 等进程级键不属于本契约）。"""
    for key in list(os.environ):
        if key.startswith("GQT_") and key not in snapshot:
            del os.environ[key]
    for key, value in snapshot.items():
        os.environ[key] = value


def set_gqt_env(keys: dict) -> None:
    """设置 GQT_* 键（S7 单源出口；与 snapshot_gqt_env/restore_gqt_env
    配对使用：设前 snapshot、撤时 restore）。"""
    for key, value in keys.items():
        os.environ[key] = value


def engine_subprocess_env(extra: "dict[str, str] | None" = None,
                          home_root: "str | Path | None" = None,
                          keep_gqt_switches: bool = False,
                          godot_bin: "str | None" = None) -> dict:
    """真机子进程 env 工厂（S7 单源）。

    - 剔除 GQT_* 进程内开关（防测试/产品泄漏进真引擎子进程），
      `keep_gqt_switches=True` 时保留；
    - HOME / XDG_* / TMPDIR 指向 `home_root`；缺省在系统临时目录下
      新建**本次调用独立**的根（原子化 A4/③：不再共用固定根，
      SEE-1684），调用方负责清理或声明保留；
    - `godot_bin` 非空时注入 GQT_GODOT_BIN；
    - `extra` 最后合并（调用方专用键）；
    - G6 门开关（GQT_G6_LEDGER）在场时显式放行（SEE-1705 §SPEC-004：
      子进程 CLI 的统一层拉起也要落账）——开关不在时 env 零变化。
    """
    env = {k: v for k, v in os.environ.items()
           if keep_gqt_switches or not k.startswith("GQT_")}
    if not keep_gqt_switches and os.environ.get("GQT_G6_LEDGER"):
        env["GQT_G6_LEDGER"] = os.environ["GQT_G6_LEDGER"]
    if not keep_gqt_switches and os.environ.get("GQT_PERF_BUDGET_DIR"):
        env["GQT_PERF_BUDGET_DIR"] = os.environ["GQT_PERF_BUDGET_DIR"]
    root = Path(home_root) if home_root else Path(
        os.environ.get("GQT_REALMACHINE_TMP", tempfile.gettempdir())
    ) / f"gqt-real-godot-home-{uuid.uuid4().hex[:12]}"
    (root / "home").mkdir(parents=True, exist_ok=True)
    (root / "xdg" / "data").mkdir(parents=True, exist_ok=True)
    (root / "xdg" / "config").mkdir(parents=True, exist_ok=True)
    (root / "xdg" / "cache").mkdir(parents=True, exist_ok=True)
    (root / "tmp").mkdir(parents=True, exist_ok=True)
    env["HOME"] = str(root / "home")
    env["XDG_DATA_HOME"] = str(root / "xdg" / "data")
    env["XDG_CONFIG_HOME"] = str(root / "xdg" / "config")
    env["XDG_CACHE_HOME"] = str(root / "xdg" / "cache")
    env["TMPDIR"] = str(root / "tmp")
    if godot_bin:
        env["GQT_GODOT_BIN"] = str(godot_bin)
    if extra:
        env.update(extra)
    return env


def run_engine(argv: "list[str]", *,
               godot_bin: "str | None" = None,
               env: "dict | None" = None,
               timeout: int = 300,
               cwd: "str | Path | None" = None):
    """真机引擎拉起唯一测试侧入口（SEE-1769 ①e-1，lint S5 单点豁免位）。

    任意形态的引擎子进程（`--import` 预热、`-s gut_cmdln.gd` GUT 面等）
    一律经本函数：env 缺省走 `engine_subprocess_env(godot_bin=…)`（每次
    调用独立 HOME / XDG / TMPDIR 根），拉起经统一层 `engine.run_godot`
    （G6 门开启时可对账，SEE-1705 §SPEC-004⑤）。`godot_bin` 同时注入
    进程 env 的 `GQT_GODOT_BIN`。返回 CompletedProcess（rc 语义由调用方
    决定）。"""
    if env is None:
        env = engine_subprocess_env(godot_bin=godot_bin)
    from godot_qa_toolkit.gutexec.engine import run_godot

    return run_godot(list(argv), timeout=timeout,
                     cwd=str(cwd) if cwd is not None else None, env=env)


def engine_import_project(project_root: "str | Path", *,
                          godot_bin: str,
                          env: "dict | None" = None,
                          timeout: int = 600,
                          cwd: "str | Path | None" = None):
    """`godot --headless --import --path <project>` 预热 uid/class 缓存
    （原子化 A5；经 `run_engine` 单点拉起）。

    `env` 缺省走 `engine_subprocess_env(godot_bin=…)`——每次调用
    独立 HOME / XDG / TMPDIR 根；传入 env 时必须已含隔离面。
    返回 CompletedProcess（rc 语义由调用方决定，与原各调用点一致）。"""
    return run_engine(
        [str(godot_bin), "--headless", "--import", "--path",
         str(project_root)],
        godot_bin=godot_bin, env=env, timeout=timeout, cwd=cwd)


def _freeze_tree(root: Path) -> None:
    """模板冻结：仅剥掉全部写位（保留读/执行与属主私有位结构）。

    产品运行目录（如 .qa-cache/gqt-canonical-backups-1000）要求 0o700
    私有——冻结 0o700→0o500、解冻 0o500|0o700=0o700 精确还原，若冻成
    固定 0o555/0o444 会在克隆上得到 0o755/0o644 而被产品拒收。"""
    for p in [root, *sorted(root.rglob("*"))]:
        p.chmod(p.stat().st_mode & ~0o222)


def _thaw_tree(root: Path) -> None:
    """解除冻结：目录补回属主 rwx、文件补回属主 rw，其余位不动。"""
    for p in [root, *sorted(root.rglob("*"))]:
        cur = p.stat().st_mode
        add = stat.S_IRWXU if p.is_dir() else (stat.S_IRUSR | stat.S_IWUSR)
        p.chmod(cur | add)


class RealProjectTemplate:
    """只读模板（预导入一次，含 .godot）。`clone` 一律真拷贝
    （shutil.copytree 按内容复制，无硬链接，A3），克隆恢复可写。"""

    def __init__(self, root: "str | Path", godot_bin: str):
        self.root = Path(root)
        self.godot_bin = str(godot_bin)
        _freeze_tree(self.root)

    def clone(self, dest: "str | Path") -> Path:
        dest = Path(dest)
        shutil.copytree(self.root, dest)
        _thaw_tree(dest)
        return dest

    def release(self) -> None:
        """解除模板冻结（会话收尾，允许临时目录清理）。"""
        _thaw_tree(self.root)


def build_real_project_template(project_root: "str | Path", *,
                                godot_bin: str,
                                env: "dict | None" = None,
                                timeout: int = 600,
                                cwd: "str | Path | None" = None,
                                ) -> RealProjectTemplate:
    """只读模板工厂（A2/S3 白名单机制的唯一实现）：调用方先在
    project_root 组装好项目文件（含 GUT addon 拷贝），本工厂引擎
    `--import` 一次后冻结只读。模板即导入态，克隆免再导入。"""
    engine_import_project(project_root, godot_bin=godot_bin, env=env,
                          timeout=timeout, cwd=cwd)
    return RealProjectTemplate(project_root, godot_bin)
