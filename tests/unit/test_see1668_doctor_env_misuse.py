"""SEE-1668 §SPEC-002（A-BUG-10）：doctor 对 `GQT_TOOLKIT_ROOT` 两类误用具名。

- 指向存在但非 gqt 检出的目录：具名新 status（exit 2 不变），不取该目录
  的 gitlink_head，不指引重装——真实原因是环境变量指错目录。
- 指向不存在的路径：exit 0 与 skipped 不变，reason 具名环境变量与路径。
- 两种情况都不静默回退到 cwd 向上探测；其它形态（ok / ok_multi_checkout /
  mismatch / not_installed / skipped）不变。

自包含：快车道（stub pip / monkeypatch editable），无真机依赖。
"""

import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from godot_qa_toolkit import doctor
from godot_qa_toolkit.doctor import check_install, locate_toolkit_root

REPO = Path(__file__).parent.parent.parent


def _make_gqt_checkout(path: Path) -> Path:
    """gqt 形态夹具：pyproject.toml + src/godot_qa_toolkit/。"""
    path.mkdir(parents=True)
    (path / "pyproject.toml").write_text("[project]\n")
    (path / "src" / "godot_qa_toolkit").mkdir(parents=True)
    (path / "src" / "godot_qa_toolkit" / "__init__.py").write_text("")
    return path


class TestEnvRootNotGqtCheckout:
    def test_env_to_non_gqt_dir_is_named_not_mismatch(self, tmp_path,
                                                      monkeypatch):
        """A-196：环境变量指向存在但非 gqt 检出的目录 → 具名新 status，
        不再报 mismatch。"""
        wrong_dir = tmp_path / "a-godot-project"
        wrong_dir.mkdir()
        monkeypatch.setenv("GQT_TOOLKIT_ROOT", str(wrong_dir))
        monkeypatch.setattr(doctor, "resolve_editable_location",
                            lambda: str(tmp_path / "gqt-checkout"))
        ok, detail = check_install(cwd=tmp_path / "anywhere")
        assert ok is False
        assert detail["status"] == "toolkit_root_not_gqt_checkout"
        assert detail["toolkit_root"] == str(wrong_dir)
        # 原因文本指向环境变量本身，不再指引重装
        assert "GQT_TOOLKIT_ROOT" in detail["reason"]
        assert "install.sh" not in detail.get("fix_hint", "")
        assert "GQT_TOOLKIT_ROOT" in detail.get("fix_hint", "")

    def test_no_gitlink_head_taken_from_wrong_dir(self, tmp_path, monkeypatch):
        """不从指错目录取 gitlink_head（A-196 缺陷面：拿那个仓的 HEAD）。"""
        wrong_dir = tmp_path / "kol-copy"
        wrong_dir.mkdir()
        monkeypatch.setenv("GQT_TOOLKIT_ROOT", str(wrong_dir))
        monkeypatch.setattr(doctor, "resolve_editable_location",
                            lambda: str(tmp_path / "gqt"))
        git_calls = []

        def spy_gitlink(root):
            git_calls.append(str(root))
            return "deadbeef"

        monkeypatch.setattr(doctor, "_gitlink_head", spy_gitlink)
        ok, detail = check_install(cwd=tmp_path)
        assert ok is False
        assert detail["status"] == "toolkit_root_not_gqt_checkout"
        assert git_calls == []  # 没有任何 gitlink_head 读取
        assert "gitlink_head" not in detail

    def test_new_status_exits_2_via_cmd_doctor(self, tmp_path, monkeypatch,
                                               capsys):
        """exit 2 不变：新 status 走既有 mismatch 档退出码映射；收尾行按
        状态说出真实原因（LP-2），不再自称 install mismatch。"""
        wrong_dir = tmp_path / "not-a-checkout"
        wrong_dir.mkdir()
        monkeypatch.setenv("GQT_TOOLKIT_ROOT", str(wrong_dir))
        monkeypatch.setattr(doctor, "resolve_editable_location",
                            lambda: str(tmp_path / "gqt"))
        ok, detail = check_install(cwd=tmp_path)
        assert ok is False
        # cmd_doctor 的映射契约：ok=False → exit 2
        assert doctor.cmd_doctor(None) == 2
        captured = capsys.readouterr()
        assert "not a gqt checkout (toolkit_root_not_gqt_checkout)" \
            in captured.err
        assert "install mismatch" not in captured.err


