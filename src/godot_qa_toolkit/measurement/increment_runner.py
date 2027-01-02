"""方向①：增量重跑的插桩准备与脚本级执行（被 measurement/increment.py 消费）。

SEE-1587：attr 模板构建单源——fresh 路径复用 orchestrator._instrument_pair，
不再保留独立构建器（SEE-1585 原型教训：两条构建代码在 algo 键不变时会让
全量/增量产出不同归属形态的模板静默共存）；prepcache 命中路径必须连带
block_map 读回，否则行事实退化为块首行。
"""

from __future__ import annotations
from godot_qa_toolkit.digest import sha256_text

import hashlib
import os
import tempfile
from pathlib import Path

from godot_qa_toolkit.gutexec import godot_bin_slot
from godot_qa_toolkit.measurement import prepcache
from godot_qa_toolkit.measurement.instrument import _instrument_pair
from godot_qa_toolkit.measurement.shadowio import _run_one_gut
from godot_qa_toolkit.measurement.shadowio import leg_cap_status as _leg_cap_status
from godot_qa_toolkit.measurement.probe_templates import (
    _ATTR_CTX_GD,
    _ATTR_CTX_RELPATH,
    _ATTR_FLUSHER_GD,
    _ATTR_PRE_HOOK_GD,
    _ATTR_RUN_UUID_PLACEHOLDER,
    _FLUSHER_RELPATH,
    _PRE_HOOK_RELPATH,
)


def _algo_for(causal: bool) -> str:
    from godot_qa_toolkit.measurement.instrument import _algo_used
    return _algo_used(prepcache.PROBE_ALGO_VERSION, True, causal)


def _attr_template_entry(root: Path, rel: str, src: str, src_sha: str,
                         recipe: dict, algo: str, causal: bool) -> tuple:
    """单文件 attr 模板获取：prep 缓存优先；未命中现建（单源
    _instrument_pair，归属粒度由 algo 键编码）。缓存命中必须连带 block_map
    读回——行事实按块展开，丢 block_map 会让行集退化为块首行（静默失真）。"""
    from godot_qa_toolkit.registry.functions import build_file_registry

    entry = prepcache.load_entry(
        root, rel=rel, src_sha256=src_sha,
        recipe_hash=recipe["recipe_hash"], algo=algo)
    if entry is not None:
        return (entry["instrumented_template"],
                list(entry.get("probe_lines", [])),
                dict(entry.get("block_map") or {}), entry["registry"])
    registry = build_file_registry(src, file_label=rel)
    built = _instrument_pair(rel, src, registry, block_compress=True,
                             test_attribution=True, attribution_causal=causal)
    if "parse_error" in built:
        raise ValueError(
            f"increment attr template failed to parse for "
            f"{rel}: {built['parse_error']}")
    template = built["template_attr"]
    if template is None:
        raise ValueError(f"increment attr template missing for {rel}")
    return template, built["probe_lines"], built["block_map"], registry


_TEMPLATE_EXECUTOR_FACTORY = None


def set_template_executor_factory(factory) -> None:
    """注入并行执行器工厂（SEE-1825 实现批 B）：factory(workers) 返回
    带 ``submit`` 与上下文协议的对象；None（默认）时即使设置了
    ``GQT_TEMPLATE_PARALLEL_WORKERS`` 也走串行——执行器完全可注入，
    单测进程内跑、不派生子进程。"""
    global _TEMPLATE_EXECUTOR_FACTORY
    _TEMPLATE_EXECUTOR_FACTORY = factory


TEMPLATE_PARALLEL_MIN_FILES = 200
"""§SPEC-076①（D-020）：模板并行启用的目标文件数阈值。

盈亏平衡算式：串行 ``T_s(N)=N·c_s``，并行 ``T_p(N)=P+N·c_p``（w 个
worker，``c_p≈c_s/w+m``），并行更快当且仅当 ``N > N* = P/(c_s·(w−1)/w − m)``。

量测锚点（KOL 规模 40 个真实生产文件冷缓存计时，各自独立复制件，
校准文件 ``evidence/b06e2_mig/calib_tf_serial.json`` /
``calib_tf_parallel.json``，§SPEC-077 终证探针复测同口径）：
- 串行 ``T_s(40)=16.875s`` → ``c_s≈0.42s/文件``；并行 ``T_p(40, w=4)=7.8s``
  → KOL 规模大文件 40 个已过盈亏平衡（并行已赢），按 ``c_p≈c_s/4``
  反推固定开销 ``P≈3.6s``，对 KOL 大文件 ``N*≈11``。
- 历史 small 26 文件回归（并行 3.28 vs 串行 2.43s，``c_s≈0.09``）与
  mid 90 文件回归（3.16 vs 2.69s，``c_s≈0.03``）：同一 ``P`` 代入得
  ``N*≈51`` 与 ``N*≈160``——90 文件仍亏即其证。
200 偏保守而合适：它高于全部三个锚点的盈亏平衡（11/51/160），小批
永不启并行（消除 mid/small 回归）；而 ≥200 文件的批只在 KOL 全量档
出现（如全量 429 大文件），该档单文件成本高、任何 ``P`` 都被立刻摊薄，
200 只是把赢利点推迟了不足一个档位。"""


