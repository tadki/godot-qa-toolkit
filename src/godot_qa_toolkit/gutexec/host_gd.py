"""gutexec 引擎侧宿主脚本与执行协议常量（SEE-1679 M3 零行为抽取）。

宿主 GDScript 源码常量与 Python↔宿主 marker 契约、顺序执行旋钮解析的
**唯一定义点**（原散布在 ``mutation/directdrive.py`` 的
``SEQUENTIAL_RUNNER_GD``、``mutation/worker_session.py`` 的
``WORKER_HOST_GD``、``mutation/killbail.py`` 的 marker/chunk/wait 协议面，
逐字节搬移）。仍保留的再导出：

- ``mutation.directdrive.SEQUENTIAL_RUNNER_GD`` → 本模块同名常量；
- ``mutation.killbail.*``（marker / KILL_BAIL_CHUNK / ENV_* /
  resolve_bail_chunk / resolve_host_wait_ms）→ 本模块定义，killbail
  再导出（这些是宿主脚本协议词汇，Python 分类侧与 GDScript 宿主共用，
  物理上必须与常驻宿主同居一个叶包模块）。

GDScript 源码常量逐字节不动（测试对模板文本有钉子断言）。
"""

from __future__ import annotations

import os

# ---- 宿主↔Python marker 协议（原 mutation/killbail.py 逐字节搬移）----

BAIL_MARKER = "GQT_KILL_BAIL"
DIRECT_SCRIPTS_MARKER = "GQT_DIRECT_SCRIPTS"
# SEE-1606 §SPEC-P2-R1：基线红测试物理跳过 marker（宿主从 collector 移除
# 红测试后打点；Python 分类侧据此区分「干净批次」与「跑过但不算」）。
SKIP_RED_MARKER = "GQT_SKIP_RED"
# SEE-1610 §SPEC-IMPL：test 级 allowlist 过滤 marker（宿主物理保留
# allowlist 命中测试后打点；kept/removed/whole 供 §SPEC-JSON 披露对账）。
TEST_FACE_MARKER = "GQT_TEST_FACE"

# 顺序执行 chunk 大小：性能门实测（SEE-1606 DoD）——per-script 逐脚本调
# 用 `_test_the_scripts([i])` 的固定开销 ~0.46s/次，286 脚本宽面幸存腿
# 210.9s vs 现状 78.5s（2.69×）不达标；C=32 时幸存腿开销 ≈ (N/C)×0.46
# （286→9 次 ≈ +5%，落 A/A 噪声带内），被杀腿至多多跑 C-1 个脚本。
KILL_BAIL_CHUNK = 32
DEFAULT_BAIL_CHUNK = KILL_BAIL_CHUNK
ENV_BAIL_CHUNK = "GQT_MUTATION_BAIL_CHUNK"

# SEE-1615 §SPEC-HANG：直驱宿主挂起守卫（脚本清单不可加载 fail-fast +
# chunk 等待上限有界）。等待上限 env 可配，默认 120s——600s 级等待等于
# 实际挂起（KOL 实测腿内 GUT 正常 2s；不可加载脚本时 end_run 永不发射）。
ENV_HOST_WAIT = "GQT_MUTATION_HOST_WAIT_MS"
DEFAULT_HOST_WAIT_MS = 120000
SCRIPTS_FAIL_MARKER = "GQT_DIRECT_SCRIPTS_FAIL"
# §SPEC-019（K-1）：直驱宿主的本组 GUT 实际耗时单行 marker。
TIMING_MARKER = "GQT_GUTTIMING"
HOST_HUNG_MARKER = "GQT_HOST_HUNG"


def host_wait_env_ms() -> "int | None":
    """§SPEC-019（K-R11）：环境变量原始值——未设/非法 → None（调用方可
    与缺省 120000 区分，让按选面推导有机会生效）；显式参数仍优先。"""
    raw = os.environ.get(ENV_HOST_WAIT, "").strip()
    try:
        v = int(raw)
        return v if v > 0 else None
    except (TypeError, ValueError):
        return None


def resolve_host_wait_ms(flag: int | None = None) -> int:
    """直驱宿主 chunk 等待上限：显式 > env 正整数 > 默认 120s。"""
    if flag is not None and int(flag) > 0:
        return int(flag)
    raw = os.environ.get(ENV_HOST_WAIT, "").strip()
    try:
        v = int(raw)
        return v if v > 0 else DEFAULT_HOST_WAIT_MS
    except (TypeError, ValueError):
        return DEFAULT_HOST_WAIT_MS


