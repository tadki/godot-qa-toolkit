"""SEE-1594 BTIDY（零行为拆分）：measurement 编排支撑——错误类型、
路径/键工具与 §SPEC-070/071 备份恢复走廊。自 orchestrator.py 原行段物理
迁移；`_recover_stale_backups` 按「记录校验 / 恢复计划 / 原子应用」分解
为三个 ≤50 行阶段函数，逻辑逐语句等价。"""

from __future__ import annotations

import hashlib
from contextlib import contextmanager
import json
import os
import shutil
import sys
from pathlib import Path

# SEE-1665：插桩探针在源码文本中的唯一标识——残留检测的判定串。
# 单源在 coverage/probe.PROBE_PREFIX（生成器侧中立叶），本模块只 import。
from godot_qa_toolkit.coverage.probe import PROBE_PREFIX as PROBE_RESIDUE_MARK


# MeasurementError/GutTimeoutError 唯一定义在 measurement/errors.py
# （P1b 归位）；本模块 re-export 供历史测试缝兼容，新消费方直取 errors。
from godot_qa_toolkit.measurement.errors import GutTimeoutError, MeasurementError


def file_key8(relpath: str) -> str:
    return hashlib.sha1(relpath.encode("utf-8")).hexdigest()[:8]


_PROBE_LOCK_DEPTH: "dict[tuple[str, int], int]" = {}


@contextmanager
def probe_rw_lock(project_root: "str | Path"):
    """C3-R14/R15（§SPEC-032③）插桩改写/恢复的项目级互斥：`<root>/
    .qa-cache/probe-rw.lock` 上的 **flock**（与 `_refresh_lock` 同一套
    语义）：无限等待（KOL 全量建图 190–250s 必须等得住，R14 的 120s
    超时无锁继续会把写坏源文件的路径重新打开——退回项 1）、持有进程
    死亡自动释放、按（锁路径, 线程 id）可重入（增量腿嵌套
    run_measurement 取同一把锁）。fcntl 缺失平台与锁文件不可落盘形态
    按既有口径具名披露（"要么等，要么具名失败"，不有无锁分支）。"""
    import threading as _threading

    try:
        import fcntl as _fcntl
    except ImportError:
        # C3-R16（退回项 3）：原生 Windows 等无 fcntl 平台——具名披露
        # （与 `_refresh_lock` 既有口径一致；此前的裸 import 在插桩前
        # 直接 ModuleNotFoundError，注释承诺的披露走不到）。
        print("probe-rw lock: fcntl unavailable on this platform — "
              "proceeding WITHOUT mutual exclusion", file=sys.stderr)
        yield
        return

    root = Path(project_root)
    lock_dir = root / ".qa-cache"
    lock_path = lock_dir / "probe-rw.lock"
    key = (str(lock_path.resolve()), _threading.get_ident())
    if _PROBE_LOCK_DEPTH.get(key, 0) > 0:
        _PROBE_LOCK_DEPTH[key] += 1
        try:
            yield
        finally:
            _PROBE_LOCK_DEPTH[key] -= 1
        return
    try:
        lock_dir.mkdir(parents=True, exist_ok=True)
        lf = open(lock_path, "a+")
    except OSError as e:
        raise MeasurementError(
            f"probe-rw lock cannot be created at {lock_path} — refusing "
            f"to instrument without mutual exclusion: {e}") from e
    try:
        _fcntl.flock(lf.fileno(), _fcntl.LOCK_EX)
    except OSError as e:
        lf.close()
        raise MeasurementError(
            f"probe-rw lock could not be acquired at {lock_path}: {e}")
    _PROBE_LOCK_DEPTH[key] = 1
    try:
        yield
    finally:
        _PROBE_LOCK_DEPTH[key] = 0
        try:
            _fcntl.flock(lf.fileno(), _fcntl.LOCK_UN)
        finally:
            lf.close()