def _parallel_workers_from_env() -> int:
    """模板并行默认并发度（§SPEC-076①，默认生效）：默认
    ``DEFAULT_TEMPLATE_WORKERS=4``，按 ``min(4, cpu)`` 封顶——依据：KOL
    全量 229 个目标文件、单文件解析约 0.38s 纯 CPU（lark 解析 GIL 绑定，
    线程无收益），4 个解析进程在典型 8 核机器上占一半算力、留一半给
    引擎腿与采样器；解析宽度受 §SPEC-068 预算公式的 stall 判定约束，
    不会挤占腿超时。
    ``GQT_TEMPLATE_PARALLEL_WORKERS`` 是关闭/回退开关：显式 ``0`` 走
    串行原路径，显式正整数覆盖默认值；未设环境变量即默认并行。"""
    raw = os.environ.get("GQT_TEMPLATE_PARALLEL_WORKERS")
    if raw is None:
        return max(1, min(4, os.cpu_count() or 1))
    try:
        return max(0, int(raw))
    except ValueError:
        return 0


def _prepare_one(args: tuple) -> tuple:
    """单目标文件模板准备（可pickle，供执行器远端执行）：返回
    ``(rel, item_or_None, err_or_None)``；逐文件隔离语义与串行路径
    逐字一致（解析失败返回 err 由主进程具名披露，不穿透增量臂）。"""
    import sys

    path_str, root, recipe, algo, causal = args
    p = Path(path_str)
    if not p.is_file():
        return (path_str, None, None)
    try:
        src = p.read_text(encoding="utf-8")
    except OSError as e:
        # §SPEC-076②：源码读取失败与解析失败同口径逐文件隔离披露，
        # 串行与并行两条路径行为一致。
        return (str(p.resolve().relative_to(root)) if root else path_str,
                None, f"OSError: {e}")
    rel = str(p.resolve().relative_to(root))
    key8 = hashlib.sha1(rel.encode("utf-8")).hexdigest()[:8]
    src_sha = sha256_text(src)
    try:
        template, probe_lines, block_map, registry = _attr_template_entry(
            root, rel, src, src_sha, recipe, algo, causal)
    except Exception as e:  # noqa: BLE001 — 逐文件隔离，与全量
        # _prepare_fresh 的 BLE001 同宽：lark 原始异常不穿透增量臂
        return (rel, None, f"{type(e).__name__}: {e}")
    return (rel, {
        "abs": str(p.resolve()), "src": src, "template": template,
        "probe_lines": probe_lines, "block_map": block_map,
        "key8": key8, "registry": registry,
    }, None)


def prepare_attr_templates(root: Path, target_files: list[str],
                           recipe: dict, causal: bool) -> dict:
    """每目标文件准备 attr 模板（prep 缓存优先，未命中现建）；返回
    {rel: {abs, src, template(占位符形态), probe_lines, block_map, key8,
    registry}}。模板构建单源：fresh 路径与全量 run_measurement 共用
    orchestrator._instrument_pair（SEE-1585 教训）。
    SEE-1610 §SPEC-N1：单文件插桩解析失败逐文件隔离（stderr 具名披露后
    跳过）——与全量路径 unmeasured 口径对称；绝不整体硬抛（一个不可插桩
    文件不得炸掉整个增量臂），也不静默（无披露的缩面 = 假新鲜）。
    SEE-1825 实现批 B：``GQT_TEMPLATE_PARALLEL_WORKERS``>0 且注入了执行
    器工厂时按文件粒度并行（文件间相互独立）；默认串行行为不变。生产侧
    由调用方注入执行器工厂（perf 白名单内构建），本模块不自建进程池。"""
    import sys

    algo = _algo_for(causal)
    out: dict[str, dict] = {}
    items = [(ps, root, recipe, algo, causal) for ps in target_files]
    workers = _parallel_workers_from_env()
    factory = _TEMPLATE_EXECUTOR_FACTORY if workers > 0 else None
    results: list = []

    def _isolated(it, e):
        ps = it[0]
        p = Path(ps)
        rel = (str(p.resolve().relative_to(root)) if p.is_file() else str(ps))
        return (rel, None, f"{type(e).__name__}: {e}")

    if factory is not None:
        with factory(workers) as ex:
            futures = []
            for it in items:
                try:
                    futures.append((it, ex.submit(_prepare_one, it)))
                except Exception as e:  # noqa: BLE001 — 执行器层失败同口径隔离
                    results.append(_isolated(it, e))
            for it, fut in futures:
                try:
                    results.append(fut.result())
                except Exception as e:  # noqa: BLE001 — 执行器层失败同口径隔离
                    results.append(_isolated(it, e))
    else:
        results = [_prepare_one(it) for it in items]
    for rel, item, err in results:
        if err is not None:
            print(f"measure: increment attr template skipped for {rel}: "
                  f"{err} — file excluded from this "
                  f"increment arm (unmeasured, same as full-face "
                  f"isolation)", file=sys.stderr)
            continue
        if item is None:
            continue
        out[rel] = item
    return out

def _rerun_stage(root: Path, templates: dict, hook_files: list,
                 run_uuid: str) -> tuple[dict, dict]:
    """插桩树 + 归属钩子写入（归属模板必须配 ATTR finalizer/pre-hook——
    默认 flusher 不排空 gqt_cov_attr：错配时 hits 正常、归属静默全空）。"""
    started_files: dict[str, str] = {}
    instrumented: dict[str, str] = {}
    for rel, item in templates.items():
        inst = item["template"].replace(prepcache.SINK_UUID_PLACEHOLDER,
                                        run_uuid)
        started_files[item["abs"]] = item["src"]
        instrumented[item["abs"]] = inst
    return started_files, instrumented


def _execution_record(name: str, rc, full_out: str,
                      error: "str | None" = None) -> dict:
    """执行账记录组装单源（C3-R24/N2/§SPEC-038⑥）：脚本级证据（脚本头、
    失败对、失败名）在**截断之前**从完整输出提取并随执行账保存；out
    保留 4000 字符截断只作披露——部分截断不得把本轮转红的同名前脚本
    记成绿（假 kill 方向）。"""
    from godot_qa_toolkit.gutexec.parse import script_evidence

    return {"script": name, "rc": rc, "out": full_out[-4000:],
            "error": error, "evidence": script_evidence(full_out)}


