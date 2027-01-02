"""GUT 基线/失败对 helpers 中立叶（SEE-1771 §SPEC-005 P1b）。

失败对解析（`_parse_failing_pairs`）、身份规范化
（`canonical_failure_pairs`）、基线失败集升级（`_parse_baseline_failures`）
与同面无插桩参数（`gutconfig_face_args`）原定义在 measurement/
orchestrator.py——arms（同域）与 mutation/runner（跨域）都经编排器
消费。归位本叶后：orchestrator 再导入自用（`acquire_lazy_baseline`
本阶段不迁移、patch 缝保留），arms/runner 直取本叶（处置 #41）。

依赖：measurement.errors（fail-loud）；measurement.exclusion_face
（gut_face 参数过滤，消费侧单一出处）。
"""
from __future__ import annotations

import re
import time

from godot_qa_toolkit.coverage.runner import looks_like_godot_launch_failure
from godot_qa_toolkit.measurement.crapbuild import _pairs_sha256
from godot_qa_toolkit.measurement.errors import MeasurementError
from godot_qa_toolkit.measurement.shadowio import _run_one_gut

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
_SCRIPT_HEADER_RE = re.compile(r"^res://\S+\.gd$")


def canonical_failure_pairs(pairs) -> "set[tuple[str, str]]":
    """SEE-1623 M8：失败对身份规范化——同一失败的未归因回显 ("", t) 与
    归因形态 (s, t) 并存时只保留归因形态。

    §SPEC-063c/064a 的双形态采集是门控判定面（裸名回显随归因实例吸收），
    但身份计数（baseline_count / meta.pairs / excluded_tests）必须按
    失败身份唯一——否则 1 个失败测试计 2 对，证据可信度受损。仅存裸名
    形态（Run Summary 截断）的对原样保留。"""
    pairs = set(pairs or ())
    scripted = {p for p in pairs if p[0]}
    scripted_names = {t for _, t in scripted}
    return scripted | {p for p in pairs
                       if not p[0] and p[1] not in scripted_names}

def _parse_baseline_failures(baseline_failures) -> "set[tuple[str, str]]":
    """§SPEC-064b：基线失败集升级为 (script, test) 身份对——同名跨脚本不
    互相吸收、未归因仅匹配未归因；裸名字符串身份歧义 → fail-closed 拒绝。
    SEE-1623 M8：双形态并存按失败身份规范化（计数不翻倍）。"""
    baseline_pairs: set[tuple[str, str]] = set()
    for entry in (baseline_failures or ()):
        if (isinstance(entry, tuple) and len(entry) == 2
                and all(isinstance(x, str) for x in entry)):
            baseline_pairs.add((entry[0], entry[1]))
        else:
            raise MeasurementError(
                f"baseline failure entry must be a (script, test) pair, "
                f"got {entry!r} — bare names are identity-ambiguous and "
                f"rejected (§SPEC-064b)")
    return canonical_failure_pairs(baseline_pairs)

def _parse_failing_pairs(gut_output: str) -> set[tuple[str, str]]:
    """§SPEC-063c/064a：失败身份解析为 (script, test) 对。运行流按脚本
    分段（res://…gd 独占一行）；Run Summary 段起脚本身份不可知，失败以
    ("", test) 未归因对纳入解析（不得静默丢弃——混合形态必须门控，
    §SPEC-064a）。gherkin 私有目录的 per-run uuid 归一为 `.gqt-run-*`
    （目录名无测试身份语义，跨 run 基线可比）。"""
    pairs: set[tuple[str, str]] = set()
    current_script = ""
    current_test = None
    in_summary = False
    for raw in gut_output.splitlines():
        line = _ANSI_RE.sub("", raw).replace("\r", "")
        s = line.strip()
        if not in_summary and "Run Summary" in s:
            in_summary = True
            current_script = ""
            current_test = None
            continue
        if not in_summary and _SCRIPT_HEADER_RE.match(s):
            current_script = re.sub(r"\.gqt-run-[0-9a-f]+", ".gqt-run-*", s)
            current_test = None
            continue
        m = re.match(r"^[*-]\s+(test_\S+)", s)
        if m:
            current_test = m.group(1)
            continue
        if "[Failed]" in line and current_test:
            pairs.add((current_script, current_test))
    return pairs

