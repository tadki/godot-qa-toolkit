"""SEE-1684 M4 §SPEC-016 运行态门的纯函数合同面（devtools 合同）。

从 `tests/ci/isolation_runner.py` 拆出（tidy：文件 ≤800 行上限），
判定语义零变化；`isolation_runner` 再导出本模块全部名字，单测的
`from tests.ci.isolation_runner import …` 导入面不变。

- junit 红集解析与 nodeid 重构（参数化/类/bdd；红集身份 = nodeid）；
- run_error 判定（rc>0 而 junit 无红 = run_error，退出码与红集矛盾
  不得静默绿）；
- standalone 分片汇总的恰好一次覆盖、代码拷贝只读检查（前后索引差
  → 新增/修改/删除逐条具名）与按耗时均衡的分片计划（LPT）；
- 引擎账分类（--version 探测 vs 真实拉起）、记账 shim 文本（#exec
  行 + 烘焙路径）。

SEE-1695 §SPEC-017（2026-12-05 Owner 裁决）：运行态门只保留 standalone
（order 正逆序模式整段删除，不留死代码）。
"""
from __future__ import annotations

import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path


def junit_nodeid(tc) -> str:
    """junit testcase → nodeid：从 classname 点分路径推导（模块段 = 到
    首个 `test_*` 段为止，其后为类链）+ name（参数化括号 / bdd 场景名
    在 name 里保留）。不能用 file 属性——pytest-bdd 场景项的 file 指向
    pytest_bdd 包内 scenario.py，不是测试模块。"""
    name = tc.get("name") or ""
    cls = (tc.get("classname") or "").split(".")
    module_segs, class_segs = cls, []
    for i, seg in enumerate(cls):
        if seg.startswith("test_"):
            module_segs, class_segs = cls[:i + 1], cls[i + 1:]
            break
    file = "/".join(module_segs) + ".py"
    parts = [file] + class_segs + ([name] if name else [])
    return "::".join(parts)


def parse_junit_red_set(junit_path: Path) -> tuple[list, set, "str | None"]:
    """(排序红集, 执行面 nodeid 集, 具名错误|None)。红 = failure/error。"""
    if not junit_path.is_file():
        return [], set(), f"junit missing: {junit_path.name}"
    try:
        root = ET.parse(junit_path).getroot()
    except ET.ParseError as exc:
        return [], set(), f"junit parse error: {exc}"
    red, executed = [], set()
    for tc in root.iter("testcase"):
        nid = junit_nodeid(tc)
        executed.add(nid)
        if tc.find("failure") is not None or tc.find("error") is not None:
            red.append(nid)
    return sorted(red), executed, None


def classify_run_error(rc, timed_out, red, junit_err) -> "str | None":
    """非零退出码必须能被红集归因：rc>0 而 junit 无红 = run_error。"""
    if timed_out:
        return "timeout"
    if junit_err:
        return junit_err
    if isinstance(rc, int) and rc < 0:
        return f"signal {-rc}"
    if isinstance(rc, int) and rc > 0 and not red:
        return f"unattributed rc={rc}: junit reports no reds"
    return None


def _load_shard_records(shards: list, key: str):
    """跨分片按 key（nodeid 或 (round,nodeid)）恰好一次；违规返回 None。"""
    recs = []
    seen: dict = {}
    for sp in shards:
        doc = json.loads(Path(sp).read_text(encoding="utf-8"))
        for r in doc["records"]:
            k = (r["round"], r["nodeid"]) if key == "round-nodeid" \
                else r[key]
            if k in seen:
                print(f"AGG_FAIL: duplicate {k} across shards: "
                      f"{seen[k]} and {sp.name}", file=sys.stderr)
                return None
            seen[k] = sp.name
            recs.append(r)
    return recs, seen