def _rel_within_root(abs_path: str, root: Path) -> str:
    """§SPEC-070 FR-3：目标不在 project root 内 → MeasurementError
    fail-loud（裸 ValueError 会在 CLI 泄漏 traceback）。"""
    try:
        return str(Path(abs_path).relative_to(root))
    except ValueError as e:
        raise MeasurementError(
            f"target outside project root: {abs_path} (root={root})") from e


def batch_sink_name(run_uuid: str, relpath: str) -> str:
    return f"qa-coverage-hits-{run_uuid}-{file_key8(relpath)}.txt"


def _backup_base(project_root: "str | Path") -> Path:
    """§SPEC-070 FR-1/R26：备份根必须进程/用户私有——共享备份根可被任意
    本地用户预置/篡改 started.json（恢复信任边界）。per-uid 私有
    目录 + lstat（不跟随 symlink）+ O_NOFOLLOW dirfd 验证消除
    mkdir/lstat 竞争窗口；无 uid 的非 POSIX 平台显式 fail-loud，不做
    不安全回退。任一校验失败即 MeasurementError。

    SEE-1665：落点自 `tempfile.gettempdir()` 迁至
    `<project_root>/.qa-cache/gqt-canonical-backups-<uid>/`——恢复记录
    必须被后续任意环境（不同 TMPDIR / HOME / XDG）的调用发现，只有
    随项目树走的位置能满足；`.qa-cache` 是 gqt 既有写入面（probe-rw
    锁与地图同族）。私有性/防 symlink 校验逐条保留，另增两条：`.qa-cache`
    本身不得是 symlink、备份根 resolve 后不得逃出项目根（`.qa-cache`
    被换成指向树外的链接时拒绝，而非写进树外位置）。攻击面相对 /tmp
    共享根严格收窄：预置记录需要项目树写权限——而能写项目树者本就能
    直接改被测源码，不存在新增越权。"""
    import stat as _stat

    getuid = getattr(os, "getuid", None)
    if getuid is None:
        raise MeasurementError(
            "private backup root requires a POSIX uid; non-POSIX "
            "platforms are unsupported (fail-loud, no unsafe fallback)")
    uid = getuid()
    root = Path(project_root)
    cache = root / ".qa-cache"
    if cache.exists():
        cache_st = cache.lstat()  # symlink 呈现 S_ISLNK，不跟随
        if _stat.S_ISLNK(cache_st.st_mode) or not _stat.S_ISDIR(
                cache_st.st_mode):
            raise MeasurementError(
                f".qa-cache is not a private directory: {cache}")
    base = cache / f"gqt-canonical-backups-{uid}"
    if not base.exists():
        try:
            base.mkdir(parents=True, mode=0o700)
        except FileExistsError:
            pass
    st = base.lstat()  # symlink 呈现 S_ISLNK，不跟随
    if _stat.S_ISLNK(st.st_mode) or not _stat.S_ISDIR(st.st_mode):
        raise MeasurementError(
            f"backup root is not a private directory: {base}")
    if st.st_uid != uid or st.st_mode & 0o077:
        raise MeasurementError(
            f"backup root is not private: {base} "
            f"(uid={st.st_uid}, mode={oct(st.st_mode & 0o777)})")
    try:
        resolved = base.resolve()
        resolved.relative_to(root.resolve())
    except (OSError, RuntimeError, ValueError) as e:
        raise MeasurementError(
            f"backup root escapes the project root: {base}: {e}")
    try:
        dir_fd = os.open(base, os.O_RDONLY | os.O_NOFOLLOW
                         | os.O_DIRECTORY)
    except OSError as e:
        raise MeasurementError(
            f"backup root failed O_NOFOLLOW directory check: {base}: {e}")
    os.close(dir_fd)
    return base


def _contained_restore_target(path_str, root: Path) -> Path | None:
    """§SPEC-070 FR-1：恢复目标须解析后位于 project root 内且叶子非
    symlink——否则返回 None（该记录整体跳过，不写不删）。本检查是快速
    预过滤；实际写入经 §SPEC-071 H2 的 pinned-dirfd 逐组件走廊重新验证。"""
    p = Path(path_str)
    if p.is_symlink():
        return None
    try:
        resolved = p.resolve()
        resolved.relative_to(root)
    except (OSError, ValueError):
        return None
    return resolved


