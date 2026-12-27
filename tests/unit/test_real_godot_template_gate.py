"""SEE-1684 §SPEC-028 hardener：只读模板工厂与真机单源的快车道判定。

冻结/解冻的权限位语义（0o700→0o500 精确还原、仅剥写位）、克隆真拷贝
（无同 inode、恢复可写）、env 工厂每调用独立 HOME、引擎拉起单点的
argv 合同与工厂「导入一次后冻结」的判别面。全部纯文件系统/monkeypatch，
零引擎拉起（快车道）。
"""


from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest

import godot_qa_toolkit.gutexec.engine as gengine
from tests.support import real_godot as rg


def _make_project(root: Path) -> None:
    (root / "data").mkdir(parents=True)
    (root / "data" / "table.csv").write_text("k,v\n", encoding="utf-8")
    (root / "project.godot").write_text("config_version=5\n",
                                        encoding="utf-8")
    priv = root / ".qa-cache" / "gqt-canonical-backups-1000"
    priv.mkdir(parents=True)
    (priv / "ledger.json").write_text("{}", encoding="utf-8")
    os.chmod(root / "data", 0o755)
    os.chmod(root / "data" / "table.csv", 0o644)
    os.chmod(priv, 0o700)
    os.chmod(priv / "ledger.json", 0o600)


def _mode(p: Path) -> int:
    return stat.S_IMODE(p.stat().st_mode)


def test_freeze_strips_write_bits_and_thaw_restores_exact(tmp_path):
    """冻结仅剥写位（0o755→0o555、0o644→0o444、0o700→0o500、0o600→
    0o400，含模板根自身）；解冻按属主位补回（目录 rwx、文件 rw），
    私有目录 0o700 精确还原（产品拒收 0o755 的面）。"""
    proj = tmp_path / "proj"
    _make_project(proj)
    tpl = rg.RealProjectTemplate(proj, "/bin/godot")
    assert _mode(tpl.root) == 0o555
    assert _mode(proj / "data") == 0o555
    assert _mode(proj / "data" / "table.csv") == 0o444
    assert _mode(proj / ".qa-cache" / "gqt-canonical-backups-1000") == 0o500
    assert _mode(proj / ".qa-cache" / "gqt-canonical-backups-1000"
                 / "ledger.json") == 0o400
    tpl.release()
    assert _mode(tpl.root) == 0o755
    assert _mode(proj / "data" / "table.csv") == 0o644
    assert _mode(proj / ".qa-cache"
                 / "gqt-canonical-backups-1000") == 0o700
    assert _mode(proj / ".qa-cache" / "gqt-canonical-backups-1000"
                 / "ledger.json") == 0o600


def test_clone_is_real_copy_no_shared_inode_and_writable(tmp_path):
    """克隆 = 真拷贝：与模板无同 (dev,ino) 文件（禁硬链接，A3）；克隆
    恢复可写（能就地写文件）。"""
    proj = tmp_path / "proj"
    _make_project(proj)
    tpl = rg.RealProjectTemplate(proj, "/bin/godot")
    clone = tpl.clone(tmp_path / "clone")

    def _inos(root: Path) -> set:
        return {(p.stat().st_dev, p.stat().st_ino)
                for p in root.rglob("*") if p.is_file()}
    assert not (_inos(tpl.root) & _inos(clone)), "克隆与模板共享 inode"

    assert _mode(clone / "data") == 0o755
    assert _mode(clone / "data" / "table.csv") == 0o644
    (clone / "data" / "table.csv").write_text("k,v2\n", encoding="utf-8")
    assert (clone / "data" / "table.csv").read_text(
        encoding="utf-8") == "k,v2\n"
    # 模板本体不受克隆写入影响（G4 观察面的前提）
    assert (proj / "data" / "table.csv").read_text(
        encoding="utf-8") == "k,v\n"
    tpl.release()


def test_engine_subprocess_env_independent_root_and_strips_gqt(
        monkeypatch, tmp_path):
    """env 工厂：GQT_* 进程开关剥离（keep_gqt_switches=False）、每次调用
    独立 HOME 根、home_root 显式指定生效、godot_bin 注入、extra 合并。"""
    monkeypatch.setenv("GQT_SEE1684_UT", "1")
    monkeypatch.setenv("KEEP_ME", "yes")
    e1 = rg.engine_subprocess_env()
    e2 = rg.engine_subprocess_env()
    assert e1["HOME"] != e2["HOME"], "两次调用共用 HOME 根"
    assert "GQT_SEE1684_UT" not in e1
    assert e1["KEEP_ME"] == "yes"
    assert e1["XDG_DATA_HOME"].startswith(
        str(Path(e1["HOME"]).parent))
    e3 = rg.engine_subprocess_env(home_root=tmp_path)
    assert e3["HOME"].startswith(str(tmp_path))
    e4 = rg.engine_subprocess_env(godot_bin="/bin/godot",
                                  extra={"GQT_EXTRA": "x"})
    assert e4["GQT_GODOT_BIN"] == "/bin/godot"
    assert e4["GQT_EXTRA"] == "x"
    e5 = rg.engine_subprocess_env(keep_gqt_switches=True)
    assert e5["GQT_SEE1684_UT"] == "1"


