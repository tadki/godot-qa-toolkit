"""SEE-1695 §SPEC-028（M5 hardener）：回放接缝玩家判定逻辑的负对照钉。

覆盖面（合成件直驱 _SeamPlayer/_SeamHarness，不依赖仓内录制件）：
- 签名不符必须具名 ReplayMismatch（不是静默按序喂回）；
- 游标推进：同签名重复调用必须命中 exhausted，不得反复消费同一条；
- 站点漂移：录制站点与包装站点不符必须具名（同形签名的站点对
  hits_merged/attr_merged 尤其）；
- 全消费：with 退出时游标必须恰好走完条目（漏调/早退具名）。
每条钉对应一个变异点（§SPEC-028 变异矩阵 M5-S 系列），缺失即空壳。
"""

from __future__ import annotations

import pytest

from tests.support import replay_seam as rs


def _cold_gut_entry(sig: dict, rc: int = 1, out: str = "{ROOT}/tail\n") -> dict:
    return {"site": "mutation_cold_gut", "sig": sig, "rc": rc, "out": out}


def _player(entries: list, root: str, home: str):
    return rs._SeamPlayer({"entries": entries}, root, home)


def test_player_signature_mismatch_named():
    """签名不符必须具名：录制的 tests_glob 与回放调用不同 → ReplayMismatch。"""
    player = _player([_cold_gut_entry({"root": "{ROOT}", "tests_glob":
                                       "res://tests"})], "/proj", "/home")
    wrapped = player.wrap("mutation_cold_gut", None)
    with pytest.raises(rs.ReplayMismatch, match="signature mismatch"):
        wrapped("/proj", None, "res://other")


def test_player_cursor_advances_and_exhaustion_named():
    """游标推进：唯一条目被消费一次后，同签名第二次调用必须 exhausted
    具名（游标不动会让尾部条目永不消费、重复喂首条）。"""
    entry = _cold_gut_entry({"root": "{ROOT}", "tests_glob": "res://tests"})
    player = _player([entry], "/proj", "/home")
    wrapped = player.wrap("mutation_cold_gut", None)
    rc, out = wrapped("/proj", None, "res://tests")
    assert rc == 1 and out == "/proj/tail\n"
    with pytest.raises(rs.ReplayMismatch, match="exhausted"):
        wrapped("/proj", None, "res://tests")


def test_player_site_drift_named_for_same_shape_sigs():
    """站点漂移具名：attr_merged 条目被 hits_merged 包装消费——两站点
    签名同形（都是 {"rel": …}），仅签名比对挡不住，必须由站点检查拦截。"""
    entry = {"site": "attr_merged", "sig": {"rel": "x.json"},
             "payload": {"k": 1}}
    player = _player([entry], "/proj", "/home")
    wrapped = player.wrap("hits_merged", None)
    with pytest.raises(rs.ReplayMismatch, match="site drift"):
        wrapped("/proj", "sink", "x.json")


def test_harness_exit_requires_full_consumption():
    """全消费（M5 hardener）：回放 with 退出时条目未走完必须具名——
    产品少调一个接缝（漏调/分支早退）时尾部条目不被消费、断言照常绿。"""
    entries = [_cold_gut_entry({"root": "{ROOT}", "tests_glob":
                                "res://tests"}),
               _cold_gut_entry({"root": "{ROOT}", "tests_glob":
                                "res://tests2"})]
    with pytest.raises(rs.ReplayMismatch, match="not fully consumed"):
        with rs.replay_seams({"entries": entries}, "/proj", "/home") as h:
            wrapped = h._impl.wrap("mutation_cold_gut", None)
            wrapped("/proj", None, "res://tests")  # 只消费第一条


def test_harness_exit_full_consumption_positive():
    """正向对照：恰好走完全部条目时 with 退出不抛（判据不误伤）。"""
    entries = [_cold_gut_entry({"root": "{ROOT}", "tests_glob":
                                "res://tests"})]
    with rs.replay_seams({"entries": entries}, "/proj", "/home") as h:
        wrapped = h._impl.wrap("mutation_cold_gut", None)
        rc, _out = wrapped("/proj", None, "res://tests")
        assert rc == 1


def test_player_body_exception_keeps_original_error():
    """body 异常优先：with 体内已抛错时退出不再用全消费检查覆盖原异常
    （主错误不得被判据自身的守卫吞掉）。"""
    entries = [_cold_gut_entry({"root": "{ROOT}", "tests_glob":
                                "res://tests"})]
    with pytest.raises(ValueError, match="body boom"):
        with rs.replay_seams({"entries": entries}, "/proj", "/home"):
            raise ValueError("body boom")


# ─────────────── §SPEC-028（M5 hardener）隔离面契约钉 ───────────────


