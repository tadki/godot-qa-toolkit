"""`gherkin compile` 四件产物的原子化落盘（§SPEC-002，A-BUG-05 修复）。

SEE-1665 tidy（§SPEC-007）：原子写簇自 `compile.py` 物理迁移（该文件已
贴 800 行红线，治理拆分不得扩大原文件），并按「机械拆分 + 等价抽取」
把 cc>15 的 `_write_products_atomically` 分解为四个 ≤10 的阶段函数——
语句顺序与错误语义逐条等价，对外只保留同名入口。"""

from __future__ import annotations

import os
from pathlib import Path


def _writable_dir_probe(d: Path) -> str | None:
    """目录可写性探测：真实创建+删除一个临时文件。返回具名错误或 None。
    写失败必须在触碰任何既有产物之前暴露（§SPEC-002 原子性）。"""
    import secrets as _secrets

    probe = d / f".gqt-wprobe-{os.getpid()}-{_secrets.token_hex(8)}"
    try:
        fd = os.open(probe, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        os.close(fd)
    except OSError as e:
        return (f"cannot write compile output ({type(e).__name__}: {e}) — "
                f"previous artifacts left untouched: {d}")
    try:
        probe.unlink()
    except OSError:
        pass
    return None


def _collect_product_dirs(root: Path,
                          products: "dict[str, str]") -> list[Path]:
    """产物去重父目录清单（保持首次出现顺序）。"""
    dirs: list[Path] = []
    for rel in products:
        d = (root / rel).parent
        if d not in dirs:
            dirs.append(d)
    return dirs


def _ensure_product_dirs_writable(dirs: "list[Path]") -> str | None:
    """逐目录建目录 + 可写性探测（任一失败 → 具名错误，零改动）。"""
    try:
        for d in dirs:
            d.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        return (f"cannot create compile output dirs "
                f"({type(e).__name__}: {e}) — previous artifacts left "
                f"untouched: {e}")
    for d in dirs:
        err = _writable_dir_probe(d)
        if err is not None:
            return err
    return None


def _snapshot_existing_products(
        root: Path, products: "dict[str, str]"
) -> "tuple[dict[str, bytes], str | None]":
    """落盘前逐字节快照（不可读 → 具名错误拒绝非原子覆写）。"""
    snapshots: dict[str, bytes] = {}
    for rel in products:
        p = root / rel
        if p.exists():
            try:
                snapshots[rel] = p.read_bytes()
            except OSError as e:
                return {}, (f"cannot read previous artifact {rel} "
                            f"({type(e).__name__}: {e}) — refusing to "
                            f"overwrite non-atomically")
    return snapshots, None


def _rollback_products(root: Path, snapshots: "dict[str, bytes]",
                       created_new: "list[str]") -> None:
    """按落盘前快照逐字节回滚，并删除本次新建的产物。"""
    for rel, data in snapshots.items():
        (root / rel).write_bytes(data)
    for rel in created_new:
        try:
            (root / rel).unlink()
        except OSError:
            pass


def _write_products_atomically(root: Path,
                               products: "dict[str, str]") -> str | None:
    """四件产物原子化落盘（§SPEC-002，A-BUG-05 修复）：先逐目录可写性
    探测（任一失败 → 具名错误，**零改动**），写经临时文件 + os.replace
    （半写状态不可见）；任一写失败按落盘前快照逐字节回滚。返回具名
    错误或 None。"""
    import secrets as _secrets

    dirs = _collect_product_dirs(root, products)
    err = _ensure_product_dirs_writable(dirs)
    if err is not None:
        return err
    snapshots, err = _snapshot_existing_products(root, products)
    if err is not None:
        return err
    created_new = [rel for rel in products if rel not in snapshots]
    pending_tmp: Path | None = None
    try:
        for rel, text in products.items():
            p = root / rel
            tmp = p.with_name(f".{p.name}.gqt-tmp-{os.getpid()}-"
                              f"{_secrets.token_hex(8)}")
            pending_tmp = tmp
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(text)
            os.replace(tmp, p)
            pending_tmp = None
    except OSError as e:
        # §SPEC-014②：失败产物自己的半写临时文件一并删除（与
        # measurement/backup.py::_atomic_write_via_dir_fd 同款），目录内
        # 零 `*.gqt-tmp-*` 残留。
        if pending_tmp is not None:
            try:
                pending_tmp.unlink()
            except OSError:
                pass
        _rollback_products(root, snapshots, created_new)
        return (f"compile write failed ({type(e).__name__}: {e}) — "
                f"previous artifacts restored byte-identically")
    return None