def _rerun_env(xdg: str, home: str, tmpdir: str, env_extra=None) -> dict:
    env = dict(os.environ)
    env.update({"XDG_DATA_HOME": xdg, "HOME": home, "TMPDIR": tmpdir})
    env.update(env_extra or {})
    return env


def _rerun_one(root: Path, name: str, args_head: list[str], timeout_s: int,
               xdg: str, *, env_extra=None) -> dict:
    """单脚本 `-gselect` 跑 GUT（独立 XDG user:// + 独立 HOME/TMPDIR，
    SEE-1805 §3.6 范围 10；临时目录用后即清）；单脚本失败不断链。
    §SPEC-047：超时与其它执行失败是两种语义——`error_kind` 区分
    （timeout → 按名排除；其余 → 续新作废）。`env_extra` 可选追加到子进程 env。"""
    from godot_qa_toolkit.measurement.backup import GutTimeoutError
    from godot_qa_toolkit.measurement.shadowio import force_rmtree
    from godot_qa_toolkit.gutexec import exec_slot

    home = tempfile.mkdtemp(prefix="gqt-incr-home-")
    tmpdir = tempfile.mkdtemp(prefix="gqt-incr-tmp-")
    env = _rerun_env(xdg, home, tmpdir, env_extra)
    # master 侧 godot_bin_slot 语义与本分支 _rerun_env（续新压降提取）并存：
    # 先按 _rerun_env 组装基础 env，再并入 godot bin slot 覆盖项。
    godot_bin_slot.merge_into_env(env)
    argv_gut = [*args_head, f"-gselect={name}",
                "-gpre_run_script=res://" + _PRE_HOOK_RELPATH]
    try:
        try:
            r, _w = _run_one_gut(root, argv_gut, timeout_s,
                                 env=env,
                                 gate_root=exec_slot.real_root_of(root)
                                 or root)
            rec = _execution_record(
                name, r.returncode,
                (r.stdout or "") + "\n" + (r.stderr or ""))
            cap = _leg_cap_status(r)
            if cap:
                rec["gqt_status"] = cap   # SEE-1720 M-2②：具名上限状态
            return rec
        except GutTimeoutError as e:
            return {"script": name, "rc": None, "out": "", "error": str(e),
                    "error_kind": "timeout"}
        except Exception as e:  # noqa: BLE001 — 单脚本失败不断链
            return {"script": name, "rc": None, "out": "", "error": str(e),
                    "error_kind": "error"}
    finally:
        force_rmtree(Path(home), "increment rerun home")
        force_rmtree(Path(tmpdir), "increment rerun tmp")


def _increment_backup_stage(root: Path, started_files: "dict[str, str]",
                            hook_files: "list[tuple[str, str]]",
                            run_uuid: str) -> Path:
    """SEE-1665 §SPEC-011（复核退回项 3）：增量腿与臂同恢复走廊——写
    started 记录（per-uid 私有备份根，started.json：files 原文 + created
    钩子清单）**先于任何生产文件写入**；被杀后 `_recover_stale_backups`
    即可恢复，成功路径由调用方 finally 删除记录目录。"""
    import json as _json

    from godot_qa_toolkit.measurement.backup import _backup_base

    backup_dir = _backup_base(root) / run_uuid
    try:
        backup_dir.mkdir(mode=0o700)
        record = {
            "run_uuid": run_uuid,
            "project_root": str(root),
            "files": dict(started_files),
            "created": [str(root / rel) for rel, _text in hook_files],
        }
        (backup_dir / "started.json").write_text(
            _json.dumps(record, ensure_ascii=False), encoding="utf-8")
    except BaseException:
        from godot_qa_toolkit.measurement.shadowio import force_rmtree, leg_cap_status as _leg_cap_status

        force_rmtree(backup_dir, "increment backup")
        raise
    return backup_dir


def _rerun_hook_files(run_uuid: str, causal: bool) -> list:
    pre_hook_gd = _ATTR_PRE_HOOK_GD.replace(_ATTR_RUN_UUID_PLACEHOLDER, run_uuid)
    extra = [(_ATTR_CTX_RELPATH, _ATTR_CTX_GD)] if causal else []
    return [(_FLUSHER_RELPATH, _ATTR_FLUSHER_GD), (_PRE_HOOK_RELPATH, pre_hook_gd)] + extra


def _rerun_args_head(gut_dirs: list[str]) -> list:
    return ([("-gdir=" + ",".join(gut_dirs))] if gut_dirs else []) + ["-ginclude_subdirs"]


def _call_rerun_one(root, name, args_head, timeout_s, xdg, env_extra=None) -> dict:
    # 未传 env_extra 时保持严格 5 位置参（兼容只收 5 参的既有 `_rerun_one` 测试替身）
    if env_extra:
        return _rerun_one(root, name, args_head, timeout_s, xdg, env_extra=env_extra)
    return _rerun_one(root, name, args_head, timeout_s, xdg)


def _map_slot_stages(slot_root: Path, root_resolved: Path, started_files, instrumented) -> tuple:
    slot_started, slot_instrumented = {}, {}
    for abs_path, src in started_files.items():
        spath = str(slot_root / Path(abs_path).resolve().relative_to(root_resolved))
        slot_started[spath] = src
        slot_instrumented[spath] = instrumented[abs_path]
    return slot_started, slot_instrumented


def _put_text_map(mapping: dict) -> None:
    for p, text in mapping.items():
        Path(p).write_text(text, encoding="utf-8")


