"""SEE-1606 §SPEC-P3 路线 B — cold 一次性 direct-drive 宿主。

形态：每 mutant 仍是一个 fresh godot 进程（冷通道红线不变），但宿主不再
委托 gut_cmdln/gut_cli，而是 beacon L1-L3 核验后**进程内**按脚本顺序执行
（同一 Gut 实例逐脚本 `_test_the_scripts([i])`），任一脚本出现**相对
baseline 的新增失败**即中断后续脚本并打 `GQT_KILL_BAIL` marker。进程数与
现状逐位一致（不拆进程），早停只省面内剩余脚本的执行时间。

脚本清单由 Python 侧 killbail.face_scripts 枚举并经 cfg 注入——清单与
gut_cmdln 对该面的收集逐字节一致（face 判据见 killbail 模块 docstring）。
rc 契约：全部通过 = 0，存在失败 = 1（与既有分类面 rc==0/≠0 兼容）。
"""

from __future__ import annotations

import json
import os
import uuid
from pathlib import Path

from .killbail import (BAIL_MARKER, DIRECT_SCRIPTS_MARKER, HOST_HUNG_MARKER,
                        GUT_ERRORS_MARKER, SCRIPTS_FAIL_MARKER,
                        SKIP_RED_MARKER,
                        TEST_FACE_MARKER)

DIRECT_HOST_NAME = ".gqt_direct_host_{pid}.gd"

# 顺序执行原语（路线 A/B 共用：worker 宿主经 WORKER_HOST_GD 组装本段；
# placeholder @BAIL@/@SCRIPTS@ 在模块尾部替换为真实 marker 常量）。
# SEE-1679 M3：字面量本体物理迁至叶包 ``gutexec.host_gd``（与常驻宿主
# WORKER_HOST_GD 同居单源），本模块按名再导出——``directdrive.SEQUENTIAL_RUNNER_GD``
# 与 ``directdrive.COLD_DIRECT_GD_TEMPLATE`` 旧命名空间与文本逐字节不变。
from ..gutexec.host_gd import (  # noqa: E402,F401 — 宿主协议单源再导出
    SEQUENTIAL_RUNNER_GD,
    TIMING_MARKER,
)


# cold 直驱宿主：beacon L1-L3 逐字节同构（failure 码 3/4 + marker 契约不变）
# → 顺序执行原语。cfg 增量键：tests_scripts / baseline_failures。
COLD_DIRECT_GD_TEMPLATE = r"""extends SceneTree

func _init() -> void:
	var cfg_path := OS.get_environment("GQT_MUTATION_CFG")
	if cfg_path == "":
		printerr("GQT_BEACON_FAIL: GQT_MUTATION_CFG env missing")
		quit(4)
		return
	var f := FileAccess.open(cfg_path, FileAccess.READ)
	if f == null:
		printerr("GQT_BEACON_FAIL: cannot open cfg " + cfg_path)
		quit(4)
		return
	var cfg = JSON.parse_string(f.get_as_text())
	if typeof(cfg) != TYPE_DICTIONARY:
		printerr("GQT_BEACON_FAIL: bad cfg json")
		quit(4)
		return
	var target_res := String(cfg["target_res"])
	var expect_hex := String(cfg["mutant_sha256"])
	# SEE-1615 §SPEC-EVWAIT：一次性 100ms 超时事件（非轮询）；未就绪即具名失败
	await create_timer(0.1).timeout
	if(Engine.get_main_loop() == null):
		printerr('GQT_BEACON_FAIL: main loop did not start in time')
		quit(4)
		return
	var bytes := FileAccess.get_file_as_bytes(target_res)
	if bytes.is_empty():
		printerr("GQT_BEACON_FAIL: target unreadable on disk: " + target_res)
		quit(4)
		return
	var ctx := HashingContext.new()
	ctx.start(HashingContext.HASH_SHA256)
	ctx.update(bytes)
	if ctx.finish().hex_encode() != expect_hex:
		printerr("GQT_BEACON_FAIL: disk hash mismatch for " + target_res)
		quit(4)
		return
	var script = load(target_res)
	if script == null or not script.can_instantiate():
		printerr("GQT_BEACON_FAIL: mutant failed to compile/load: " + target_res)
		quit(3)
		return
	var auto_name := String(cfg.get("autoload", ""))
	if auto_name != "":
		var inst := get_root().get_node_or_null(NodePath(auto_name))
		if inst == null or inst.get_script() == null or inst.get_script() != script:
			printerr("GQT_BEACON_FAIL: autoload instance not mutant-sourced: "
					+ auto_name)
			quit(4)
			return
	var scripts: Array = cfg.get("tests_scripts", [])
	if scripts.is_empty():
		printerr("GQT_BEACON_FAIL: direct host requires tests_scripts list")
		quit(4)
		return
	# SEE-1615 §SPEC-HANG：清单不可加载 → 具名 fail-fast（不等 end_run）
	var bad_script: String = _gqt_verify_scripts(scripts)
	if bad_script != "":
		print("@SCRIPTSFAIL@ path=" + bad_script)
		quit(5)
		return
	var gut: Node = load("res://addons/gut/gut.gd").new()
	get_root().add_child(gut)
	var GutUtils = load("res://addons/gut/utils.gd")
	var GutErrorTracker = load("res://addons/gut/error_tracker.gd")
	GutErrorTracker.register_logger(GutUtils.get_error_tracker())
	gut._ignore_pause_before_teardown = true
	for s in scripts:
		gut.add_script(String(s))
	# SEE-1606 §SPEC-P2-R1/D2：基线红测试物理跳过（脚本+名定位）。
	var skip_red: Dictionary = await _gqt_skip_red_tests(
		gut, cfg.get("skip_red_tests", []))
	# SEE-1610 §SPEC-IMPL：test 级 allowlist 过滤（skip_red 之后、执行前）。
	var allow: Dictionary = await _gqt_allow_tests(
		gut, cfg.get("allow_tests", []),
		cfg.get("skip_red_tests", []))
	# kill 即退只在开关开启时生效；bail 基线名单与跳过名单同源但语义独立。
	var bail_on: bool = bool(cfg.get("bail_enabled", false))
	var bail_names: Array = (cfg.get("bail_baseline_failures", [])
		if bail_on else [])
	var seq: Dictionary = await _gqt_run_scripts_sequential(
		gut, scripts, bail_names, int(cfg.get("host_wait_ms", 120000)),
		int(cfg.get("bail_chunk", 32)))
	seq["skip_red"] = skip_red
	seq["allow"] = allow
	get_root().remove_child(gut)
	gut.free()
	# SEE-1728 §SPEC-018（工作项 J）：报错记录随单行 marker 导出
	# （Python 侧解析；不看 handled）。
	print("@GUTERRS@ " + JSON.stringify(_gqt_export_gut_errors()))
	# §SPEC-019（工作项 K-1）：本组 GUT 实际耗时随单行 marker 上报
	# （与等待同一计时器口径；Python 侧按选面键入 timing history）。
	print("@GUTTIMING@ gut_ms=" + str(int(seq.get("gut_ms", 0))))
	quit(1 if int(seq["fail"]) > 0 else 0)
""".replace(
    "@SCRIPTSFAIL@", SCRIPTS_FAIL_MARKER).replace(
    "@GUTERRS@", GUT_ERRORS_MARKER).replace(
    "@GUTTIMING@", TIMING_MARKER) + SEQUENTIAL_RUNNER_GD