class TestEnvRootMissingPath:
    def test_env_to_missing_path_skipped_with_named_reason(self, tmp_path,
                                                           monkeypatch):
        """A-193：环境变量指向不存在的路径 → exit 0/skipped 不变，
        reason 具名环境变量与它指向的路径。"""
        missing = tmp_path / "no-such-checkout-xyz"
        monkeypatch.setenv("GQT_TOOLKIT_ROOT", str(missing))
        monkeypatch.setattr(doctor, "resolve_editable_location",
                            lambda: str(tmp_path))
        ok, detail = check_install(cwd=tmp_path)
        assert ok is True
        assert detail["status"] == "skipped"
        assert "GQT_TOOLKIT_ROOT" in detail["reason"]
        assert str(missing) in detail["reason"]

    def test_missing_env_path_does_not_silently_fall_back_to_walkup(
            self, tmp_path, monkeypatch):
        """不静默回退：cwd 即使在 gqt 检出内，环境变量指错路径也不改用
        walk-up 结果。"""
        checkout = _make_gqt_checkout(tmp_path / "gqt-checkout")
        missing = tmp_path / "gone"
        monkeypatch.setenv("GQT_TOOLKIT_ROOT", str(missing))
        monkeypatch.setattr(doctor, "resolve_editable_location",
                            lambda: str(checkout))
        ok, detail = check_install(cwd=checkout)
        assert ok is True
        assert detail["status"] == "skipped"
        assert "GQT_TOOLKIT_ROOT" in detail["reason"]
        assert detail["status"] != "ok"  # 没有 walk-up 到 checkout 成 ok


class TestOtherFormsUnchanged:
    def test_env_to_gqt_checkout_still_compares(self, tmp_path, monkeypatch):
        """环境变量指向合法 gqt 检出：比对形态与修复前一致（ok）。"""
        checkout = _make_gqt_checkout(tmp_path / "gqt-checkout")
        monkeypatch.setenv("GQT_TOOLKIT_ROOT", str(checkout))
        monkeypatch.setattr(doctor, "resolve_editable_location",
                            lambda: str(checkout))
        monkeypatch.setattr(doctor, "_gitlink_head", lambda r: "abc123")
        ok, detail = check_install(cwd=tmp_path)
        assert ok is True
        assert detail["status"] == "ok"
        assert detail["toolkit_root"] == str(checkout)

    def test_walkup_without_env_unchanged(self, tmp_path, monkeypatch):
        """不设环境变量：walk-up 行为与修复前一致（.dev/qa-toolkit 照旧
        被当作工具树比对）。"""
        root = tmp_path / "wt" / "KingOfLikes-Godot" / ".dev" / "qa-toolkit"
        root.mkdir(parents=True)
        monkeypatch.delenv("GQT_TOOLKIT_ROOT", raising=False)
        monkeypatch.setattr(doctor, "resolve_editable_location", lambda: None)
        ok, detail = check_install(cwd=root / "src")
        assert ok is False
        assert detail["status"] == "not_installed"

    def test_env_to_existing_file_still_skipped(self, tmp_path, monkeypatch):
        """环境变量指向普通文件：仍降级 skipped（既有用例语义保持）；
        reason 覆盖「非目录」形态（CR-5：不得把存在的文件说成不存在）。"""
        env_file = tmp_path / "a-file"
        env_file.write_text("x")
        monkeypatch.setenv("GQT_TOOLKIT_ROOT", str(env_file))
        monkeypatch.setattr(doctor, "resolve_editable_location",
                            lambda: str(tmp_path))
        ok, detail = check_install(cwd=tmp_path)
        assert ok is True
        assert detail["status"] == "skipped"
        assert "non-existent path or a non-directory" in detail["reason"]
        assert str(env_file) in detail["reason"]


class TestCliEndToEnd:
    def test_cli_doctor_named_status_on_wrong_env_root(self, tmp_path):
        """CLI 端到端：环境变量指错目录 → exit 2 + stderr JSON 具名新值。"""
        wrong_dir = tmp_path / "a-godot-project"
        wrong_dir.mkdir()
        env = {k: v for k, v in os.environ.items()
               if k != "GQT_TOOLKIT_ROOT"}
        env["GQT_TOOLKIT_ROOT"] = str(wrong_dir)
        env["PYTHONPATH"] = str(REPO / "src")
        proc = subprocess.run(
            [sys.executable, "-m", "godot_qa_toolkit.cli", "doctor"],
            capture_output=True, text=True, cwd=str(tmp_path), env=env,
        )
        assert proc.returncode == 2
        assert proc.stdout == ""
        # stderr = 诊断 JSON + 收尾行；取第一个 JSON 对象
        payload, _ = json.JSONDecoder().raw_decode(proc.stderr)
        assert payload["status"] == "toolkit_root_not_gqt_checkout"
        # LP-2：收尾行按状态具名，不再自称 install mismatch
        assert "not a gqt checkout (toolkit_root_not_gqt_checkout)" \
            in proc.stderr
        assert "install mismatch" not in proc.stderr