def resolve_bail_chunk(flag: int | None = None) -> int:
    """顺序执行 chunk 大小：显式 > env 正整数 > 默认 32（非法值诚实回落）。"""
    if flag is not None and int(flag) > 0:
        return int(flag)
    raw = os.environ.get(ENV_BAIL_CHUNK, "").strip()
    try:
        v = int(raw)
        return v if v > 0 else DEFAULT_BAIL_CHUNK
    except (TypeError, ValueError):
        return DEFAULT_BAIL_CHUNK


# ---- cold 一次性直驱宿主的顺序执行原语（原 mutation/directdrive.py，
# 字面量与 marker 替换链逐字节不动；worker 宿主经 WORKER_HOST_GD 组装本段）----

SEQUENTIAL_RUNNER_GD = r"""
# SEE-1615 §SPEC-HANG：执行前脚本清单可加载校验——wrapper/其 extends 目标
# 缺失时 GUT end_run 永不发射，等待将烧满上限（KOL 实测挂起）；不可加载即
# 具名 fail-fast（统一 marker → Python 侧具名 run_error）。
signal _chunk_settled


# SEE-1615 §SPEC-EVWAIT：end_run 回调栈内禁止 disconnect/free(gut)——
# 经 Object.call_deferred 推迟到 idle 帧再 emit 恢复协程（Signal 类型无
# call_deferred 成员，KOL 实测宿主解析失败）。
func _finish_chunk(end_fired: bool) -> void:
	_chunk_settled.emit()


func _gqt_verify_scripts(scripts: Array) -> String:
	# KOL 实测：parse-error wrapper（extends 目标缺失）load() 返回非 null
	# 但 can_instantiate()==false——两者都必须检出，否则 GUT 收集期挂起。
	for s in scripts:
		var res = load(String(s))
		if res == null or not res.can_instantiate():
			return String(s)
	return ""


func _gqt_first_new_failure(names: Array, baseline: Array) -> String:
	for n in names:
		if not baseline.has(String(n)):
			return String(n)
	return ""


func _gqt_script_fail_names(gut: Node, script_index: int) -> Array:
	var names: Array = []
	var scripts: Array = gut._test_collector.get_scripts()
	if script_index < 0 or script_index >= scripts.size():
		return names
	for t in scripts[script_index].tests:
		if t.was_run and t.is_failing():
			names.append(String(t.name))
	return names


func _gqt_chunk_fail_names(gut: Node, from_i: int, to_i: int) -> Array:
	var names: Array = []
	for i in range(from_i, to_i):
		names.append_array(_gqt_script_fail_names(gut, i))
	return names


# SEE-1606 §SPEC-P3：脚本顺序分 chunk 执行 + 新增失败早停。同一 Gut 实例
# 逐 chunk `_test_the_scripts(indices)`（多索引一次调用 = 与一次跑全部的
# legacy 语义同构，仅 chunk 间插新增失败检查）；collector 跨调用累积
# （GUT _init_run 不清 collector）。chunk 由调用方 cfg/req 注入（Python
# 侧 killbail.resolve_bail_chunk 单点解析；默认 32 = SEE-1606 性能门口径）。
func _gqt_run_scripts_sequential(gut: Node, scripts: Array,
		baseline_failures: Array, per_script_timeout_ms: int,
		chunk: int) -> Dictionary:
	var _gut_ms_started := Time.get_ticks_msec()
	var out := {"scripts_run": 0, "scripts_total": scripts.size(),
		"bail": false, "bail_at": -1, "bail_new_failure": "",
		"pass": 0, "fail": 0, "hung": false}
	var total := scripts.size()
	var start := 0
	while start < total and not bool(out["hung"]):
		var stop := mini(start + chunk, total)
		var idxs: Array = []
		for i in range(start, stop):
			idxs.append(i)
		# SEE-1615 §SPEC-EVWAIT：事件等待 + 一次性超时事件（无轮询）——
		# end_run 信号与超时事件同汇 _chunk_settled，语义与 HANG 判定不变。
		# hung ⟺ not end（MEDIUM-1 同帧边界：end_run 与 cap 超时同帧先后
		# 触发时按 end 优先判定，不误报 hung）。
		var settled := {"end": false}
		# on_end 由 end_run 发射栈内调用——经 Object.call_deferred 推迟出
		# 派发栈（Signal 无 call_deferred 成员；KOL 实测同步恢复会在信号
		# 派发中 disconnect/free(gut) → 锁定崩溃 → resp 永不写）
		var on_end := func() -> void:
			settled["end"] = true
			call_deferred("_finish_chunk", true)
		gut.end_run.connect(on_end)
		var cap := create_timer(per_script_timeout_ms / 1000.0)
		var on_cap := func() -> void:
			call_deferred("_finish_chunk", false)
		cap.timeout.connect(on_cap)
		gut._test_the_scripts(idxs)
		await _chunk_settled
		gut.end_run.disconnect(on_end)
		cap.timeout.disconnect(on_cap)
		if not settled["end"]:
			out["hung"] = true
			print("@HUNG@ waited_ms=" + str(per_script_timeout_ms)
				+ " scripts_run=" + str(out["scripts_run"])
				+ "/" + str(out["scripts_total"]))
			break
		out["scripts_run"] = stop
		out["pass"] = int(out["pass"]) + gut.get_pass_count()
		out["fail"] = int(out["fail"]) + gut.get_fail_count()
		var names := _gqt_chunk_fail_names(gut, start, stop)
		var new_failure := _gqt_first_new_failure(names, baseline_failures)
		var allow_bail: bool = bool(Engine.get_meta("gqt_allow_bail", true))
		if allow_bail and new_failure != "":
			out["bail"] = true
			out["bail_at"] = start
			out["bail_new_failure"] = new_failure
			print("@BAIL@ scripts=" + str(stop) + "/"
				+ str(out["scripts_total"]) + " new_fail=" + new_failure)
			break
		start = stop
	out["gut_ms"] = Time.get_ticks_msec() - _gut_ms_started
	print("@SCRIPTS@=" + str(out["scripts_run"])
		+ "/" + str(out["scripts_total"]) + " bail=" + str(out["bail"]))
	return out


func _gqt_skip_red_tests(gut: Node, red_tests: Array) -> Dictionary:
	# SEE-1606 §SPEC-P2-R1 + D2：基线红测试从 collector 物理移除。身份 =
	# 脚本归属 + 测试名（red_tests 元素 "script_path::test_name"）——
	# 绝不按裸测试名跨脚本删除（D2：同名绿测是合法 killer）。仅命中
	# 脚本与名都匹配的测试；未命中的请求对如实计数披露。
	var out := {"requested": red_tests.size(), "marked": 0, "names": []}
	if red_tests.is_empty():
		return out
	var wanted := {}
	for pair in red_tests:
		# cfg JSON 往返后 pair 为 Array [script, name]（不再含 "::" 字面量）。
		if typeof(pair) == TYPE_ARRAY and pair.size() == 2:
			var sid := String(pair[0])
			var tname := String(pair[1])
			wanted[sid] = (wanted.get(sid, []) as Array)
			(wanted[sid] as Array).append(tname)
		elif typeof(pair) == TYPE_STRING:
			var parts := String(pair).split("::", true, 1)
			if parts.size() == 2:
				wanted[parts[0]] = (wanted.get(parts[0], []) as Array)
				(wanted[parts[0]] as Array).append(parts[1])
	var scripts: Array = gut._test_collector.get_scripts()
	for s in scripts:
		var script_id := String(s.path)
		var base := String(s.path).get_file()
		var names: Array = (wanted.get(script_id, [])
			+ wanted.get(base, [])) as Array
		if names.is_empty():
			continue
		var kept: Array = []
		for t in s.tests:
			if names.has(String(t.name)):
				out["marked"] = int(out["marked"]) + 1
				if out["names"].size() < 5:
					out["names"].append(base + "::" + String(t.name))
			else:
				kept.append(t)
		s.tests = kept
	print("@SKIPRED@ marked=" + str(out["marked"]) + " requested="
		+ str(out["requested"]) + " names=" + ",".join(out["names"]))
	return out


# SEE-1610 §SPEC-IMPL：test 级 allowlist 物理过滤（skip_red 的逆语义）。
# allow 元素 [script_id_or_basename, test_name]；test_name=="*" = 整脚本保留
# （script 车道语义，before_all 等脚本级触达不可 test 级收窄）。未命中脚本
# 的测试全部物理移除；kill 判定仍由差集语义完成（marker 只作披露对账）。
func _gqt_allow_tests(gut: Node, allow: Array,
		red_pairs: Array = []) -> Dictionary:
	# SEE-1610 D1/L1：requested/kept/removed 以「对」为账（L1 闭合桶）——
	# matched = 命中 collector 的对数；overlap_red = 其中已被 skip_red 物理
	# 移除（先删后留的重叠）的对数；stale = 其余未命中（陈旧/改名）。
	var out := {"requested": allow.size(), "kept": 0, "removed": 0,
		"whole": 0, "matched_pairs": 0, "overlap_red": 0}
	if allow.is_empty():
		return out
	var wanted := {}
	var red_names := {}
	for rp in red_pairs:
		if typeof(rp) == TYPE_ARRAY and rp.size() == 2:
			red_names[String(rp[0]) + "::" + String(rp[1])] = true
	for pair in allow:
		if typeof(pair) == TYPE_ARRAY and pair.size() == 2:
			var sid := String(pair[0])
			var tname := String(pair[1])
			wanted[sid] = (wanted.get(sid, []) as Array)
			(wanted[sid] as Array).append(tname)
	var scripts: Array = gut._test_collector.get_scripts()
	for s in scripts:
		var script_id := String(s.path)
		var base := String(s.path).get_file()
		var names: Array = (wanted.get(script_id, [])
			+ wanted.get(base, [])) as Array
		if names.is_empty():
			out["removed"] = int(out["removed"]) + s.tests.size()
			s.tests = []
			continue
		if names.has("*"):
			out["kept"] = int(out["kept"]) + s.tests.size()
			out["whole"] = int(out["whole"]) + 1
			out["matched_pairs"] = int(out["matched_pairs"]) + names.size()
			continue
		var kept: Array = []
		for t in s.tests:
			if names.has(String(t.name)):
				kept.append(t)
				out["matched_pairs"] = int(out["matched_pairs"]) + 1
		out["kept"] = int(out["kept"]) + kept.size()
		out["removed"] = int(out["removed"]) + (s.tests.size() - kept.size())
		s.tests = kept
	# 未命中对：区分「红测重叠（skip_red 已物理移除）」与陈旧/改名
	var unmatched := int(out["requested"]) - int(out["matched_pairs"])
	if unmatched > 0:
		for sid in wanted:
			for tname in wanted[sid]:
				if tname == "*":
					continue
				if red_names.has(String(sid) + "::" + String(tname)):
					out["overlap_red"] = int(out["overlap_red"]) + 1
	print("@TESTFACE@ requested=" + str(out["requested"]) + " kept="
		+ str(out["kept"]) + " removed=" + str(out["removed"])
		+ " whole=" + str(out["whole"]) + " matched="
		+ str(out["matched_pairs"]) + " overlap_red="
		+ str(out["overlap_red"]))
	return out
""".replace("@BAIL@", BAIL_MARKER).replace("@SCRIPTS@", DIRECT_SCRIPTS_MARKER).replace("@SKIPRED@", SKIP_RED_MARKER).replace("@TESTFACE@", TEST_FACE_MARKER).replace("@SCRIPTSFAIL@", SCRIPTS_FAIL_MARKER).replace("@HUNG@", HOST_HUNG_MARKER).replace("@GUTTIMING@", TIMING_MARKER)


