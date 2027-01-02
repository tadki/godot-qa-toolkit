"""SEE-1806 批 1：三层环境子键求值直验（§SPEC-010 配套）。

覆盖：三层字段齐全、非 key 字段不出现且零影响、Autoload 名到路径、
插件摘要不含 `.uid`/`.import`、非法 scope 具名报错、同输入同输出、
Godot 二进制路径与内容标识。全部只用公开名打桩。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from godot_qa_toolkit import digest
from godot_qa_toolkit import toolchain_face
from godot_qa_toolkit.gherkin import OPS_VERSION
from godot_qa_toolkit.gutexec import engine as gut_engine
from godot_qa_toolkit.gutexec import version_probe as gut_version_probe
from godot_qa_toolkit.measurement import env_subkey, recipe
from godot_qa_toolkit.measurement.classify import ScopeError

_PROJECT_GODOT = """config_version=5

[application]
config/name="Demo"

[display]
window/size/viewport_width=640
window/size/viewport_height=360

[autoload]
EventBus="*res://autoload/event_bus.gd"
Names="res://systems/names.gd"
"""

_GUTCONFIG = {
    "dirs": ["res://tests/unit", "tests/integration"],
    "include_subdirs": True,
    "prefix": "test_",
    "should_exit": True,
    "verbosity": 2,
}

_SCOPE = {
    "production": {
        "include": [{"kind": "dir", "value": "game"}],
        "exclude": [{"kind": "dir", "value": "game/legacy",
                     "reason": "legacy code"}],
    },
    "tests": {
        "exclude": [
            {"kind": "dir", "value": "tests/integration",
             "reason": "slow integration"},
            {"kind": "feature", "value": "wip_feature",
             "reason": "unfinished"},
        ],
    },
}


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _project(tmp_path: Path, monkeypatch) -> tuple[Path, Path]:
    root = tmp_path / "proj"
    root.mkdir()
    _write(root / "project.godot", _PROJECT_GODOT)
    _write(root / ".gutconfig.json", json.dumps(_GUTCONFIG))
    _write(root / ".gqt-scope.json", json.dumps(_SCOPE))
    _write(root / "addons" / "gut" / "plugin.cfg",
           '[plugin]\nname="Gut"\nversion="9.6.0"\n')
    _write(root / "addons" / "gut" / "gut.gd", "extends Node\n# gut stub\n")
    _write(root / "addons" / "gqt_gherkin" / "harness.gd",
           "# harness stub\n")
    _write(root / "addons" / "gqt_gherkin" / "validator.gd",
           "# validator stub\n")
    _write(root / "addons" / "gqt_gherkin" / "features" / "demo.feature",
           "Feature: Demo\n")
    binary = tmp_path / "bin" / "godot"
    _write(binary, "stub-godot-v1\n")
    binary.chmod(0o755)
    monkeypatch.setattr(gut_engine, "godot_command", lambda: str(binary))
    monkeypatch.setattr(
        gut_version_probe, "godot_version_probe",
        lambda *a, **kw: (0, "4.6.2-stable.official.stub\n", ""))
    return root, binary


def _assert_common(common: dict, binary: Path) -> None:
    # D-013（Owner 裁决 D）：公共层键集恰为三项，不含工具代码摘要。
    assert set(common) == {"godot", "gqt_version", "autoloads"}
    godot = common["godot"]
    assert set(godot) == {"path", "version", "sha256"}
    assert godot["path"] == str(binary)
    assert godot["version"] == "4.6.2-stable.official.stub"
    assert godot["sha256"] == digest.sha256_file(binary)
    assert isinstance(common["gqt_version"], str) and common["gqt_version"]


def _assert_gut_layer(gut: dict) -> None:
    assert set(gut) == {"gutconfig", "gut_plugin"}
    assert gut["gutconfig"] == {
        "dirs": ["res://tests/unit"],
        "include_subdirs": True,
        "prefix": "test_",
        "excluded": ["tests/integration"],
    }
    plugin = gut["gut_plugin"]
    assert set(plugin) == {"version", "sha256"}
    assert plugin["version"] == "9.6.0"
    assert len(plugin["sha256"]) == 64  # pin: implementation-behavior: sha256 摘要十六进制编码长度固定 64 字符


class TestSpec010EnvSubkey:

    def test_gut_arm_layers_and_fields(self, tmp_path, monkeypatch):
        root, binary = _project(tmp_path, monkeypatch)
        out = env_subkey.env_subkeys(str(root), "gut_full", "test")
        assert set(out) == {"common", "gut_full"}
        _assert_common(out["common"], binary)
        _assert_gut_layer(out["gut_full"])

    def test_gherkin_arm_layers_and_fields(self, tmp_path, monkeypatch):
        root, _binary = _project(tmp_path, monkeypatch)
        gut_common = env_subkey.env_subkeys(
            str(root), "gut_full", "test")["common"]
        out = env_subkey.env_subkeys(str(root), "gherkin", "test")
        assert set(out) == {"common", "gherkin"}
        assert out["common"] == gut_common
        gherkin = out["gherkin"]
        assert set(gherkin) == {"adapter_sha256", "wiring_sha256",
                                "ops_version", "excluded_feature_keys"}
        assert len(gherkin["adapter_sha256"]) == 64  # pin: implementation-behavior: gherkin 适配器 adapter_sha256 摘要串长度固定 64 位
        assert gherkin["wiring_sha256"] == digest.sha256_file(
            root / "addons" / "gqt_gherkin" / "harness.gd")
        assert gherkin["ops_version"] == OPS_VERSION
        assert gherkin["excluded_feature_keys"] == ["wip_feature"]

    def test_toolchain_face_wrapper_delegates(self, tmp_path, monkeypatch):
        root, _binary = _project(tmp_path, monkeypatch)
        assert toolchain_face.env_subkeys(
            str(root), "gut_full", "test") == env_subkey.env_subkeys(
                str(root), "gut_full", "test")
        assert toolchain_face.env_subkeys(
            str(root), "gherkin", "test") == env_subkey.env_subkeys(
                str(root), "gherkin", "test")

    def test_autoloads_name_to_path_normalized(self, tmp_path, monkeypatch):
        root, _binary = _project(tmp_path, monkeypatch)
        out = env_subkey.env_subkeys(str(root), "gut_full", "test")
        assert out["common"]["autoloads"] == {
            "EventBus": "*res://autoload/event_bus.gd",
            "Names": "res://systems/names.gd",
        }

    def test_autoload_asterisk_toggle_changes_common(self, tmp_path,
                                                     monkeypatch):
        root, _binary = _project(tmp_path, monkeypatch)
        base = env_subkey.env_subkeys(str(root), "gut_full", "test")
        project = (root / "project.godot").read_text(encoding="utf-8")
        _write(root / "project.godot",
               project.replace('EventBus="*res://', 'EventBus="res://'))
        disabled = env_subkey.env_subkeys(str(root), "gut_full", "test")
        assert disabled["common"]["autoloads"]["EventBus"] == (
            "res://autoload/event_bus.gd")
        assert disabled["common"] != base["common"]
        _write(root / "project.godot", project)
        assert env_subkey.env_subkeys(
            str(root), "gut_full", "test")["common"] == base["common"]
        _write(root / "project.godot",
               project.replace('Names="res://', 'Names="*res://'))
        enabled = env_subkey.env_subkeys(str(root), "gut_full", "test")
        assert enabled["common"]["autoloads"]["Names"] == (
            "*res://systems/names.gd")
        assert enabled["common"] != base["common"]

    def test_gutconfig_dirs_order_and_duplicates_ignored(self, tmp_path,
                                                         monkeypatch):
        root, _binary = _project(tmp_path, monkeypatch)
        base = env_subkey.env_subkeys(str(root), "gut_full", "test")
        assert base["gut_full"]["gutconfig"]["dirs"] == ["res://tests/unit"]
        altered = dict(_GUTCONFIG)
        altered["dirs"] = ["tests/integration", "res://tests/unit",
                           "tests/unit"]
        _write(root / ".gutconfig.json", json.dumps(altered))
        after = env_subkey.env_subkeys(str(root), "gut_full", "test")
        assert after["gut_full"]["gutconfig"] == base["gut_full"]["gutconfig"]
        assert after == base

    def test_adapter_digest_matches_recipe_source(self, tmp_path, monkeypatch):
        root, _binary = _project(tmp_path, monkeypatch)
        out = env_subkey.env_subkeys(str(root), "gherkin", "test")
        fingerprint, _count = recipe.adapter_source_sha256(root)
        assert out["gherkin"]["adapter_sha256"] == fingerprint

    def test_non_key_fields_absent_and_zero_effect(self, tmp_path,
                                                   monkeypatch):
        root, _binary = _project(tmp_path, monkeypatch)
        base_gut = env_subkey.env_subkeys(str(root), "gut_full", "test")
        base_gherkin = env_subkey.env_subkeys(str(root), "gherkin", "test")
        dumped = json.dumps(base_gut, ensure_ascii=False, sort_keys=True)
        for forbidden in ("reason", "slow integration", "unfinished",
                          "legacy code", "gutconfig_raw", "config_sha256",
                          "should_exit", "verbosity", "viewport_width"):
            assert forbidden not in dumped
        gut_cfg = json.loads((root / ".gutconfig.json").read_text())
        gut_cfg.update({"verbosity": 5, "should_exit": False,
                        "arrange": "extra"})
        _write(root / ".gutconfig.json", json.dumps(gut_cfg))
        scope = json.loads((root / ".gqt-scope.json").read_text())
        for section in ("production", "tests"):
            for row in scope[section].get("exclude") or []:
                row["reason"] = "renamed reason text"
        _write(root / ".gqt-scope.json", json.dumps(scope))
        project = (root / "project.godot").read_text(encoding="utf-8")
        project = project.replace("viewport_width=640", "viewport_width=1920")
        project = project.replace("[autoload]\n",
                                  "[autoload]\n; comment inside section\n")
        _write(root / "project.godot", project)
        assert env_subkey.env_subkeys(
            str(root), "gut_full", "test") == base_gut
        assert env_subkey.env_subkeys(
            str(root), "gherkin", "test") == base_gherkin

    def test_gut_plugin_digest_ignores_uid_and_import(self, tmp_path,
                                                      monkeypatch):
        root, _binary = _project(tmp_path, monkeypatch)

        def _plugin_sha() -> str:
            out = env_subkey.env_subkeys(str(root), "gut_full", "test")
            return out["gut_full"]["gut_plugin"]["sha256"]

        base = _plugin_sha()
        _write(root / "addons" / "gut" / "gut.gd.uid", "uid://abc\n")
        _write(root / "addons" / "gut" / "icon.png.import", "[remap]\n")
        _write(root / "addons" / "gut" / "nested" / "x.uid", "uid://x\n")
        assert _plugin_sha() == base
        _write(root / "addons" / "gut" / "gut.gd",
               "extends Node\n# changed\n")
        assert _plugin_sha() != base

    def test_gherkin_adapter_and_wiring_change_independently(
            self, tmp_path, monkeypatch):
        root, _binary = _project(tmp_path, monkeypatch)

        def _faces() -> dict:
            return env_subkey.env_subkeys(
                str(root), "gherkin", "test")["gherkin"]

        base = _faces()
        _write(root / "addons" / "gqt_gherkin" / "validator.gd",
               "# validator v2\n")
        after_adapter = _faces()
        assert after_adapter["wiring_sha256"] == base["wiring_sha256"]
        assert after_adapter["adapter_sha256"] != base["adapter_sha256"]
        _write(root / "addons" / "gqt_gherkin" / "harness.gd",
               "# harness v2\n")
        after_harness = _faces()
        assert after_harness["wiring_sha256"] != after_adapter[
            "wiring_sha256"]
        assert after_harness["adapter_sha256"] != after_adapter[
            "adapter_sha256"]

    def test_godot_binary_path_and_content_identity(self, tmp_path,
                                                    monkeypatch):
        root, binary = _project(tmp_path, monkeypatch)
        base = env_subkey.env_subkeys(
            str(root), "gut_full", "test")["common"]["godot"]
        binary.write_text("stub-godot-v2\n", encoding="utf-8")
        changed = env_subkey.env_subkeys(
            str(root), "gut_full", "test")["common"]["godot"]
        assert changed["version"] == base["version"]
        assert changed["sha256"] != base["sha256"]
        moved = tmp_path / "bin2" / "godot"
        _write(moved, "stub-godot-v2\n")
        monkeypatch.setattr(gut_engine, "godot_command", lambda: str(moved))
        relocated = env_subkey.env_subkeys(
            str(root), "gut_full", "test")["common"]["godot"]
        assert relocated["path"] == str(moved)
        assert relocated["sha256"] == changed["sha256"]

    def test_illegal_scope_raises_named_error(self, tmp_path, monkeypatch):
        root, _binary = _project(tmp_path, monkeypatch)
        _write(root / ".gqt-scope.json", json.dumps({
            "production": {"include": [{"kind": "bogus",
                                        "value": "game"}]},
        }))
        with pytest.raises(ScopeError) as malformed:
            env_subkey.env_subkeys(str(root), "gut_full", "test")
        assert "kind" in str(malformed.value)
        _write(root / ".gqt-scope.json", json.dumps({
            "production": {
                "include": [{"kind": "dir", "value": "game"}],
                "exclude": [{"kind": "dir", "value": "game",
                             "reason": ""}],
            },
        }))
        with pytest.raises(ScopeError) as no_reason:
            env_subkey.env_subkeys(str(root), "gherkin", "test")
        assert "reason" in str(no_reason.value)

    def test_same_input_same_output(self, tmp_path, monkeypatch):
        root, _binary = _project(tmp_path, monkeypatch)
        for arm in ("gut_full", "gherkin"):
            first = env_subkey.env_subkeys(str(root), arm, "test")
            second = env_subkey.env_subkeys(str(root), arm, "test")
            assert first == second

    # ── D-013（Owner 2026-12-30 裁决 D：去掉工具代码摘要，只留版本号） ──

    def test_d013_common_layer_keys_exact(self, tmp_path, monkeypatch):
        """D-013 判别一：公共层键集恰为 ``godot``、``gqt_version``、
        ``autoloads``——不再含 ``instrumentation_sha256``。"""
        root, _binary = _project(tmp_path, monkeypatch)
        out = env_subkey.env_subkeys(str(root), "gut_full", "test")
        assert set(out["common"]) == {"godot", "gqt_version", "autoloads"}, \
            out["common"]
        assert set(out["common"]) == set(
            env_subkey.env_subkeys(str(root), "gherkin", "test")["common"])

    def test_d013_common_layer_does_not_read_tool_code_dirs(
            self, tmp_path, monkeypatch):
        """D-013 判别二：求值环境子键不读 ``measurement``/``coverage``/
        ``registry`` 三目录内容——经公开 ``digest.sha256_file`` 注入对这三包
        路径抛错的桩，求值仍成功（旧实现读三包必红）。"""
        root, binary = _project(tmp_path, monkeypatch)
        real_sha = digest.sha256_file
        pkg_root = Path(env_subkey.__file__).resolve().parent.parent
        forbidden_roots = tuple(pkg_root / p
                                for p in ("measurement", "coverage", "registry"))

        def _forbid_tool_code(path):
            p = Path(path).resolve()
            for fr in forbidden_roots:
                if p == fr or fr in p.parents:
                    raise AssertionError(f"tool code read forbidden: {p}")
            return real_sha(path)

        monkeypatch.setattr(digest, "sha256_file", _forbid_tool_code)
        out = env_subkey.env_subkeys(str(root), "gut_full", "test")
        _assert_common(out["common"], binary)

    def test_d013_gqt_version_change_changes_common_layer(
            self, tmp_path, monkeypatch):
        """D-013 判别三：包版本号是工具变化的唯一公共层信号——版本变 →
        公共层随之变（同版本号改量法不察觉是契约写明的已知边界）。"""
        import importlib.metadata

        root, _binary = _project(tmp_path, monkeypatch)
        base = env_subkey.env_subkeys(str(root), "gut_full", "test")["common"]
        real = importlib.metadata.version
        monkeypatch.setattr(
            importlib.metadata, "version",
            lambda name: "9.9.9-d013" if name == "godot-qa-toolkit"
            else real(name))
        changed = env_subkey.env_subkeys(
            str(root), "gut_full", "test")["common"]
        assert changed["gqt_version"] == "9.9.9-d013"
        assert changed != base

    def test_d013_legacy_instrumentation_leaf_mismatch_names_field(
            self, tmp_path, monkeypatch):
        """D-013 判别四：存量记录带 ``common.instrumentation_sha256`` 时判
        ``env_changed``，``field`` 恰为该点路径（公开 ``record_mismatches``
        验证）；未注入旧键的同形记录零失配为负控。"""
        from godot_qa_toolkit.attrmap import ledger_key as lk
        from godot_qa_toolkit.attrmap import ledger_store as ls

        root_p, _binary = _project(tmp_path, monkeypatch)
        (root_p / "game").mkdir()  # scope include dir 须存在（生产全集发现用）
        root = str(root_p)
        real_env = env_subkey.env_subkeys(str(root_p), "gut_full", "test")
        assert "instrumentation_sha256" not in real_env["common"], \
            "D-013：现行公共层不得再含工具代码摘要"
        # 存量旧形态：改动前代码写入的记录比现行公共层多一个 instrumentation 叶子
        stored_common = dict(real_env["common"])
        stored_common["instrumentation_sha256"] = "a" * 64
        rec = ls.make_record(
            root, lane="test", arm="gut_full",
            identity="res://tests/unit/test_a.gd::test_a",
            script="res://tests/unit/test_a.gd", lines={"prod.gd": [2]},
            env_subkey={"common": stored_common,
                        "gut_full": real_env["gut_full"]})

        def _fields(mm):
            return {m.get("field") for m in mm
                    if m.get("kind") == "env_subkey"
                    and m.get("reason") == "env_changed"}

        provider = lambda *_: real_env  # noqa: E731 — 公开缝注入现行环境
        mm = lk.record_mismatches(root, rec, env_subkey_provider=provider)
        assert "common.instrumentation_sha256" in _fields(mm), mm
        rec_control = ls.make_record(
            root, lane="test", arm="gut_full",
            identity="res://tests/unit/test_a.gd::test_a",
            script="res://tests/unit/test_a.gd", lines={"prod.gd": [2]},
            env_subkey=dict(real_env))
        assert lk.record_mismatches(
            root, rec_control, env_subkey_provider=provider) == []