def _run_slot_rerun_stage(slot, root_resolved: Path, gut_dirs, script_names, timeout_s,
                          started_files, instrumented, hook_files, run_uuid, env_extra) -> tuple:
    from godot_qa_toolkit.measurement.shadowio import force_rmtree

    slot_started, slot_instrumented = _map_slot_stages(
        slot.root, root_resolved, started_files, instrumented)
    backup_dir = _increment_backup_stage(slot.root, slot_started, hook_files, run_uuid)
    args_head, results, xdg_homes = _rerun_args_head(gut_dirs), [], []
    try:
        _put_text_map(slot_instrumented)
        for relpath, text in hook_files:
            hp = slot.root / relpath
            hp.parent.mkdir(parents=True, exist_ok=True)
            hp.write_text(text, encoding="utf-8")
        for name in script_names:
            xdg = tempfile.mkdtemp(prefix=f"gqt-incr-{run_uuid[:8]}-")
            xdg_homes.append(xdg)
            results.append(_call_rerun_one(slot.root, name, args_head, timeout_s, xdg, env_extra))
    finally:
        _put_text_map(slot_started)
        for relpath, _text in hook_files:
            (slot.root / relpath).unlink(missing_ok=True)
        force_rmtree(backup_dir, "increment backup")
    return results, xdg_homes


def execute_rerun_scripts(root: Path, gut_dirs: list[str],
                          script_names: list[str], timeout_s: int,
                          templates: dict, causal: bool,
                          run_uuid: str, *, env_extra=None) -> tuple[list[dict], list[str]]:
    """SEE-1805 D12：隔离槽内写插桩与钩子并逐脚本 `-gselect` 跑 GUT（源树零插桩写），
    finally 恢复槽内原文/清槽内钩子/清槽内备份。返回 (逐脚本结果, xdg_homes)。
    可选 `env_extra` 透传子进程 env（如 `GQT_CSV_READ_LOG`），缺省 None 行为不变。"""
    started_files, instrumented = _rerun_stage(root, templates, None, run_uuid)
    hook_files = _rerun_hook_files(run_uuid, causal)
    from godot_qa_toolkit.measurement.backup import _recover_stale_backups, require_clean_stage_face
    from godot_qa_toolkit.gutexec import exec_slot
    from godot_qa_toolkit.measurement.errors import MeasurementError

    recovered = _recover_stale_backups(root)
    require_clean_stage_face(root, recovered=recovered, rewrite_face=started_files.keys(),
                             hook_relpaths=tuple(rel for rel, _text in hook_files))
    try:
        with exec_slot.acquire_exec_slot(str(root), group="incr-gut") as slot:
            exec_slot.sync_slot_tree(root, slot.root)
            results, xdg_homes = _run_slot_rerun_stage(
                slot, Path(root).resolve(), gut_dirs, script_names, timeout_s,
                started_files, instrumented, hook_files, run_uuid, env_extra)
    except exec_slot.engine.GateWaitTimeoutError as e:
        raise MeasurementError(f"gate_wait_timeout: {e}") from e
    except exec_slot.SlotSyncError as e:
        raise MeasurementError(str(e)) from e
    if results:
        from godot_qa_toolkit.measurement.shadowio import persist_duration_summary

        persist_duration_summary(root, run_uuid, xdg_homes)
    return results, xdg_homes


def _scenario_map_from_manifests(out: dict, keys: "list[str]"
                                 ) -> "dict[str, str]":
    """编译 manifests → test_name → scenario 映射（零行为拆分）。
    C3-R25（N5）：案例清单在 manifest 的 `attribution` 键（`cases` 只在
    IR 里）——旧读法恒得空映射，failing_scenarios 回写在真实编译产物
    上从未生效过。"""
    mapping: dict[str, str] = {}
    for k in keys:
        m = out["manifests"].get(k) or {}
        cases = m.get("cases") or m.get("attribution") or []
        for case in cases:
            tn = str(case.get("test_name") or "")
            sc = str(case.get("scenario") or "")
            if tn and sc:
                mapping[tn] = sc
    return mapping


def _gherkin_run_names():
    """SEE-1813 DEF-14：本文件对 ``gherkin.run`` 的唯一一条 import 语句
    （D3 登记语句数 1，不得新增第二条——增语句即红）。DEF-14 的槽错误
    转换与编译器 validator 共用本绑定；函数内取名保持动态解析（测试
    可打桩 ``gherkin.run.replay_check``）。"""
    from godot_qa_toolkit.gherkin.run import GherkinRunError, replay_check
    return GherkinRunError, replay_check


def suite_dir_token(run_uuid: str) -> str:
    """私有 gherkin 套件目录 token（§SPEC-043，D-013 返工第①步）：对**完整**
    腿级 run_uuid 取 sha256 前 16 位十六进制——并发 feature 分片的
    ``f"{uuid}_{leg_id}"`` 形态 token 不再被截断成同名前缀（旧 ``run_uuid[:12]``
    把每条腿的后缀截掉，同轮并发分片同名相撞 `File exists`）；对同一条腿
    稳定（确定性），跨腿互不相同，且满足 ``create_suite_dir`` 的字符集与
    长度校验（≤64，路径安全字符）。"""
    return hashlib.sha256(str(run_uuid).encode("utf-8")).hexdigest()[:16]