def test_caseenv_isolation_dirs_exist(tmp_path):
    """CaseEnv 隔离收口（子进程层）：HOME/TMPDIR/XDG 目录建齐且 env
    精确指向——此前只设 env 不建目录，隔离只在子进程层成立。进程内
    tempfile 残留（跟随进程缓存）为已披露面：把缓存重算进本 env 会改
    变产品调用序（case_d 回放 51→25 条接缝条目，全消费守卫实证），
    录制件按缓存回落行为冻结——该残留不得在本类内私自收口。"""
    import os

    from tests.support.r6_replay_flow import CaseEnv

    home_root = tmp_path / "home-root"
    with CaseEnv(home_root, None):
        for sub in (("home",), ("tmp",), ("xdg", "data"), ("xdg", "config"),
                    ("xdg", "cache")):
            assert home_root.joinpath(*sub).is_dir(), sub
        assert os.environ["HOME"] == str(home_root / "home")
        assert os.environ["TMPDIR"] == str(home_root / "tmp")
        assert os.environ["XDG_DATA_HOME"] == str(home_root / "xdg" / "data")
        assert os.environ["XDG_CONFIG_HOME"] == str(
            home_root / "xdg" / "config")
        assert os.environ["XDG_CACHE_HOME"] == str(
            home_root / "xdg" / "cache")
        assert os.environ["GQT_AUTO_IMPORT"] == "0"
    for sub in (("home",), ("tmp",), ("xdg", "data"), ("xdg", "config"),
                ("xdg", "cache")):
        assert home_root.joinpath(*sub).is_dir(), sub


def test_caseenv_restores_environ_exactly(tmp_path):
    """全量快照还原：with 体内任意 env 写入（含非 GQT 键）退出后精确
    回到进入前（G5 全量口径的行为面）。"""
    import os

    from tests.support.r6_replay_flow import CaseEnv

    before = dict(os.environ)
    with CaseEnv(tmp_path / "home-root2", None):
        os.environ["GQT_CASEENV_PIN_EXTRA"] = "x"
        os.environ["HOME"] = "/nowhere"
    assert dict(os.environ) == before


def test_registered_globals_restore_survives_inplace_mutation():
    """登记全局还原（M5 hardener 加强面）：with 体内对登记全局**原地**
    修改（set.add / dict 下标写，不重新绑定）退出后必须还原到捕获时的
    干净内容——按引用回填时对象是同一个、写回即写回脏态。"""
    from godot_qa_toolkit.mutation import runner

    from tests.support.r6_replay_flow import RegisteredGlobalsEnv

    red_before = set(runner._BASELINE_RED_MAP)
    face_before = dict(runner._FACE_SCRIPT_BY_BASENAME)
    with RegisteredGlobalsEnv():
        runner._BASELINE_RED_MAP.add("pin-inplace-mutant")
        runner._FACE_SCRIPT_BY_BASENAME["pin-inplace-key"] = "v"
    assert runner._BASELINE_RED_MAP == red_before, \
        runner._BASELINE_RED_MAP
    assert runner._FACE_SCRIPT_BY_BASENAME == face_before, \
        runner._FACE_SCRIPT_BY_BASENAME


def test_registered_globals_baseline_survives_inplace_before_restore():
    """基线捕获即深拷贝：捕获后、还原前发生的原地修改不得弄脏基线——
    否则还原恒写回脏态（see1691 的 _G5_BASELINE 同源路径）。"""
    from godot_qa_toolkit.mutation import runner

    from tests.support.r6_replay_flow import _registered_globals_raw

    baseline = _registered_globals_raw()
    runner._BASELINE_RED_MAP.add("pin-baseline-dirty")
    key = ("godot_qa_toolkit.mutation.runner", "_BASELINE_RED_MAP")
    assert "pin-baseline-dirty" not in baseline[key]
    runner._BASELINE_RED_MAP.discard("pin-baseline-dirty")


def test_registered_globals_shared_baseline_not_aliased_across_contexts():
    """共享基线不别名（M5 hardener）：重录夹具的多条用例共享同一
    globals_baseline 字典、在同一进程里顺序进出上下文——还原端深拷贝
    保证模块全局永不与基线持有同一对象；按引用回填时 case1 退出把基线
    副本别名进全局，case2 体内原地修改即弄脏基线、还原恒写回脏态。"""
    from godot_qa_toolkit.mutation import runner

    from tests.support.r6_replay_flow import RegisteredGlobalsEnv

    red_key = ("godot_qa_toolkit.mutation.runner", "_BASELINE_RED_MAP")
    baseline = {red_key: set()}
    red_before = set(runner._BASELINE_RED_MAP)
    try:
        with RegisteredGlobalsEnv(baseline):
            runner._BASELINE_RED_MAP.add("pin-c1")
        assert "pin-c1" not in baseline[red_key], baseline[red_key]
        with RegisteredGlobalsEnv(baseline):
            runner._BASELINE_RED_MAP.add("pin-c2")
        assert runner._BASELINE_RED_MAP == red_before, \
            runner._BASELINE_RED_MAP
        assert "pin-c2" not in baseline[red_key], baseline[red_key]
    finally:
        runner._BASELINE_RED_MAP.clear()
        runner._BASELINE_RED_MAP.update(red_before)


