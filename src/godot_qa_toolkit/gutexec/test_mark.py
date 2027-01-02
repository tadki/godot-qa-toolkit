"""SEE-1806 批 6 §范围 8：非插桩运行的「当前测试」标记。

- 载体沿用归属钩子的三键协议（``gqt_cov_slot`` / ``gqt_cov_ctx_registry``
  / ``gqt_cov_phase``），不改 ``measurement/probe_templates`` 的钩子；
- 新钩子只连 GUT 9.6 的五个信号：``start_script``/``start_test`` 各带
  1 个参数，``end_test``/``end_script``/``end_run`` 不带参数，回调签名
  与信号一致；
- ``stage`` 上下文管理器：每运行写唯一文件
  ``res://addons/gqt_test_mark_<run_id>.gd``（真机探针未取得有效结论，
  位置按计划兜底取 addons + finally 清理；QA 真机用例终验），结束时只
  删自己创建的文件（含同名 ``.uid`` 边车若引擎生成）；
- 开关 ``mark_current_test`` 是 ``RunRequest``/``LegSpec`` 的布尔字段，
  缺省关闭；关闭时调用方 argv 与工程树逐字节不变。

依赖：仅标准库（不入 measurement / attrmap 域）。"""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from pathlib import Path

# 三键协议（与归属钩子同一读法：slot>0 → registry[slot-1] = "kind\tidentity"）
MARK_META_SLOT = "gqt_cov_slot"
MARK_META_REGISTRY = "gqt_cov_ctx_registry"
MARK_META_PHASE = "gqt_cov_phase"

MARK_RELPATH_TEMPLATE = "addons/gqt_test_mark_{run_id}.gd"
MARK_ARGV_KEY = "-gpre_run_script"


def new_run_id() -> str:
    """每运行唯一 id（文件唯一性来源；两运行互不干扰判据）。"""
    return uuid.uuid4().hex


def hook_res_path(run_id: str) -> str:
    return "res://" + MARK_RELPATH_TEMPLATE.format(run_id=run_id)


def argv_with_hook(script_args: list, res_path: str) -> list:
    """GUT argv 插键：首个 ``-gexit`` 前插入；无 ``-gexit`` 则追加
    （与冷通道 ``extra_argv`` 的后置形态同一解析面）。"""
    out = list(script_args)
    entry = f"{MARK_ARGV_KEY}={res_path}"
    if "-gexit" in out:
        out.insert(out.index("-gexit"), entry)
    else:
        out.append(entry)
    return out


def hook_fs_path(project_root: str, run_id: str) -> Path:
    return Path(project_root) / MARK_RELPATH_TEMPLATE.format(run_id=run_id)


TEST_MARK_HOOK_GD = '''extends "res://addons/gut/hook_script.gd"
# qa-toolkit current-test mark hook (SEE-1806 batch6, non-instrumented runs).
# Ruling (batch6 rework): gqt_cov_slot is >0 ONLY inside a test body,
# pointing at registry[slot-1] = "test\t<res script>::<test name>";
# it is 0 everywhere else (before_all/after_all, between tests, between
# scripts). gqt_cov_phase follows the same windows (0 outside, 1 in
# body) -- maintained for parity, not an external contract. Three key
# names are shared with the attribution hook; that hook is unchanged.
# Signals are GUT 9.6: start_script(coll), start_test(name),
# end_test/end_script/end_run (no args).
var _gqt_reg: Array = []
var _gqt_idx: Dictionary = {}
var _gqt_script_path: String = ""

func run() -> void:
	Engine.set_meta("gqt_cov_ctx_registry", _gqt_reg)
	Engine.set_meta("gqt_cov_slot", 0)
	Engine.set_meta("gqt_cov_phase", 0)
	var _hb_log := OS.get_environment("GQT_CSV_READ_LOG")
	if not _hb_log.is_empty():
		var _hb_f := FileAccess.open(_hb_log, FileAccess.READ_WRITE)
		if _hb_f == null:
			_hb_f = FileAccess.open(_hb_log, FileAccess.WRITE)
		else:
			_hb_f.seek_end()
		if _hb_f != null:
			_hb_f.store_line(JSON.stringify(
					{"heartbeat": "test_mark", "pid": OS.get_process_id()}))
			_hb_f.close()
	if gut != null:
		gut.start_script.connect(_on_start_script)
		gut.start_test.connect(_on_start_test)
		gut.end_test.connect(_on_end_test)
		gut.end_script.connect(_on_end_script)
		gut.end_run.connect(_on_end_run)

func _gqt_register(key: String) -> int:
	if _gqt_idx.has(key):
		return int(_gqt_idx[key])
	var idx: int = _gqt_reg.size()
	_gqt_reg.append(key)
	_gqt_idx[key] = idx
	return idx

func _on_start_script(coll_script) -> void:
	var sPath: String = str(coll_script.path)
	if sPath.is_empty():
		sPath = str(coll_script.get_filename_and_inner())
	_gqt_script_path = sPath
	Engine.set_meta("gqt_cov_slot", 0)
	Engine.set_meta("gqt_cov_phase", 0)

func _on_start_test(test_name) -> void:
	var key: String = "test\\t" + _gqt_script_path + "::"
	Engine.set_meta("gqt_cov_slot",
			_gqt_register(key + str(test_name)) + 1)
	Engine.set_meta("gqt_cov_phase", 1)

func _on_end_test() -> void:
	Engine.set_meta("gqt_cov_slot", 0)
	Engine.set_meta("gqt_cov_phase", 0)

func _on_end_script() -> void:
	Engine.set_meta("gqt_cov_slot", 0)
	Engine.set_meta("gqt_cov_phase", 0)

func _on_end_run() -> void:
	Engine.set_meta("gqt_cov_slot", 0)
	Engine.set_meta("gqt_cov_phase", 0)
'''


def write_hook(project_root: str, run_id: str) -> str:
    """写唯一钩子文件，返回 res:// 路径（幂等：同 run_id 覆写同路径）。"""
    path = hook_fs_path(project_root, run_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(TEST_MARK_HOOK_GD, encoding="utf-8")
    return hook_res_path(run_id)


def remove_hook(project_root: str, run_id: str) -> None:
    """只删自己创建的文件与同名 ``.uid`` 边车（不存在则静默）。"""
    path = hook_fs_path(project_root, run_id)
    path.unlink(missing_ok=True)
    sidecar = path.with_name(path.name + ".uid")
    sidecar.unlink(missing_ok=True)


@contextmanager
def stage(project_root: str):
    """挂载→执行→清理：yield res:// 路径；任何退出路径只清理本运行的
    钩子文件（唯一名保证两运行互不干扰）。每次运行内部生成唯一 id。"""
    rid = new_run_id()
    res = write_hook(project_root, rid)
    try:
        yield res
    finally:
        remove_hook(project_root, rid)