def _gherkin_leg_compile_suite(root: Path, keys: list[str], run_uuid: str
                               ) -> "tuple[Path, dict, str, object, dict]":
    """编译 rerun keys 进私有 suite 并做 validator 预检恰好一次
    （§SPEC-003 契约：业务执行前同一 validator）。返回 (suite_dir,
    identities, gen_res, identity_rewrite, scenario_of_test)；编译/预检
    失败具名抛出。"""
    from godot_qa_toolkit.gherkin.addon import AddonError, compile_preflight, \
        run_validator_preflight
    from godot_qa_toolkit.gherkin.suite import (
        compile_keys_to_suite,
        create_suite_dir,
    )
    from godot_qa_toolkit.measurement.attribution import _gherkin_identity_rewrite

    GherkinRunError, replay_check = _gherkin_run_names()

    try:
        compile_preflight(root)
    except AddonError as e:
        raise GherkinRunError(f"gherkin preflight failed: {e}") from e
    # C3-R31：私有 suite 目录经 `create_suite_dir` 创建——所有权标记
    # （`.gqt-owner`）是 `cleanup_suite_dir` 的删除前提；此前裸 mkdir
    # 缺标记 → 清理恒判「调用方持有」→ 失败路径目录全部泄漏。
    # 本函数自回收：预检/编译/重放/validator 任一步失败零 `.gqt-run-*`
    # 残留（决策 25 零残留要求；失败路径早于调用方 try/finally）。
    suite_dir = create_suite_dir(root, run_uuid=suite_dir_token(run_uuid))
    try:
        out = compile_keys_to_suite(root, keys, suite_dir)
        identities = {k: (out["manifests"].get(k) or {}).get("attribution")
                      or [] for k in keys}
        # §SPEC-025/D8（R4）：test_name → scenario 映射（执行账
        # failing_scenarios 回写用，仅披露——C3-R27/D3 起判定按
        # failing_tests，不经本映射）。
        scenario_of_test = _scenario_map_from_manifests(out, keys)
        for k in keys:
            replay_check(root, k, suite_dir=suite_dir)
        try:
            run_validator_preflight(root)
        except AddonError as e:
            raise GherkinRunError(f"gherkin preflight failed: {e}") from e
    except BaseException:
        from godot_qa_toolkit.measurement.arms import cleanup_suite_dir

        cleanup_suite_dir(suite_dir, root)
        raise
    gen_res = ("res://" + suite_dir.joinpath("generated")
               .relative_to(root).as_posix())
    rw = _gherkin_identity_rewrite(root, [{"suite_dir": str(suite_dir),
                                           "keys": keys}], identities)
    return suite_dir, identities, gen_res, rw, scenario_of_test


def _gherkin_leg_texts(templates: dict, run_uuid: str,
                       causal: bool) -> "tuple[dict, dict, list]":
    """插桩文本与 ATTR 钩子清单：(started_files 原文, instrumented 插桩
    后文本, hook_files)。"""
    started_files: dict[str, str] = {}
    instrumented: dict[str, str] = {}
    for rel, item in templates.items():
        if "template" not in item:
            continue
        inst = item["template"].replace(prepcache.SINK_UUID_PLACEHOLDER,
                                        run_uuid)
        started_files[item["abs"]] = item["src"]
        instrumented[item["abs"]] = inst
    hook_files = [(_FLUSHER_RELPATH, _ATTR_FLUSHER_GD),
                  (_PRE_HOOK_RELPATH, _ATTR_PRE_HOOK_GD.replace(
                      _ATTR_RUN_UUID_PLACEHOLDER, run_uuid))]
    if causal:
        hook_files.append((_ATTR_CTX_RELPATH, _ATTR_CTX_GD))
    return started_files, instrumented, hook_files