def _open_pinned_parent(root_fd: int, root: Path,
                        resolved: Path) -> int:
    """§SPEC-071 H2：从已 pin 的 project root dirfd 出发，对
    resolved.parent 的每个组件以 O_NOFOLLOW|O_DIRECTORY 逐级打开——
    containment 检查与写入之间不存在按 pathname 重新解析的窗口：
    containment 后任一组件被换成 root 外 symlink，open 即 ELOOP 失败
    （记录跳过、root 外零改动）；打开完成后 dirfd 钉住原 inode，后续
    竞争换名不影响写入落点。"""
    rel = resolved.relative_to(root)
    cur = os.dup(root_fd)
    try:
        for comp in rel.parts[:-1]:
            nxt = os.open(comp, os.O_RDONLY | os.O_NOFOLLOW
                          | os.O_DIRECTORY, dir_fd=cur)
            os.close(cur)
            cur = nxt
        return cur
    except BaseException:
        os.close(cur)
        raise


def _atomic_write_via_dir_fd(parent_fd: int, name: str, text: str) -> None:
    """§SPEC-070/071：恢复写入原子化——经 pinned parent dirfd 以
    O_CREAT|O_EXCL|O_NOFOLLOW（0600、不可预测随机后缀）创建临时文件并
    os.replace（同 dirfd）：临时名不可抢注、不跟随 symlink、无 pathname
    重解析窗口、崩溃/并发下半写状态不可见。"""
    import secrets

    tmp = f".{name}.gqt-tmp-{os.getpid()}-{secrets.token_hex(8)}"
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL
                     | os.O_NOFOLLOW, 0o600, dir_fd=parent_fd)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, name, src_dir_fd=parent_fd, dst_dir_fd=parent_fd)
    except BaseException:
        try:
            os.unlink(tmp, dir_fd=parent_fd)
        except OSError:
            pass
        raise


def _trusted_backup_record(d: Path, uid: int | None,
                           project_root: Path) -> dict | None:
    """§SPEC-071 L1：marker schema 全字段类型校验 + 私有性校验——不可信
    记录返回 None（不写不删、不抛裸异常），坏 marker 不阻塞后续恢复。"""
    marker = d / "started.json"
    if not marker.is_file() or d.is_symlink():
        return None
    try:
        d_st = d.stat()
        m_st = marker.stat()
    except OSError:
        return None
    if uid is not None and (d_st.st_uid != uid
                            or m_st.st_uid != uid):
        return None
    if d_st.st_mode & 0o022:  # 目录开放组/他者写位 → 不可信
        return None
    try:
        record = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(record, dict):
        return None
    if record.get("project_root") != str(project_root):
        return None
    files = record.get("files")
    if not isinstance(files, dict) or not all(
            isinstance(k, str) and isinstance(v, str)
            for k, v in files.items()):
        return None
    created = record.get("created", [])
    if not isinstance(created, list) or not all(
            isinstance(x, str) for x in created):
        return None
    pg = record.get("project_godot")
    if pg is not None and not isinstance(pg, str):
        return None
    return {"files": files, "created": created, "pg": pg}