def test_version_stub_answers_version_and_refuses_other_args(tmp_path):
    """回放版本 stub 契约（M5 hardener 加强面）：`--version` 保真回答
    录制身份；其余参数非零退出并 stderr 具名漏接缝——exit 0 空输出
    会把把 rc=0 当成功的调用静默假绿。"""
    import subprocess

    from tests.support.r6_replay_flow import _version_stub

    stub = _version_stub(tmp_path, "4.6.2-stub-pinned")
    ok = subprocess.run([stub, "--version"], capture_output=True, text=True)
    assert ok.returncode == 0 and ok.stdout.strip() == "4.6.2-stub-pinned"
    bad = subprocess.run([stub, "--headless", "--path", "/p"],
                         capture_output=True, text=True)
    assert bad.returncode != 0, bad
    assert "replay-stub" in bad.stderr and "missed seam" in bad.stderr, \
        bad.stderr


def test_capture_provenance_rejects_missing_gut_version(tmp_path):
    """缺来源录制件不得生成（M5 hardener 加强面）：plugin.cfg 缺失或缺
    version= 时 capture_provenance 必须具名拒绝——原「写成 '?'」形态让
    缺来源件带残缺 provenance 通过落盘自检（比对层由判红规则④兜）。"""
    from tests.support.replay_seam import capture_provenance

    fake_godot = tmp_path / "godot"
    fake_godot.write_text('#!/bin/sh\necho "4.6.2-fake"\n', encoding="utf-8")
    fake_godot.chmod(0o755)
    gut_nocfg = tmp_path / "gut-none"
    gut_nocfg.mkdir()
    with pytest.raises(RuntimeError, match="provenance unavailable"):
        capture_provenance(str(fake_godot), gut_nocfg)
    gut_nover = tmp_path / "gut-nover"
    gut_nover.mkdir()
    (gut_nover / "plugin.cfg").write_text('[plugin]\nname="GUT"\n',
                                          encoding="utf-8")
    with pytest.raises(RuntimeError, match="provenance unavailable"):
        capture_provenance(str(fake_godot), gut_nover)
    # 正向对照：来源齐备时正常取版本（判据不误伤）
    gut_ok = tmp_path / "gut-ok"
    gut_ok.mkdir()
    (gut_ok / "plugin.cfg").write_text('[plugin]\nversion="9.6.0"\n',
                                       encoding="utf-8")
    prov = capture_provenance(str(fake_godot), gut_ok)
    assert prov["gut_version"] == "9.6.0"
    assert prov["godot_version"] == "4.6.2-fake"


def test_materialize_template_rejects_escaping_snapshot_keys(tmp_path):
    """快照键路径校验（M5 hardener 加强面）：绝对路径、空键与含 `..` 的
    键一律具名拒绝——按键直拼写盘会让越界键写出目标目录之外。正常相对
    键照常物化（正向对照）。"""
    from tests.support.replay_seam import materialize_template

    for bad in ("/abs/escape.txt", "../escape.txt", "a/../../escape.txt",
                ""):
        with pytest.raises(RuntimeError, match="escapes project root"):
            materialize_template(tmp_path / "m", {bad: "x"})
    out = tmp_path / "ok"
    materialize_template(out, {"a/b.txt": "payload"})
    assert (out / "a" / "b.txt").read_text(encoding="utf-8") == "payload"


def test_normalize_paths_with_unusual_tmpdir_prefix():
    """归一化前缀放宽（M5 hardener 加强面）：带空格等非常规字符的临时
    目录前缀必须连同前缀一起归一——原字符类 [A-Za-z0-9_./~-] 漏掉空格
    时录制机前缀残留在签名里，异机回放恒红（R1 同族）。"""
    text = "/tmp/we ird dir/gqt-shadow-abc-12-def/x out"
    assert rs.normalize_text(text, "/proj", "/home") == "{SHADOW}/x out"
    text2 = "/tmp/oth er/gqt-user-abc123/bin"
    assert rs.normalize_text(text2, "/proj", "/home") == "{GQT-TMP}/bin"
    # 常规前缀行为不变（正向对照）
    assert rs.normalize_text("/tmp/w/gqt-shadow-abc-12-def/x",
                             "/proj", "/home") == "{SHADOW}/x"