def _gherkin_leg_execute(root: Path, gen_res: str, started_files: dict,
                         instrumented: dict, hook_files: list,
                         run_uuid: str, timeout_s: int,
                         xdg_homes: list[str]) -> list[dict]:
    """SEE-1805 D12：隔离槽内写插桩文本与 ATTR 钩子 → `-gdir` 单进程跑
    suite（槽内独立 HOME/TMPDIR/XDG）→ finally 恢复槽内原文/清槽内钩子。
    返回逐轮执行记录；xdg 目录只登记，由调用方成功路径回收（与既有口径
    一致，错误路径不新增回收）。"""
    import tempfile

    executions: list[dict] = []
    # SEE-1665 §SPEC-011：扫描面 = 项目生产面 ∪ 本次改写面（started_files，
    # 真实根路径）；写入前「恢复 → 残留守卫」在真实根执行（守卫语义不变）。
    from godot_qa_toolkit.measurement.backup import _recover_stale_backups, require_clean_stage_face

    recovered = _recover_stale_backups(root)
    require_clean_stage_face(
        root, recovered=recovered, rewrite_face=started_files.keys(),
        hook_relpaths=tuple(rel for rel, _text in hook_files))
    from godot_qa_toolkit.gutexec import exec_slot

    root_resolved = Path(root).resolve()
    from godot_qa_toolkit.measurement.errors import MeasurementError
    GherkinRunError, _replay_check = _gherkin_run_names()

    try:
        with exec_slot.acquire_exec_slot(str(root),
                                         group="incr-gherkin") as slot:
            exec_slot.sync_slot_tree(root, slot.root)
            slot_started: dict = {}
            slot_instrumented: dict = {}
            for abs_path, src in started_files.items():
                rel = Path(abs_path).resolve().relative_to(root_resolved)
                spath = str(slot.root / rel)
                slot_started[spath] = src
                slot_instrumented[spath] = instrumented[abs_path]
            backup_dir = _increment_backup_stage(slot.root, slot_started,
                                                 hook_files, run_uuid)
            try:
                for spath, inst in slot_instrumented.items():
                    Path(spath).write_text(inst, encoding="utf-8")
                for relpath, text in hook_files:
                    hp = slot.root / relpath
                    hp.parent.mkdir(parents=True, exist_ok=True)
                    hp.write_text(text, encoding="utf-8")
                xdg = tempfile.mkdtemp(prefix=f"gqt-incr-gh-{run_uuid[:8]}-")
                xdg_homes.append(xdg)
                home = tempfile.mkdtemp(
                    prefix=f"gqt-incr-gh-home-{run_uuid[:8]}-")
                tmpdir = tempfile.mkdtemp(
                    prefix=f"gqt-incr-gh-tmp-{run_uuid[:8]}-")
                argv = [f"-gdir={gen_res}",
                        "-gpre_run_script=res://" + _PRE_HOOK_RELPATH]
                env = dict(os.environ)
                godot_bin_slot.merge_into_env(env)
                env["XDG_DATA_HOME"] = xdg
                env["HOME"] = home
                env["TMPDIR"] = tmpdir
                try:
                    r, _w = _run_one_gut(slot.root, argv, timeout_s, env=env,
                                         gate_root=exec_slot.real_root_of(root)
                                         or root)
                finally:
                    from godot_qa_toolkit.measurement.shadowio import force_rmtree

                    force_rmtree(Path(home), "increment gherkin home")
                    force_rmtree(Path(tmpdir), "increment gherkin tmp")
                full_out = (r.stdout or "") + "\n" + (r.stderr or "")
                _cap = _leg_cap_status(r)
                if _cap:
                    full_out += f"\n[{_cap}] resource cap (named, not counted)"
                # C3-R24（N2）：失败名在截断之前从完整输出提取——截断尾部
                # 可能切掉失败名，判定将退到 N6 保守整键红。
                # C3-R25（N5）/C3-R26（D2）：执行脚本头同在截断前提取。
                from godot_qa_toolkit.gutexec.parse import (
                    _parse_failing_tests,
                    executed_script_headers,
                )
                executions.append({"shard": gen_res, "rc": r.returncode,
                                   "gqt_status": _leg_cap_status(r),
                                   "out": full_out[-4000:],
                                   "failing_tests": sorted(
                                       _parse_failing_tests(full_out)),
                                   "executed_scripts": sorted(
                                       executed_script_headers(full_out)),
                                   "error": None})
            finally:
                for spath, original in slot_started.items():
                    Path(spath).write_text(original, encoding="utf-8")
                for relpath, _text in hook_files:
                    Path(slot.root / relpath).unlink(missing_ok=True)
                from godot_qa_toolkit.measurement.shadowio import force_rmtree

                force_rmtree(backup_dir, "increment gherkin backup")
    except exec_slot.engine.GateWaitTimeoutError as e:
        # SEE-1813 DEF-14：等槽超时转本腿既用领域错误（具名原因保留）
        raise GherkinRunError(f"gate_wait_timeout: {e}") from e
    except exec_slot.SlotSyncError as e:
        raise GherkinRunError(str(e)) from e
    return executions


def _failing_scenarios_backfill(executions: list[dict],
                                scenario_of_test: dict) -> None:
    """§SPEC-025/D8（R4）：执行账失败名（编译 test_name）经桥映射回写为
    scenario 名（`failing_scenarios`）——只作执行账披露（C3-R27/D3：判定
    按与身份段同命名空间的 `failing_tests` 逐名比对，不消费本回写）。
    C3-R24（N2）：优先消费截断前提取的失败名（failing_tests 键）；旧形态
    账（无该键）回退解析截断尾部。"""
    # C3-R25（N5）：同 `_gherkin_leg_execute`——必须指向 mutation 包的
    # gutrun（C2-R4 起这条错误相对导入只被「scenario_of_test 非空」
    # 掩盖：任何 feature 重跑腿的成功路径都必崩）
    from godot_qa_toolkit.gutexec.parse import _parse_failing_tests

    for ex in executions:
        failing = ex.get("failing_tests")
        if failing is None:
            failing = _parse_failing_tests(str(ex.get("out") or ""))
        ex["failing_scenarios"] = sorted(
            {scenario_of_test[t] for t in failing
             if t in scenario_of_test})


def _build_probe_arm_map(arm_label: str, root: Path, run_uuid: str,
                         templates: dict, xdg_homes: list[str], rw) -> dict:
    from godot_qa_toolkit.measurement.attribution import (
        _fid_by_line_from_registry,
        build_attribution_map,
    )
    from godot_qa_toolkit.measurement.shadowio import _read_attr_merged, _read_registries, persist_duration_summary

    attr_by_rel = {rel: _read_attr_merged(root, run_uuid, rel, xdg_homes)
                   for rel in templates}
    # 耗时采集须在 consume=True 注册表读回之前（consume=False 旁读，SEE-1810 DEF-5）
    persist_duration_summary(root, run_uuid, xdg_homes)
    registries = _read_registries(root, run_uuid, xdg_homes, consume=True)
    fid_by_line = {rel: _fid_by_line_from_registry(it["registry"])
                   for rel, it in templates.items()
                   if it.get("registry") is not None}
    return build_attribution_map(
        arm_label, attr_by_rel, registries,
        probe_lines_by_rel={rel: it["probe_lines"] for rel, it in templates.items()},
        block_map_by_rel={rel: it["block_map"] for rel, it in templates.items()},
        fid_by_line_by_rel=fid_by_line, identity_rewrite=rw)


def _count_leg_probes(root: Path, run_uuid: str, templates: dict,
                      xdg_homes: list[str]) -> int:
    from godot_qa_toolkit.measurement.shadowio import _read_hits_merged

    total = 0
    for rel, item in templates.items():
        manifest = list(item.get("probe_lines") or [])
        if manifest:
            _hits, fired = _read_hits_merged(root, run_uuid, rel, manifest,
                                             xdg_homes)
            total += fired
    return total