def _prepare_restore_plan(root_fd: int, root_resolved: Path,
                          record: dict):
    """预过滤（快速拒绝越界/symlink 叶子）+ 全量 parent fd 预开（任一
    组件 walk 失败 → 整记录跳过，零写入并关闭已开 fd）。"""
    files = record["files"]
    created = record["created"]
    pg = record["pg"]
    plan: list[tuple[int, str, str]] = []
    opened: list[int] = []
    trusted = True
    try:
        for src, original in files.items():
            target = _contained_restore_target(src, root_resolved)
            if target is None:
                trusted = False
                break
            pfd = _open_pinned_parent(root_fd, root_resolved,
                                      target)
            opened.append(pfd)
            plan.append((pfd, target.name, original))
        if trusted:
            pg_fd = None
            if pg is not None:
                pg_fd = os.dup(root_fd)
                opened.append(pg_fd)
            created_fds: list[tuple[int, str]] = []
            for c in created:
                target = _contained_restore_target(c, root_resolved)
                if target is None:
                    trusted = False
                    break
                cfd = _open_pinned_parent(root_fd, root_resolved,
                                          target)
                opened.append(cfd)
                created_fds.append((cfd, target.name))
            if not trusted:
                raise OSError("untrusted created target")
    except OSError:
        trusted = False
    if not trusted:
        for fd in opened:
            try:
                os.close(fd)
            except OSError:
                pass
        return None
    return plan, created_fds, pg_fd, opened


def _apply_restore(plan: list[tuple[int, str, str]],
                   created_fds: list[tuple[int, str]],
                   pg_fd: int | None, pg: str | None,
                   opened: list[int]) -> bool:
    """全部 parent fd 就位后才开始写（all-or-nothing）；无论成败都关闭
    全部 fd。返回是否全部成功（失败时调用方跳过删除/计数）。"""
    trusted = True
    try:
        if pg_fd is not None:
            _atomic_write_via_dir_fd(pg_fd, "project.godot", pg)
        for pfd, name, original in plan:
            _atomic_write_via_dir_fd(pfd, name, original)
        for cfd, name in created_fds:
            try:
                os.unlink(name, dir_fd=cfd)
            except FileNotFoundError:
                pass
    except OSError:
        trusted = False
    finally:
        for fd in opened:
            try:
                os.close(fd)
            except OSError:
                pass
    return trusted


def _recover_stale_backups(project_root: Path) -> int:
    """崩溃恢复：回收本项目的陈旧备份目录（恢复原文、删除备份）。

    §SPEC-070 FR-1：恢复不信任共享目录内容——备份根/目录/marker 须当前
    用户私有（POSIX ownership + 目录无组/他者写位 + 拒绝 symlink）。
    §SPEC-071 H2：写入经 pinned-root 逐组件 O_NOFOLLOW dirfd 走廊，
    containment 检查与写入之间无按 pathname 重新解析窗口，确定性竞态
    注入下 root 外零改动。"""
    restored = 0
    uid = os.getuid() if hasattr(os, "getuid") else None
    base = _backup_base(project_root)
    root_resolved = project_root.resolve()
    try:
        root_fd = os.open(root_resolved, os.O_RDONLY | os.O_NOFOLLOW
                          | os.O_DIRECTORY)
    except OSError:
        return 0
    try:
        for d in sorted(base.iterdir()):
            record = _trusted_backup_record(d, uid, project_root)
            if record is None:
                continue
            prepared = _prepare_restore_plan(root_fd, root_resolved,
                                             record)
            if prepared is None:
                continue
            plan, created_fds, pg_fd, opened = prepared
            if not _apply_restore(plan, created_fds, pg_fd,
                                  record["pg"], opened):
                continue
            shutil.rmtree(d, ignore_errors=True)
            restored += 1
    finally:
        os.close(root_fd)
    return restored


# SEE-1665：插桩探针在源码文本中的唯一标识——残留检测的判定串
# （定义单源见文件头 import）。


def _residue_candidate_path(root: Path, entry) -> Path | None:
    """候选条目归一：绝对路径原样；`res://` 前缀剥除后锚定项目根；相对
    路径按项目根拼接。不存在的条目返回 None（由钩子存在性检查另行覆盖）。"""
    s = str(entry)
    if s.startswith("res://"):
        s = s[len("res://"):]
    p = Path(s)
    if not p.is_absolute():
        p = root / p
    return p