# ---- 引擎侧常驻宿主（原 mutation/worker_session.py；R-C 硬序逐腿执行 +
# 文件会合协议。reload 原语 = CACHE_MODE_IGNORE（强制读盘）+ REPLACE（落
# 缓存）；腿末回报 loaded-source sha1（静态哈希门）/ user:// 树 / 连接指纹）----

WORKER_HOST_GD = r"""extends SceneTree

signal _leg_settled


# SEE-1615 §SPEC-EVWAIT：end_run 回调栈内禁止 disconnect/free(gut)——经
# Object.call_deferred 推迟到 idle 帧再 emit（Signal 无 call_deferred）。
func _finish_leg(end_fired: bool) -> void:
	_leg_settled.emit()

const WORK := "res://.gqt-worker/"
const REQ := WORK + "req.json"
const RESP_TMP := WORK + "resp.tmp"
const RESP := WORK + "resp.json"
const STOP := WORK + "stop"


func _init() -> void:
	# SEE-1615 §SPEC-EVWAIT：一次性 100ms 超时事件（非轮询）
	await create_timer(0.1).timeout
	DirAccess.make_dir_recursive_absolute(ProjectSettings.globalize_path(WORK))
	_touch_boot()
	while not FileAccess.file_exists(STOP):
		if FileAccess.file_exists(REQ):
			var req = JSON.parse_string(FileAccess.get_file_as_string(REQ))
			DirAccess.remove_absolute(ProjectSettings.globalize_path(REQ))
			if typeof(req) == TYPE_DICTIONARY:
				await _run_leg(req)
		await create_timer(0.01).timeout
	quit(0)


func _touch_boot() -> void:
	var f := FileAccess.open(WORK + "boot", FileAccess.WRITE)
	f.store_string("1")
	f = null


func _run_leg(req: Dictionary) -> void:
	var leg := int(req.get("leg", 0))
	var target_res := String(req["target_res"])
	var expected := String(req.get("mutant_sha256", ""))
	var members: Array = req.get("closure", [])
	_wipe_user()
	print("GQT_WORKER_LEG_BEGIN ", leg)
	var resp := {"leg": leg, "hash_ok": false, "reload": {},
		"source_sha": {}, "autoload_in_closure": [], "gut_ran": false,
		"pass": 0, "fail": 0}
	resp["hash_ok"] = _file_sha256(target_res) == expected
	resp["autoload_in_closure"] = _autoload_intersection(members)
	var all_ok := true
	var t_reload := Time.get_ticks_msec()
	for res in members:
		var member := String(res)
		# reload 集只含 .gd（compile-time 绑定唯一载体）；场景持有成员已被
		# 路由器 closure_scene_cached 谓词排除出 worker 通道（R-DW4 Owner
		# 裁决：PackedScene 缓存持有加载时脚本对象，腿间重置不可达）。
		if not member.ends_with(".gd"):
			continue
		var rc := _reload_member(member)
		if rc == 0:
			var scr = load(member)
			if scr != null:
				# D-DVP：软编译失败族——语法可解析但 Godot 编译拒绝的变异体
				# （can_instantiate=false）。与冷通道 beacon-invalid 同语义：
				# 目标成员 44 = 按位点 invalid（会话继续，编译失败不执行任何
				# 代码、不污染会话态）；非目标成员 44 = 原件自身状态，仅记录。
				if not scr.can_instantiate():
					rc = 44
				else:
					resp["source_sha"][member] = scr.source_code.sha1_text()
		resp["reload"][member] = rc
		if rc != 0:
			all_ok = false
	resp["timings"] = {"reload_ms": Time.get_ticks_msec() - t_reload}
	var t_gut := 0
	if bool(resp["hash_ok"]) and all_ok and resp["autoload_in_closure"].is_empty():
		t_gut = Time.get_ticks_msec()
		var gut: Node = load("res://addons/gut/gut.gd").new()
		get_root().add_child(gut)
		# 直驱对齐 GutRunner.run_tests 预跑面（D-W2 模式分歧根因）：error_tracker
		# 必须注册为 OS logger 才能捕获 push_warning/push_error——缺注册时
		# warning 断言全数假失败（KOL 真实套件实测坐实，与 gut_cmdln 判定分裂）。
		# headless pause 跳过选项与 GutRunner.is_headless 分支同款。
		var GutUtils = load("res://addons/gut/utils.gd")
		var GutErrorTracker = load("res://addons/gut/error_tracker.gd")
		GutErrorTracker.register_logger(GutUtils.get_error_tracker())
		# SEE-1738 CR-H2：报错跟踪器是进程级单例、GUT 从不清空——常驻宿主
		# 一个进程跑多条腿，不清空时本腿的测试会被前面腿的报错判失败
		# （GUT 自己的 should_test_fail_from_errors），失败名差集因此假击杀。
		# 腿起点清空：GUT 判定只看本腿产生的报错；腿内跨 chunk 仍累积（同
		# 腿语义，同一测试在腿内只跑一次）。
		GutUtils.get_error_tracker().errors.clear()
		gut._ignore_pause_before_teardown = true
		# SEE-1806 批 6：当前测试标记（req.mark_current_test 时连
		# GUT 9.6 五信号维护三键 metas；mutation 腿不带键零变化）。
		var mark_on := bool(req.get("mark_current_test", false))
		if mark_on:
			_gqt_mark_connect(gut)
		var scripts: Array = req.get("tests_scripts", [])
		# SEE-1728 工作项 A：gut run 常驻请求（req.drop_unloadable）预检命中
		# 时把装载不了的脚本剔出执行清单（resp.scripts_dropped 回传），其余
		# 照常执行——与冷通道 GUT 自跳坏脚本同口径。剔出 ≠ 放行进 GUT 收集
		# （挂起守卫保留：load() 非 null 但 can_instantiate()==false 的包装
		# 脚本仍拦在收集期之前，SEE-1615 §SPEC-HANG 形态不回退）。mutation
		# 腿（键缺省 false）保持具名 fail-fast 拒片语义不变。
		var kept_scripts: Array = []
		var drop_mode := bool(req.get("drop_unloadable", false))
		var dropped_scripts: Array = []
		if drop_mode:
			for s in scripts:
				var probe = load(String(s))
				if probe == null or not probe.can_instantiate():
					dropped_scripts.append(String(s))
				else:
					kept_scripts.append(String(s))
			resp["scripts_dropped"] = dropped_scripts
		else:
			# SEE-1615 §SPEC-HANG：清单不可加载 → 具名 fail-fast（会话致命，
			# 后续冷腿同源 fail-fast → 统一具名 run_error）
			var bad_script: String = _gqt_verify_scripts(scripts)
			if bad_script != "":
				print("@SCRIPTSFAIL@ path=" + bad_script)
				quit(5)
				return
			kept_scripts = scripts
		var baseline_names: Array = req.get("baseline_failures", [])
		var skip_tests: Array = req.get("skip_red_tests", [])
		for s2 in kept_scripts:
			# D1 根因修复：顺序分支此前从未 add_script——collector 为空，
			# _test_the_scripts 越界中断且 end_run 永不发射 → 腿挂死。
			gut.add_script(String(s2))
		if scripts.size() > 0:
			if kept_scripts.size() > 0:
				# SEE-1606 §SPEC-P3 路线 A：脚本顺序执行 + 新增失败早停
				#（同一 Gut 实例，语义与一次跑全部一致，仅在 chunk 间插检查）。
				var skip_out: Dictionary = await _gqt_skip_red_tests(
					gut, skip_tests)
				resp["skip_red"] = skip_out
				# SEE-1610 §SPEC-IMPL：test 级 allowlist（skip_red 后、执行前）。
				var allow_out: Dictionary = await _gqt_allow_tests(
					gut, req.get("allow_tests", []),
					req.get("skip_red_tests", []))
				resp["allow"] = allow_out
				# B06c U1 禁 bail 路径经 Engine meta 传递，保持原函数签名契约不变；
				# 旧 req 不带 allow_bail 键 -> 恒 true（与历史逐字行为一致）。
				Engine.set_meta("gqt_allow_bail", bool(req.get("allow_bail", true)))
				var seq: Dictionary = await _gqt_run_scripts_sequential(
					gut, kept_scripts, baseline_names,
					int(req.get("host_wait_ms", 120000)),
					int(req.get("bail_chunk", 32)))
				resp["gut_ran"] = not bool(seq["hung"])
				# 仅新禁 bail 路径（req 显式 allow_bail=false）：宿主内 chunk
				# 超时如实标 dir_capped，供标准包装层映射 timeout 而非 not_run；
				# 旧路径不写此键，mutation 分类零变化。
				if not bool(req.get("allow_bail", true)) and bool(seq["hung"]):
					resp["dir_capped"] = true
				resp["pass"] = int(seq["pass"])
				resp["fail"] = int(seq["fail"])
				# SEE-1623 H1：实际执行的测试数随腿回传——0 = 选面收集为空，
				# 判定面按无运行流 fail-close（不得假 survived）。
				resp["tests_ran"] = int(seq.get("pass", 0)) + int(seq.get("fail", 0))
				resp["bail"] = {"scripts_run": int(seq["scripts_run"]),
					"scripts_total": int(seq["scripts_total"]),
					"bail": bool(seq["bail"]), "bail_at": int(seq["bail_at"]),
					"new_failure": String(seq["bail_new_failure"])}
			else:
				# SEE-1728 工作项 A「等价情形」：执行清单剔空 = 这些脚本
				# 从不在选面里——不进 GUT（零测试，冷通道同形态 fail-close）
				resp["gut_ran"] = false
				resp["tests_ran"] = 0
		else:
			_add_tests(gut, String(req.get("tests_glob", "res://tests/")),
				bool(req.get("tests_recurse", false)))
			var skip_out: Dictionary = await _gqt_skip_red_tests(
				gut, skip_tests)
			resp["skip_red"] = skip_out
			var allow_out2: Dictionary = await _gqt_allow_tests(
				gut, req.get("allow_tests", []),
				req.get("skip_red_tests", []))
			resp["allow"] = allow_out2
			# SEE-1615 §SPEC-EVWAIT：事件等待 + 一次性超时事件（无轮询）
			# §SPEC-021：目录面上限吃 req.dir_wait_ms（旧协议缺省回退 60s
			# 保留），由 Python 侧与会话超时同源派生下发；超线回传具名证据
			# （dir_capped + 实际上限值），end 与 cap 同帧时 end 优先
			# （on_end 先置位——cap 证据只在 gut_ran=false 时参与判定）。
			var done := {"end": false}
			var capped := {"hit": false}
			var dir_wait_ms := int(req.get("dir_wait_ms", 60000))
			# on_end 由 end_run 发射栈内调用——经 Object.call_deferred 推迟
			# 出派发栈（同 directdrive；Signal 无 call_deferred 成员）
			var on_end := func() -> void:
				done["end"] = true
				call_deferred("_finish_leg", true)
			gut.end_run.connect(on_end)
			var cap := create_timer(float(dir_wait_ms) / 1000.0)
			var on_cap := func() -> void:
				capped["hit"] = true
				call_deferred("_finish_leg", false)
			cap.timeout.connect(on_cap)
			gut.test_scripts()
			await _leg_settled
			gut.end_run.disconnect(on_end)
			cap.timeout.disconnect(on_cap)
			resp["gut_ran"] = done["end"]
			if capped["hit"]:
				resp["dir_capped"] = true
				resp["dir_wait_ms"] = dir_wait_ms
			resp["pass"] = gut.get_pass_count()
			resp["fail"] = gut.get_fail_count()
			# SEE-1623 H1：0 收集（-gdir 不递归等形态）时 end_run 照常
			# 发射、pass/fail 恒 0——必须以 ran 数区分「全绿」与「没跑」。
			resp["tests_ran"] = int(gut.get_test_count())
		# 测试级计数（SEE-1706 §SPEC-003 对拍口径）：与 GUT Run Summary 的
		# Tests / Passing Tests / Failing Tests 同源——逐脚本的
		# get_ran_test_count / get_passing_test_count /
		# get_failing_test_count 求和（pending 单列，故 tests_ran 可能比
		# pass+fail 大一个 pending/risky 档）。既有 pass / fail /
		# tests_ran 的语义**逐位不变**（mutation 消费断言级字段），本段
		# 只**新增**字段，不改任何既有值。
		var t_ran := 0
		var t_pass := 0
		var t_fail := 0
		var t_pending := 0
		for s in gut.get_test_collector().scripts:
			t_ran += int(s.get_ran_test_count())
			t_pass += int(s.get_passing_test_count())
			t_fail += int(s.get_failing_test_count())
			t_pending += int(s.get_pending_count())
		resp["test_ran_count"] = t_ran
		resp["test_pass_count"] = t_pass
		resp["test_fail_count"] = t_fail
		resp["test_pending_count"] = t_pending
		if mark_on:
			_gqt_mark_disconnect(gut)
		get_root().remove_child(gut)
		gut.free()
	resp["timings"]["gut_ms"] = Time.get_ticks_msec() - t_gut
	resp["user_files"] = _user_files()
	resp["connections"] = _connection_fingerprint()
	print("GQT_WORKER_LEG_END ", leg, " pass=", resp["pass"],
		" fail=", resp["fail"], " gut_ran=", resp["gut_ran"],
		" hash_ok=", resp["hash_ok"], " reload_ok=", all_ok)
	_emit_resp(resp)


func _emit_resp(resp: Dictionary) -> void:
	var f := FileAccess.open(RESP_TMP, FileAccess.WRITE)
	f.store_string(JSON.stringify(resp))
	f = null
	DirAccess.rename_absolute(ProjectSettings.globalize_path(RESP_TMP),
		ProjectSettings.globalize_path(RESP))


func _reload_member(res: String) -> int:
	var probe = ResourceLoader.load(res, "", ResourceLoader.CACHE_MODE_IGNORE)
	if probe == null:
		return 43
	var replaced = ResourceLoader.load(res, "", ResourceLoader.CACHE_MODE_REPLACE)
	return 0 if replaced != null else 43


func _wipe_user() -> void:
	# 腿间 user:// 清场：冷通道每 mutant 一个全新进程（user:// 天然干净），
	# worker 常驻进程须逐腿恢复同一基线，否则上一腿的存档/缓存文件污染
	# 下一腿判定（D-W2 残留逃逸面之一；目录本身为本次 run 私有，清场安全）。
	var dir := DirAccess.open("user://")
	if dir == null:
		return
	for fname in dir.get_files():
		dir.remove(fname)
	for subname in dir.get_directories():
		_wipe_user_recursive("user://" + subname + "/")


func _wipe_user_recursive(path: String) -> void:
	var dir := DirAccess.open(path)
	if dir == null:
		return
	for fname in dir.get_files():
		dir.remove(path + fname)
	for subname in dir.get_directories():
		_wipe_user_recursive(path + subname + "/")
	dir.remove(path.trim_suffix("/"))


func _file_sha256(res: String) -> String:
	var bytes := FileAccess.get_file_as_bytes(res)
	if bytes.is_empty():
		return ""
	var ctx := HashingContext.new()
	ctx.start(HashingContext.HASH_SHA256)
	ctx.update(bytes)
	return ctx.finish().hex_encode()


func _autoload_intersection(members: Array) -> Array:
	var autoload_paths := {}
	for prop in ProjectSettings.get_property_list():
		var pname := String(prop.get("name", ""))
		if pname.begins_with("autoload/"):
			var value := String(ProjectSettings.get_setting(pname))
			autoload_paths[value.trim_prefix("*")] = true
	var hits := []
	for res in members:
		if autoload_paths.has(String(res)):
			hits.append(String(res))
	return hits


func _add_tests(gut: Node, tests_glob: String, recurse := false) -> void:
	if tests_glob.ends_with(".gd"):
		gut.add_script(tests_glob)
	else:
		# SEE-1627：GUT 9.6 `add_directory`「Does not look in sub
		# directories」；full 审计面须先置 `include_subdirectories`
		# （= 冷通道 `-ginclude_subdirs` 的引擎侧等价物，见 gut.gd
		# `_get_files`）。显式目录保持非递归。
		gut.include_subdirectories = recurse
		gut.add_directory(tests_glob)


func _user_files() -> Array:
	var out := []
	_walk_user("user://", out, 0)
	out.sort()
	return out


func _walk_user(path: String, out: Array, depth: int) -> void:
	if depth > 8:
		return
	var dir := DirAccess.open(path)
	if dir == null:
		return
	for fname in dir.get_files():
		out.append(path + fname)
	for sub in dir.get_directories():
		_walk_user(path + sub + "/", out, depth + 1)


# SEE-1806 批 6：当前测试标记（非插桩运行的「当前测试」读法与
# 归属钩子同一三键协议：slot>0 -> registry[slot-1]，窗口外 0）。
var _gqt_mark_reg: Array = []
var _gqt_mark_idx: Dictionary = {}
var _gqt_mark_script_key: String = ""  # 当前脚本 res 路径（键组装用）

func _gqt_mark_connect(gut: Node) -> void:
	Engine.set_meta("gqt_cov_ctx_registry", _gqt_mark_reg)
	Engine.set_meta("gqt_cov_slot", 0)
	Engine.set_meta("gqt_cov_phase", 0)
	gut.start_script.connect(_on_mark_start_script)
	gut.start_test.connect(_on_mark_start_test)
	gut.end_test.connect(_on_mark_end_test)
	gut.end_script.connect(_on_mark_end_script)
	gut.end_run.connect(_on_mark_end_run)

func _gqt_mark_disconnect(gut: Node) -> void:
	gut.start_script.disconnect(_on_mark_start_script)
	gut.start_test.disconnect(_on_mark_start_test)
	gut.end_test.disconnect(_on_mark_end_test)
	gut.end_script.disconnect(_on_mark_end_script)
	gut.end_run.disconnect(_on_mark_end_run)
	Engine.set_meta("gqt_cov_slot", 0)
	_gqt_mark_reg.clear()
	_gqt_mark_idx.clear()
	_gqt_mark_script_key = ""

func _gqt_mark_register(key: String) -> int:
	if _gqt_mark_idx.has(key):
		return int(_gqt_mark_idx[key])
	var idx: int = _gqt_mark_reg.size()
	_gqt_mark_reg.append(key)
	_gqt_mark_idx[key] = idx
	return idx

func _on_mark_start_script(coll_script) -> void:
	# 批 6 窄修裁定：slot 只在测试体内 >0（test\t<res>::<name>），体外
	#（before_all/after_all、测试之间、脚本之间）一律 0；phase 同窗
	#（0 体外 / 1 体内），不作外部契约。
	var sPath: String = str(coll_script.path)
	if sPath.is_empty():
		sPath = str(coll_script.get_filename_and_inner())
	_gqt_mark_script_key = sPath
	Engine.set_meta("gqt_cov_slot", 0)
	Engine.set_meta("gqt_cov_phase", 0)

func _on_mark_start_test(test_name) -> void:
	var key: String = "test\t" + _gqt_mark_script_key
	Engine.set_meta("gqt_cov_slot", _gqt_mark_register(
			key + "::" + str(test_name)) + 1)
	Engine.set_meta("gqt_cov_phase", 1)

func _on_mark_end_test() -> void:
	Engine.set_meta("gqt_cov_slot", 0)
	Engine.set_meta("gqt_cov_phase", 0)

func _on_mark_end_script() -> void:
	Engine.set_meta("gqt_cov_slot", 0)
	Engine.set_meta("gqt_cov_phase", 0)

func _on_mark_end_run() -> void:
	Engine.set_meta("gqt_cov_slot", 0)
	Engine.set_meta("gqt_cov_phase", 0)


func _connection_fingerprint() -> Array:
	var out := []
	_walk_connections(get_root(), out, 0)
	out.sort()
	return out


func _walk_connections(node: Node, out: Array, depth: int) -> void:
	if depth > 6 or out.size() > 500:
		return
	var script = node.get_script()
	var owner_id := ""
	if script != null:
		owner_id = String(script.resource_path)
	if owner_id == "":
		owner_id = node.get_class()
	for sig in node.get_signal_list():
		var sig_name := String(sig.get("name", ""))
		for conn in node.get_signal_connection_list(sig_name):
			var cb: Callable = conn.get("callable")
			out.append([owner_id, sig_name, String(cb.get_method())])
	for child in node.get_children():
		_walk_connections(child, out, depth + 1)
""".replace("@SCRIPTSFAIL@", SCRIPTS_FAIL_MARKER) + SEQUENTIAL_RUNNER_GD