def aggregate_standalone(all_nodeids: list, shard_paths: list):
    """standalone 分片汇总：nodeid 恰好出现一次（重复/缺口 → 具名错）；
    collected=false（未出现在 junit 执行面）计入 not_collected——理论
    假绿通道必须具名（复核 F2）。"""
    loaded = _load_shard_records(shard_paths, "nodeid")
    if loaded is None:
        return None, "duplicate nodeid across shards"
    recs, seen = loaded
    missing = [n for n in all_nodeids if n not in seen]
    if missing:
        return None, f"missing {len(missing)} (e.g. {missing[:3]})"
    by_nid = {r["nodeid"]: r for r in recs}
    results = [by_nid[n] for n in all_nodeids]
    failed = [r["nodeid"] for r in results if r["red"]]
    timeouts = [r["nodeid"] for r in results if r["timeout"]]
    run_errors = [f"{r['nodeid']}: {r['run_error']}" for r in results
                  if r["run_error"]]
    zero_engine = [r["nodeid"] for r in results
                   if r.get("engine", {}).get("total", 0) == 0]
    not_collected = [r["nodeid"] for r in results if not r["collected"]]
    version_only = [r["nodeid"] for r in results
                    if r.get("engine", {}).get("version_only")]
    g5 = [f"{r['nodeid']}: {v}" for r in results for v in
          r.get("g5_violations", [])]
    g4 = [f"{r['nodeid']}: {v}" for r in results for v in
          r.get("g4_violations", [])]
    doc = {"doc": "see1684-standalone/1",
           "summary": {"nodeids": len(all_nodeids),
                       "missing": 0, "failed": len(failed),
                       "timeout": len(timeouts),
                       "run_error": len(run_errors),
                       "engine_ledger_zero": len(zero_engine),
                       "not_collected": len(not_collected),
                       "version_only_named": len(version_only),
                       "g5_violations": len(g5), "g4_violations": len(g4)},
           "nodeids": results,
           "failed_list": failed[:40], "run_error_list": run_errors[:20],
           "engine_ledger_zero_list": zero_engine[:40],
           "not_collected_list": not_collected[:40],
           "version_only_named_list": version_only[:40],
           "g5_violation_list": g5[:20], "g4_violation_list": g4[:20]}
    return doc, None


def engine_account_classify(entries: list) -> dict:
    """引擎账：total=账本条数；real=非 --version 拉起；version_only=
    有账但全为 --version 探测（具名披露面）。"""
    real = [e for e in entries if "--version" not in e]
    return {"total": len(entries), "real": len(real),
            "version_only": bool(entries) and not real}


def shim_script_text(real_godot: str, ledger_path: str) -> str:
    """记账 shim：`#exec` 行（防 inject._kind_of_executable 判 win64）、
    引擎账逐条落账本、末行 exec 真引擎。真引擎与账本路径**烘焙进脚本**——
    产品内部以净化 env 拉引擎（isolated_godot_env），靠环境变量传递会在
    子进程里丢路径（G1 引擎账会全空）。"""
    return ("#!/bin/sh\n"
            "#exec\n"
            'printf \'%s\\t%s\\t%s\\n\' "$(date +%s%N)" "$$" "$*" '
            f'>> {json.dumps(ledger_path)}\n'
            f'exec {json.dumps(real_godot)} "$@"\n')


def duration_balanced_plan(nodeids: list, durations: dict,
                           shards: int) -> list:
    """按耗时均衡的分片计划（§SPEC-031，LPT 贪心）：nodeid 按耗时降序
    （缺失项用 30.0s 缺省权重，同权重按 nodeid 字典序定稳定序）逐个放入
    当前累计耗时最小的片；返回 shards 个列表，拼接恰为 nodeids 全集
    （每条恰好一次）。"""
    if shards <= 0:
        raise ValueError(f"shards must be >= 1, got {shards}")
    load = [0.0] * shards
    plan: list = [[] for _ in range(shards)]

    def dur(nid):
        try:
            return float(durations.get(nid, 30.0))
        except (TypeError, ValueError):
            return 30.0

    ordered = sorted(nodeids, key=lambda n: (-dur(n), n))
    for nid in ordered:
        i = min(range(shards), key=lambda k: load[k])
        plan[i].append(nid)
        load[i] += dur(nid)
    return plan


def select_shard_from_plan(plan: list, shard_id: int) -> list:
    """取计划中的第 shard_id 片；越界具名（空片由 standalone 的
    EMPTY-SLICE 分支接住——计划与收集面不一致时不得静默）。"""
    if shard_id < 0 or shard_id >= len(plan):
        raise ValueError(f"shard id {shard_id} out of range "
                         f"(plan has {len(plan)} shards)")
    return list(plan[shard_id])