def _collect_probe_payload(root: Path, run_uuid: str, templates: dict,
                           xdg_homes: list[str], arm_label: str, rw,
                           cleanup_reason: str) -> dict:
    from godot_qa_toolkit.measurement.shadowio import force_rmtree

    try:
        fresh = _build_probe_arm_map(arm_label, root, run_uuid, templates,
                                     xdg_homes, rw)
        fired = _count_leg_probes(root, run_uuid, templates, xdg_homes)
        fresh["leg_evidence"] = {
            "bundles": len(templates), "probes_fired": fired,
            "vacuous": bool(templates) and all(
                not (it.get("probe_lines") or [])
                for it in templates.values()),
        }
        return fresh
    finally:
        for xdg in xdg_homes:
            force_rmtree(Path(xdg), cleanup_reason)


def _gherkin_leg_readback(root: Path, run_uuid: str, templates: dict,
                          xdg_homes: "list[str]", rw: "object") -> dict:
    """归属读回（身份改写为 gherkin:// 规范形态）+ 证据键本轮现算（共享 _collect_probe_payload）。"""
    return _collect_probe_payload(root, run_uuid, templates, xdg_homes,
                                  "gherkin", rw, "increment gherkin xdg")


def read_probe_facts(project_root, run_uuid: str, templates: dict,
                     xdg_homes: list[str], *, arm: str = "gut_full") -> dict:
    """公开探针 facts 读回原语（SEE-1807 B05a 账本原生续新闭环复用）。

    读回 `templates` 各文件的 ATTR 归属 sink 与注册表，聚合出含 `test_to_lines`/
    `script_to_lines`/`test_to_functions`/`script_to_functions` 与 `leg_evidence`
    （`bundles`/`probes_fired`/`vacuous`）的行事实字典；`finally` 回收 `xdg_homes`，
    不触碰任何 `attribution-map.json`。"""
    return _collect_probe_payload(Path(project_root).resolve(), run_uuid,
                                  templates, xdg_homes, arm, None,
                                  "increment gut xdg")


def _red_feature_keys(keys: list[str], identities: dict,
                      executions: list[dict]) -> set[str]:
    """§SPEC-050：重跑腿里出现场景红的 feature key 集——failing_tests
    （编译 test 名）经编译期 manifest 身份归属回 feature key。"""
    failing = set()
    for ex in executions or []:
        failing |= {str(x) for x in (ex.get("failing_tests") or [])}
    if not failing:
        return set()
    name_to_key: dict[str, str] = {}
    for k, cases in (identities or {}).items():
        for case in cases or []:
            tn = str((case or {}).get("test_name") or "")
            if tn:
                name_to_key.setdefault(tn, k)
    return {name_to_key[t] for t in failing if t in name_to_key}


def run_gherkin_increment_leg(root: Path, feature_keys: list[str],
                              templates: dict, recipe: dict, causal: bool,
                              run_uuid: str, timeout_s: int
                              ) -> "tuple[dict | None, list[dict], dict | None]":
    """SEE-1631 §SPEC-016：gherkin 臂增量重跑腿（只跑失效 feature）。
    §SPEC-050：返回值带不插桩对照结果（无红 feature 时 None）。

    编译 rerun keys 进私有 suite（捕获 manifest 身份）→ validator 预检
    恰好一次（§SPEC-003 契约：业务执行前同一 validator）→ 根树写插桩
    文本与 ATTR 钩子 → `-gdir` 单进程跑 suite（XDG 隔离）→ 归属读回
    （身份改写为 gherkin:// 规范形态）→ finally 还原/清钩子/回收 suite。
    返回 (fresh 臂级映射, 逐轮执行记录)。编译/预检失败具名抛出（SuiteError
    / GherkinRunError / AddonError），不得静默缩面。"""
    import sys

    from godot_qa_toolkit.measurement.arms import cleanup_suite_dir

    keys = sorted({str(k) for k in feature_keys})
    if not keys:
        return None, [], None
    suite_dir, _identities, gen_res, rw, scenario_of_test = \
        _gherkin_leg_compile_suite(root, keys, run_uuid)
    # C3-R31：compile_suite 的私有 suite 目录由它自己回收——预检/编译/
    # 适配器失败不得在夹具树残留 `.gqt-run-*`（决策 25 零残留要求）。
    started_files, instrumented, hook_files = _gherkin_leg_texts(
        templates, run_uuid, causal)
    xdg_homes: list[str] = []
    try:
        executions = _gherkin_leg_execute(root, gen_res, started_files,
                                          instrumented, hook_files,
                                          run_uuid, timeout_s, xdg_homes)
        fresh = _gherkin_leg_readback(root, run_uuid, templates, xdg_homes,
                                      rw)
        # §SPEC-025/D8（R4）：执行账失败名（编译 test_name）经桥映射回写
        # scenario 名（failing_scenarios）——仅执行账披露（C3-R27/D3：判定
        # 按 failing_tests 逐名，见 _verdict_gherkin_rerun）。
        if scenario_of_test:
            _failing_scenarios_backfill(executions, scenario_of_test)
        # §SPEC-050：重跑腿有场景红 → 对红的 feature 逐个不插桩对照
        # （复用 arms._gherkin_uninstrumented_comparison）；无红零额外进程。
        comparison = None
        red_keys = _red_feature_keys(keys, _identities, executions)
        if red_keys:
            from godot_qa_toolkit.measurement.arms import _gherkin_uninstrumented_comparison

            comparison = _gherkin_uninstrumented_comparison(
                root, sorted(red_keys), timeout_s)
        return fresh, executions, comparison
    finally:
        try:
            cleanup_suite_dir(suite_dir, root)
        except OSError as e:
            print(f"measure: increment gherkin suite cleanup failed: {e}",
                  file=sys.stderr)