def test_engine_import_project_argv_contract(monkeypatch):
    """引擎拉起单点 argv：真引擎 --headless --import --path 顺序固定，
    env 缺省走工厂（含 GQT_GODOT_BIN 注入与隔离 HOME）。
    SEE-1705 §SPEC-004⑤：拉起改经统一层 engine.run_godot，补丁点随之
    迁到 gengine.subprocess.run（check=False 由 run_godot 不传 check 的
    缺省语义保持）。"""
    seen = {}

    def _fake_run(argv, **kwargs):
        seen["argv"] = list(argv)
        seen["env"] = dict(kwargs.get("env") or {})
        seen["check"] = kwargs.get("check", False)
        return None

    monkeypatch.setattr(gengine.subprocess, "run", _fake_run)
    rg.engine_import_project("/p", godot_bin="/bin/godot")
    assert seen["argv"] == ["/bin/godot", "--headless", "--import",
                            "--path", "/p"]
    assert seen["env"]["GQT_GODOT_BIN"] == "/bin/godot"
    assert "GQT_SEE1684_MISSING" not in seen["env"]
    assert seen["check"] is False


def test_build_real_project_template_imports_once_then_freezes(
        monkeypatch, tmp_path):
    """模板工厂：先引擎导入一次、再冻结只读；工厂返回冻结态模板。"""
    calls = []

    def _fake_import(project_root, godot_bin, env=None, timeout=600,
                     cwd=None):
        calls.append(str(project_root))

    monkeypatch.setattr(rg, "engine_import_project", _fake_import)
    proj = tmp_path / "proj"
    _make_project(proj)
    tpl = rg.build_real_project_template(proj, godot_bin="/bin/godot")
    assert calls == [str(proj)], "工厂未先引擎导入一次"
    assert isinstance(tpl, rg.RealProjectTemplate)
    assert _mode(tpl.root) == 0o555
    tpl.release()


def _write_bin(path: Path, body: str) -> str:
    path.write_text(f"#!/bin/sh\ncat <<'EOF'\n{body}EOF\n",
                    encoding="utf-8")
    path.chmod(0o755)
    return str(path)


def test_real_godot_bin_rejects_stub_and_resolves_env_first(
        monkeypatch, tmp_path):
    """真引擎探测：--version 输出含 stub 的假二进制不算真引擎（快车道
    stub 钉死面）；GQT_GODOT_BIN 优先于 PATH；不存在路径 → None。"""
    stub = _write_bin(tmp_path / "godot-stub",
                      "4.6.2-stable.official.stub\n")
    real = _write_bin(tmp_path / "godot", "4.7.0-stable\n")
    monkeypatch.setenv("GQT_GODOT_BIN", stub)
    assert rg.real_godot_bin() is None
    monkeypatch.setenv("GQT_GODOT_BIN", real)
    assert rg.real_godot_bin() == real
    monkeypatch.setenv("GQT_GODOT_BIN", str(tmp_path / "nope"))
    assert rg.real_godot_bin() is None
    monkeypatch.delenv("GQT_GODOT_BIN")
    monkeypatch.setenv("PATH", str(tmp_path))
    assert rg.real_godot_bin() == real


def test_require_real_godot_named_failure_when_unavailable(monkeypatch):
    """A1：无真引擎时具名失败（不 skip）。"""
    monkeypatch.delenv("GQT_GODOT_BIN", raising=False)
    monkeypatch.setenv("PATH", "/nonexistent-see1684-ut")
    with pytest.raises(RuntimeError) as exc:
        rg.require_real_godot()
    assert "real godot binary unavailable" in str(exc.value)


def test_gut_addon_src_requires_gut_cmdln(monkeypatch, tmp_path):
    """GUT 来源单源：GQT_FORMS_GUT_DIR 优先，且必须含 gut_cmdln.gd。"""
    empty = tmp_path / "empty-addon"
    empty.mkdir()
    good = tmp_path / "good-addon"
    good.mkdir()
    (good / "gut_cmdln.gd").write_text("#extends SceneTree\n",
                                       encoding="utf-8")
    monkeypatch.setenv("GQT_FORMS_GUT_DIR", str(empty))
    assert rg.gut_addon_src() is None
    with pytest.raises(RuntimeError) as exc:
        rg.require_gut_addon_src()
    assert "real GUT addon unavailable" in str(exc.value)
    monkeypatch.setenv("GQT_FORMS_GUT_DIR", str(good))
    assert rg.gut_addon_src() == good