def direct_host_name() -> str:
    # per-PID 文件名：warm 槽多 worker 并发复用互不覆写（beacon 同款隔离）。
    return DIRECT_HOST_NAME.format(pid=os.getpid())


def seed_direct_host(slot_root: str) -> Path:
    """写入（覆盖式）cold 直驱宿主 .gd 到影子根；返回 fs 路径。"""
    path = Path(slot_root) / direct_host_name()
    path.write_text(COLD_DIRECT_GD_TEMPLATE, encoding="utf-8")
    return path


def host_script_res(slot_root: str) -> str:
    return "res://" + direct_host_name()


def write_direct_cfg(slot_root: str, target_res: str, mutant_sha256: str,
                     autoload_name: str, scripts: list[str],
                     baseline_failures: list[str],
                     bail_enabled: bool = True,
                     skip_red_tests: list[tuple[str, str]] | None = None,
                     allow_tests: list | None = None,
                     bail_chunk: int | None = None) -> Path:
    """单 mutant 直驱 cfg（beacon cfg 超集）；调用方 finally 删除。

    bail_baseline_failures 仅在 bail_enabled 时被宿主消费（kill 即退）；
    skip_red_tests（脚本+名配对）独立生效（§SPEC-P2-R1 物理跳过，与 bail 无关）；
    allow_tests（§SPEC-IMPL，[script, name] 或 [script, "*"]）在 skip_red
    之后物理保留命中测试；bail_chunk（§SPEC-PERF1）缺省经单点解析取
    env/默认（顺序执行 chunk 大小）。"""
    from .killbail import resolve_bail_chunk, resolve_host_wait_ms
    from ..gutexec.host_gd import host_wait_env_ms
    from .host_wait import resolve_for_face, face_key as _face_key
    host_wait_ms_for = lambda glob, script_list: resolve_for_face(
        _face_key(glob, script_list),
        env_ms=host_wait_env_ms())[0]
    path = Path(slot_root) / f".gqt_beacon_cfg_{uuid.uuid4().hex[:12]}.json"
    payload = {"target_res": target_res, "mutant_sha256": mutant_sha256,
               "autoload": autoload_name,
               "tests_scripts": list(scripts),
               "baseline_failures": sorted(baseline_failures or []),
               "bail_enabled": bool(bail_enabled),
               "bail_baseline_failures": sorted(baseline_failures or []),
               "skip_red_tests": [list(p) for p in (skip_red_tests or [])],
               "allow_tests": [list(p) for p in (allow_tests or [])],
               "bail_chunk": resolve_bail_chunk(bail_chunk),
               "host_wait_ms": host_wait_ms_for(None, scripts)}
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path