def run_uninstrumented_gut_scripts(root: Path, gut_dirs: list[str],
                                   script_names: list[str], timeout_s: int
                                   ) -> dict:
    """§SPEC-050 GUT 增量腿对照：对「基线绿、本轮红」的脚本逐个跑一次
    **不插桩** GUT（`-gselect` 按名；无模板无钩子——干净树由调用方的
    finally 保证）。返回 {script: {"rc", "failing"(解析失败名集)}}；
    拉起失败记 rc=None + error（对照跑不出来 → 调用方保持红 + 具名披露）。"""
    import tempfile

    from godot_qa_toolkit.measurement.shadowio import _run_one_gut
    from godot_qa_toolkit.gutexec.parse import _parse_failing_tests, executed_script_headers

    out: dict = {}
    args_head = ([("-gdir=" + ",".join(gut_dirs))] if gut_dirs else [])
    args_head += ["-ginclude_subdirs"]
    for name in script_names:
        xdg = tempfile.mkdtemp(prefix=f"gqt-incr-cmp-")
        env = dict(os.environ)
        godot_bin_slot.merge_into_env(env)
        env["XDG_DATA_HOME"] = xdg
        argv_gut = [*args_head, f"-gselect={name}", "-gexit"]
        try:
            r, _w = _run_one_gut(root, argv_gut, timeout_s, env=env,
                                 gate_root=root)
            full_out = (r.stdout or "") + "\n" + (r.stderr or "")
            _cap = _leg_cap_status(r)
            # §SPEC-056（L-AA）：执行证据随对照账保存——「对照判绿必须
            # 确实执行了该脚本」，零执行的 rc=0 由调用方保持红。
            out[name] = {"rc": r.returncode,
                         "failing": sorted(_parse_failing_tests(full_out)),
                         "executed": sorted(executed_script_headers(full_out)),
                         "gqt_status": _cap,
                         "error": (f"[{_cap}] resource cap (named, "
                                   f"not counted)" if _cap else None)}
        except Exception as e:  # noqa: BLE001 — 对照跑不出来 → 具名披露
            out[name] = {"rc": None, "failing": [], "error": str(e)}
        finally:
            from godot_qa_toolkit.measurement.shadowio import force_rmtree

            force_rmtree(Path(xdg), "gut comparison xdg")
    return out


def _gut_row_route(ident: str, entry: dict, sc: str,
                   baseline_verdicts: dict) -> bool:
    """对照候选资格（`_apply_gut_uninstrumented` 单行判定）：本轮红、
    `res://` GUT 车道（§SPEC-056：feature 等其他车道不改写）、且基线
    非红（新红）——三者齐备才进对照路由。"""
    if entry.get("verdict") != "red":
        return False
    if not sc.startswith("res://"):
        return False  # §SPEC-056：非 GUT 车道（feature 等）不改写
    base = (baseline_verdicts or {}).get(ident) or {}
    if base.get("verdict") == "red":
        return False  # 基线红：非新红，不对照
    return True


def _gut_row_apply(ident: str, sc: str, name: str, cmp_entry: dict,
                   executed: set, entry: dict, comparison: dict,
                   draft: list, suspected: list,
                   no_execution: list) -> None:
    """单行对照路由（`_apply_gut_uninstrumented` 的证据段）：对照没有
    执行证据（L-AA：零执行 rc=0）→ 保持红、分类沿基线并具名披露；对照
    也红 → 保持原分类；对照绿（有执行证据且 rc==0）→
    `suspected_intolerant` + 声明草稿。"""
    if Path(sc).name not in executed:
        if Path(sc).name in (comparison or {}):
            no_execution.append(Path(sc).name)
        return
    failing_uninstrumented = set(cmp_entry.get("failing") or [])
    if name in failing_uninstrumented:
        return  # 对照也红：保持原分类
    if cmp_entry.get("rc") == 0:
        entry["classification"] = "suspected_intolerant"
        suspected.append(ident)
        draft.append({"script": sc, "name": name,
                      "reason": "uninstrumented comparison green "
                                "while attribution-instrumented red "
                                "(gut increment leg)"})


def _apply_gut_uninstrumented(merged: dict, baseline_verdicts: dict,
                              comparison: dict) -> dict:
    """§SPEC-050：GUT 对照结果路由——新红测试不插桩通过 →
    `suspected_intolerant` + 声明草稿；其余保持原分类（沿基线或 new）。
    §SPEC-056：只路由 **GUT 车道**（`res://` 脚本段）的新红行——
    `gherkin://` 等其他车道不改写；判绿必须有执行证据（对照那次确实
    执行了该脚本），零执行的 rc=0 保持红、分类沿基线（基线绿记 new），
    并在 `no_execution_evidence` 具名披露。
    返回 {"draft", "suspected", "no_execution_evidence"}。"""
    draft: list = []
    suspected: list = []
    no_execution: list = []
    for ident, entry in merged.items():
        sc, _, name = str(ident).partition("::")
        if not _gut_row_route(ident, entry, sc, baseline_verdicts):
            continue
        cmp_entry = (comparison or {}).get(Path(sc).name) or {}
        executed = {str(Path(h).name) for h in
                    (cmp_entry.get("executed") or [])}
        _gut_row_apply(str(ident), sc, name, cmp_entry, executed, entry,
                       comparison, draft, suspected, no_execution)
    return {"draft": draft, "suspected": suspected,
            "no_execution_evidence": sorted(set(no_execution))}