def _residue_candidate_files(root: Path, candidates) -> "set[Path]":
    """候选展开（只读）：目录按 `*.gd` 递归（量级 = 项目生产面，纯顺序
    读，秒级以内）、文件路径（绝对 / 相对 / res:// 形态）直接收录；
    不可解析候选跳过。"""
    import glob as _glob

    seen_files: "set[Path]" = set()
    for entry in candidates:
        p = _residue_candidate_path(root, entry)
        if p is None:
            continue
        if p.is_dir():
            for gd in sorted(_glob.glob(str(p / "**" / "*.gd"),
                                        recursive=True)):
                gf = Path(gd)
                if gf not in seen_files:
                    seen_files.add(gf)
        elif p.suffix == ".gd" and p.is_file():
            if p not in seen_files:
                seen_files.add(p)
    return seen_files


def _probe_mark_findings(root_resolved: Path,
                         seen_files: "set[Path]") -> "list[str]":
    """探针标识命中清单（项目根相对展示，解析不出根内相对路径时原样）。"""
    findings: "list[str]" = []
    for gf in seen_files:
        try:
            text = gf.read_bytes().decode("utf-8", errors="replace")
        except OSError:
            continue
        if PROBE_RESIDUE_MARK in text:
            try:
                shown = str(gf.resolve().relative_to(root_resolved))
            except ValueError:
                shown = str(gf)
            findings.append(shown)
    return findings


def _hook_and_pg_findings(root: Path, hook_relpaths: "tuple[str, ...]",
                          pg_text: str | None) -> "list[str]":
    """钩子文件在场与 project.godot flusher autoload 残留清单。"""
    findings: "list[str]" = []
    for rel in hook_relpaths:
        if (root / rel).exists():
            findings.append(f"{rel} (leftover instrumentation hook)")
    if pg_text is not None and "addons/gqt_cov_flusher.gd" in pg_text:
        findings.append("project.godot (leftover flusher autoload)")
    return findings


def detect_probe_residue(root: Path, candidates,
                         *, hook_relpaths: "tuple[str, ...]" = (),
                         pg_text: str | None = None) -> "list[str]":
    """插桩残留扫描（只读，零写入）：探针标识命中或根树钩子在场即为
    残留。返回人类可读的受影响项列表（项目根相对路径 + 形态标注）；
    干净树返回空表。

    候选条目为文件路径（绝对 / 相对 / res:// 形态）或目录——目录按
    `*.gd` 递归展开（量级 = 项目生产面，纯顺序读，秒级以内）。此扫描
    在构建插桩面之前执行（有界结论的结构面），不得依赖任何重活。"""
    root_resolved = root.resolve()
    findings = _probe_mark_findings(
        root_resolved, _residue_candidate_files(root, candidates))
    findings.extend(_hook_and_pg_findings(root, hook_relpaths, pg_text))
    return findings


def _raise_residue(findings: "list[str]", recovered) -> None:
    listing = "\n".join(f"  - {f}" for f in findings)
    rec_note = (f"startup recovery restored {recovered} stale backup "
                f"record(s)" if recovered is not None
                else "startup recovery state unknown")
    raise MeasurementError(
        "instrumentation residue detected in the project tree — refusing "
        "to instrument on top of it (a previous run was likely killed "
        "mid-instrumentation). "
        f"{rec_note}. No trusted backup could restore the files below; "
        "restore them manually (e.g. `git checkout -- <file>`), then "
        f"retry:\n{listing}")


def require_no_probe_residue(root: Path, candidates,
                             *, hook_relpaths: "tuple[str, ...]" = (),
                             pg_text: str | None = None,
                             recovered: int | None = None) -> None:
    """残留守卫：干净则放行；有残留即具名 MeasurementError，列出受影响
    文件与启动恢复计数——绝不带残留继续插桩（关键决策 · 中断恢复）。
    `recovered` 如实出现在错误说明中（恢复记录找到几份就写几份）。"""
    findings = detect_probe_residue(root, candidates,
                                    hook_relpaths=hook_relpaths,
                                    pg_text=pg_text)
    if findings:
        _raise_residue(findings, recovered)