def gutconfig_face_args(recipe: dict) -> list[str]:
    """gut_full 臂的同面无插桩参数：与分片计划同源（recipe gut_face
    dirs 的并集，经 gut_dirs_after_exclusions 消费侧过滤）；空 dirs =
    GUT 读 .gutconfig 缺省面（不传 -gdir）。§SPEC-031（R4）：recipe
    exclusions 的 gut_dir 黑名单在此真正执行——被排除目录不进 -gdir 面。"""
    from godot_qa_toolkit.measurement.exclusion_face import gut_face_gut_args

    return gut_face_gut_args(recipe, recipe)


def acquire_lazy_baseline(project_root, gut_args: list[str],
                          timeout_s: int) -> "tuple[set, dict]":
    """§SPEC-060a/064b 懒基线获取（产品路径唯一实现——ensure_map 的
    归属构建与 measure run --test-attribution 都经 run_measurement 门控
    消费，harness 复用同一 helper 不另设第二套）。P4b（§SPEC-005 r2.7）
    自 orchestrator 迁入本公共家：arms 与 mutation/runner 直调本实现
    （launch-failure 判定直取 `coverage.runner.looks_like_godot_launch_
    failure` 同一函数，不复制第二份实现；GUT 通道直取 shadowio._
    run_one_gut 同一探针体）。

    触发条件在门控侧：仅当 gut_full 插桩臂观测到失败且调用方未显式
    提供基线时，跑一次**同面、无插桩** GUT 取既有失败 (script, test)
    对（共享 _run_one_gut 通道，零探针零钩子；现场获取，不跨 run
    缓存）。无运行流 / 启动失败 → MeasurementError（fail-loud，绝不
    按空基线静默继续）。"""
    t0 = time.monotonic()
    from godot_qa_toolkit.measurement.runplan_gut import run_gut_via_runplan

    r, _w = run_gut_via_runplan(
        project_root, list(gut_args), timeout_s, _run_one_gut)
    out = (r.stdout or "") + "\n" + (r.stderr or "")
    # SEE-1720 M-2②：被上限拦下的懒基线腿具名失败（不计通过）
    from godot_qa_toolkit.measurement.shadowio import leg_cap_status
    cap = leg_cap_status(r)
    if cap:
        raise MeasurementError(
            f"{cap}: lazy baseline GUT run hit a gqt resource cap "
            f"(named, not counted)")
    if looks_like_godot_launch_failure(out) or (
            "Run Summary" not in out and "[Failed]" not in out
            and "[Passed]" not in out):
        tail = " | ".join(s for s in out.splitlines() if s.strip())[-400:]
        raise MeasurementError(
            "lazy baseline acquisition failed: uninstrumented GUT run "
            f"has no run stream (rc={r.returncode}) — refusing empty "
            f"baseline (§SPEC-060a fail-loud); gut output tail: {tail!r}")
    pairs = _parse_failing_pairs(out)
    # SEE-1623 M8：身份规范化——1 个失败测试 = 1 对（双形态并存时保留
    # 归因形态）；基线计数与 pairs 披露不翻倍。
    pairs = canonical_failure_pairs(pairs)
    face = "gutconfig_default"
    if gut_args and gut_args[0].startswith("-gdir="):
        face = gut_args[0].split("=", 1)[1]
    meta = {"method": "uninstrumented_run", "lazy": True, "face": face,
            "pairs": sorted([list(p) for p in pairs]),
            "count": len(pairs), "sha256": _pairs_sha256(pairs),
            "wall_s": round(time.monotonic() - t0, 3)}
    return pairs, meta
