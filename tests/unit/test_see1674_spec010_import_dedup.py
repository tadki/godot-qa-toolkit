"""SEE-1674 M2 §SPEC-010 ② — 同路径重复导入去重（裁定 (a)：消费方认证书）。

判据（秒级、快车道）：
- ensure_import_cache 在导入前先认 prewarm 证书：新鲜（input_digest +
  output_seal 双摘要全等 + 身份热核对一致）即跳过裸导入；
- 失配/无证/不可判定/逃生门（GQT_PREWARM_SENTINEL 关断）→ 照旧裸导入
  （fail-closed 不变，ImportBootstrapError 契约不动）；
- proof_fresh_for 的三态（fresh / 无证 / 产物缺失即不新鲜）。
"""

import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from godot_qa_toolkit.mutation import prewarm_proof as pp
from godot_qa_toolkit.projectroot import ImportBootstrapError
from godot_qa_toolkit.projectroot import ensure_import_cache


def _godot_project(tmp_path: Path) -> Path:
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "project.godot").write_text(
        "config_version=5\n\n[application]\nconfig/name=\"dedup-fixture\"\n")
    (proj / "src").mkdir()
    (proj / "src" / "hero.gd").write_text("extends RefCounted\n",
                                          encoding="utf-8")
    return proj


def _complete_artifacts(proj: Path) -> None:
    g = proj / ".godot"
    g.mkdir(exist_ok=True)
    for name in ("uid_cache.bin", "imported",
                 "global_script_class_cache.cfg"):
        (g / name).write_text("x", encoding="utf-8")


_FAKE_IDENTITY = {"command": "fake", "kind": "linux",
                  "launcher_path": "/fake/godot",
                  "launcher_sha256": "abc", "chain_sha256": ["def"]}


@pytest.fixture()
def fake_engine_identity(monkeypatch):
    monkeypatch.setattr(pp, "_engine_identity",
                        lambda check_version: dict(_FAKE_IDENTITY))


def _publish_real_cert(proj: Path) -> str:
    state = pp._scan_state(str(proj))
    proof_id = "deduptest0000000000"
    pp._publish_proof(str(proj), state, dict(_FAKE_IDENTITY), proof_id)
    return proof_id


class TestProofFreshFor:
    def test_fresh_cert_is_fresh(self, tmp_path, fake_engine_identity):
        proj = _godot_project(tmp_path)
        _complete_artifacts(proj)
        proof_id = _publish_real_cert(proj)
        assert pp.proof_fresh_for(str(proj)) is True
        assert json.loads((proj / ".qa-cache" / "gqt-prewarm" / "proof.json")
                          .read_text())["proof_id"] == proof_id

    def test_missing_artifact_is_not_fresh(self, tmp_path,
                                           fake_engine_identity):
        """fail-closed：产物缺失（scan 歧义）→ False（照旧导入路径）。"""
        proj = _godot_project(tmp_path)
        _complete_artifacts(proj)
        _publish_real_cert(proj)
        (proj / ".godot" / "uid_cache.bin").unlink()
        assert pp.proof_fresh_for(str(proj)) is False

    def test_no_proof_is_not_fresh(self, tmp_path, fake_engine_identity):
        proj = _godot_project(tmp_path)
        _complete_artifacts(proj)
        assert pp.proof_fresh_for(str(proj)) is False

    def test_env_disabled_is_not_fresh(self, tmp_path, monkeypatch):
        proj = _godot_project(tmp_path)
        _complete_artifacts(proj)
        _publish_real_cert(proj)
        monkeypatch.setenv(pp.ENV_TOGGLE, "0")
        assert pp.proof_fresh_for(str(proj)) is False

    def test_input_change_is_not_fresh(self, tmp_path, fake_engine_identity):
        """输入漂移（生产 .gd 变更）→ input_digest 失配 → False。"""
        proj = _godot_project(tmp_path)
        _complete_artifacts(proj)
        _publish_real_cert(proj)
        (proj / "src" / "hero.gd").write_text(
            "extends RefCounted\n# changed\n", encoding="utf-8")
        assert pp.proof_fresh_for(str(proj)) is False


class TestEnsureImportCacheConsultsCert:
    def test_fresh_cert_skips_bare_import(self, tmp_path, monkeypatch,
                                          fake_engine_identity):
        monkeypatch.delenv("GQT_AUTO_IMPORT", raising=False)
        """证书新鲜 → 跳过裸导入（消费方认证明书，不再各自拉起）。"""
        proj = _godot_project(tmp_path)
        _complete_artifacts(proj)
        _publish_real_cert(proj)
        # 结构性状态（产物不全 + 证书新鲜）真实不可达——用计数桩模拟
        # require_import_cache 失败，断言导入前先走证书判定。
        from godot_qa_toolkit.mutation import shadow
        monkeypatch.setattr(shadow, "require_import_cache",
                            lambda root: (_ for _ in ()).throw(
                                RuntimeError("incomplete (simulated)")))
        spawns = []

        class _P:
            returncode = 0
            stdout = ""
            stderr = ""

        def tripwire(*a, **k):
            spawns.append(list(a[0]) if a else [])
            return _P()

        monkeypatch.setattr(
            "godot_qa_toolkit.projectroot.subprocess",
            type("M", (), {"run": staticmethod(tripwire)}))
        ensure_import_cache(str(proj))
        assert spawns == [], "证书新鲜时不得拉起裸导入"

    def test_stale_cert_falls_back_to_bare_import(
            self, tmp_path, monkeypatch):
        """证书失配 → 照旧裸导入（fail-closed 不变）。"""
        monkeypatch.delenv("GQT_AUTO_IMPORT", raising=False)
        proj = _godot_project(tmp_path)
        _complete_artifacts(proj)
        _publish_real_cert(proj)
        (proj / "src" / "hero.gd").write_text(
            "extends RefCounted\n# changed\n", encoding="utf-8")
        from godot_qa_toolkit.mutation import shadow
        calls = {"n": 0}

        def flaky(root):
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("incomplete (simulated)")

        monkeypatch.setattr(shadow, "require_import_cache", flaky)
        runs = []

        class _P:
            returncode = 0
            stdout = ""
            stderr = ""

        def fake_run(cmd, **k):
            runs.append(list(cmd))
            return _P()

        monkeypatch.setattr(
            "godot_qa_toolkit.projectroot.subprocess",
            type("M", (), {"run": staticmethod(fake_run)}))
        ensure_import_cache(str(proj), godot_bin="godot")
        assert runs and runs[0][1:4] == ["--headless", "--import", "--path"]

    def test_import_failure_contract_unchanged(self, tmp_path, monkeypatch):
        """无证 + 导入失败 → ImportBootstrapError（具名失败契约不动）。"""
        monkeypatch.delenv("GQT_AUTO_IMPORT", raising=False)
        proj = _godot_project(tmp_path)
        _complete_artifacts(proj)
        from godot_qa_toolkit.mutation import shadow
        calls = {"n": 0}

        def flaky(root):
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("incomplete (simulated)")

        monkeypatch.setattr(shadow, "require_import_cache", flaky)

        class _P:
            returncode = 1
            stdout = ""
            stderr = "boom"

        monkeypatch.setattr(
            "godot_qa_toolkit.projectroot.subprocess",
            type("M", (), {"run": staticmethod(lambda *a, **k: _P())}))
        with pytest.raises(ImportBootstrapError):
            ensure_import_cache(str(proj), godot_bin="godot")