def _face_cache_path(root_resolved: Path) -> Path:
    return root_resolved / ".qa-cache" / "gqt-face-scan-cache.json"


def _scan_files_with_cache(root_resolved: Path,
                           seen_files: "set[Path]") -> "list[str]":
    """逐文件残留扫描的 mtime_ns+size 键控缓存（SEE-1825 实现批 C）：
    命中缓存的文件跳过重读；键变（外部改动、本方插桩写入）即重扫；
    发现残留的文件不写入缓存；文件面全部干净才原子写缓存。缓存缺失
    或损坏视为全量重扫；中断（未写缓存）后同样全量重扫——异常中断与
    外部改动均不得漏检。"""
    cache_path = _face_cache_path(root_resolved)
    cache = {}
    try:
        loaded = json.loads(cache_path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            cache = loaded
    except (OSError, ValueError):
        cache = {}
    findings: "list[str]" = []
    fresh: dict = {}
    for gf in sorted(seen_files):
        try:
            st = gf.stat()
            try:
                key = str(gf.resolve().relative_to(root_resolved))
            except ValueError:
                key = str(gf)
        except OSError:
            continue
        ent = cache.get(key)
        if (isinstance(ent, list) and len(ent) == 2
                and ent[0] == st.st_mtime_ns and ent[1] == st.st_size):
            fresh[key] = ent
            continue
        try:
            text = gf.read_bytes().decode("utf-8", errors="replace")
        except OSError:
            continue
        if PROBE_RESIDUE_MARK in text:
            findings.append(key)
        else:
            fresh[key] = [st.st_mtime_ns, st.st_size]
    if not findings:
        _atomic_write_json(cache_path, fresh)
    return findings


def _atomic_write_json(path: Path, payload) -> None:
    import tempfile

    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent),
                               prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, sort_keys=True)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def require_clean_stage_face(root: Path, *, recovered: int, rewrite_face,
                             hook_relpaths: "tuple[str, ...]",
                             pg_text_fn=None) -> None:
    """「恢复 → 残留守卫」前导的单一入口（SEE-1665 §SPEC-012① 收敛）：
    扫描面 = 项目生产面（`gd_universe`）∪ 本次改写面，残留即具名拒绝
    （语义同 `require_no_probe_residue`）。

    恢复由各入口先在自己模块命名空间调用 `_recover_stale_backups` 并把
    计数传入（保持既有测试的 patch 面零变化）；`pg_text_fn` 延迟求值
    （diagnose 腿 2 的 project.godot 读取——保持既有求值顺序：生产面
    枚举之后、守卫判定之前才读，其余入口不读）。
    SEE-1825 实现批 C／§SPEC-076①（D-021）：洁净面缓存**默认关闭**——
    ``GQT_FACE_CACHE`` 未设置时走原逐文件全量扫描（KOL 规模计时结论：
    缓存开启后再次 2.97s 不优于首次 2.68s，无实质收益，默认启用只增
    写入副作用）；显式 ``GQT_FACE_CACHE=1`` 才启用 mtime_ns+size 键控
    缓存（`_scan_files_with_cache`，发现残留不缓存、全净才原子写），
    其余取值（含 ``=0``）同走原路径。"""
    from godot_qa_toolkit.measurement.classify import gd_universe

    candidates = [*gd_universe(root), *rewrite_face]
    pg_text = pg_text_fn() if pg_text_fn is not None else None
    if os.environ.get("GQT_FACE_CACHE") != "1":
        require_no_probe_residue(root, candidates,
                                 hook_relpaths=tuple(hook_relpaths),
                                 pg_text=pg_text, recovered=recovered)
        return
    root_resolved = root.resolve()
    seen = _residue_candidate_files(root_resolved, candidates)
    findings = _scan_files_with_cache(root_resolved, seen)
    findings.extend(_hook_and_pg_findings(root_resolved, tuple(hook_relpaths),
                                          pg_text))
    if findings:
        _raise_residue(findings, recovered)
