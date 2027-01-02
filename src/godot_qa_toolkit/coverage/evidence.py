"""Coverage evidence v2: bundle construction and explicit legacy-sink
pruning (§SPEC-025/026).

SEE-1594 S1：direct coverage 的 sink/`--recover` 执行面已随旧 GUT 路径退役
（coverage 答案由行级映射投影生成，bundle 由投影合成）；`--prune-sinks`
仅保留为历史 `qa-coverage-hits-*` 文件的清理，**不再是覆盖来源**。

- bundle (`coverage-evidence/2`)：由 `run_coverage` 从映射投影写入
  （hits_lines 来自映射行事实；probes_fired 取自映射 `arms_state`），
  或由失败路径写入失败 bundle（gut_ok=False / run_error=True）。
- `--prune-sinks` (W1 ruling): explicit cleanup of `qa-coverage-hits-*` files
  older than the retention period (default 7 days). user:// lives under the
  user's HOME — silent automatic sweeps are out of scope by ruling.
"""

from __future__ import annotations
from godot_qa_toolkit.digest import sha256_text as _digest_text

import hashlib
import json
import os
import re
import time
import uuid
from pathlib import Path

from godot_qa_toolkit.registry.functions import build_file_registry
from godot_qa_toolkit.registry.manifest import build_probe_manifest_v2
from godot_qa_toolkit.gutexec.env_config import env_get

EVIDENCE_VERSION = "coverage-evidence/2"
SINK_PREFIX = "qa-coverage-hits-"
RETENTION_DAYS = 7

def make_run_uuid() -> str:
    return str(uuid.uuid4())

def sink_name_for(run_uuid: str) -> str:
    return f"{SINK_PREFIX}{run_uuid}.txt"

def sha256_text(text: str) -> str:
    return _digest_text(text)

def evidence_dir_for(evidence_out: str | None) -> Path:
    return Path(evidence_out) if evidence_out else Path.cwd()

def write_run_record(evidence_dir: Path, record: dict,
                     name_suffix: str = "") -> None:
    """Atomic write: recovery treats a malformed record as failed-start and
    reports it — it must never observe a half-written record as valid.
    name_suffix disambiguates batch-mode records that share one run_uuid
    across files (batch/measurement: per-file key8 suffix)."""
    evidence_dir.mkdir(parents=True, exist_ok=True)
    tmp = evidence_dir / f"{record['run_uuid']}{name_suffix}.record.tmp"
    tmp.write_text(
        json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    tmp.replace(evidence_dir / f"{record['run_uuid']}{name_suffix}.record.json")

def read_run_record(evidence_dir: Path, run_uuid: str) -> dict | None:
    record_path = evidence_dir / f"{run_uuid}.record.json"
    if not record_path.is_file():
        return None
    try:
        return json.loads(record_path.read_text(encoding="utf-8"))
    except ValueError:
        return {"run_uuid": run_uuid, "status": "record_corrupt"}

def update_run_record(evidence_dir: Path, run_uuid: str,
                      name_suffix: str = "", **fields) -> None:
    record = (read_run_record(evidence_dir, run_uuid)
              or {"run_uuid": run_uuid})
    record.update(fields)
    write_run_record(evidence_dir, record, name_suffix=name_suffix)

def _resolve_arm(tests_glob: str | None, arm: str | None) -> str:
    # §SPEC-037：recipe.arm 显式参数注入（measurement 编排器传入）；
    # 不传 arm 时保留 tests_glob 推断（既有调用方 stdout 契约零漂移）。
    # SEE-1624 D-n4：退役臂名 'acceptance' → 具名拒绝（禁止静默落旧名）。
    if arm == "acceptance":
        raise ValueError(
            "arm name 'acceptance' is retired — use 'gherkin' "
            "(fail-loud: the retired arm name is never emitted silently)")
    if arm is not None:
        return arm
    return "gut_core" if tests_glob else "gut_full"

def build_run_record(
    *,
    run_uuid: str,
    file_path: str,
    gd_source: str,
    tests_glob: str | None,
    probe_manifest: dict,
    arm: str | None = None,
) -> dict:
    return {
        "run_uuid": run_uuid,
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "target": {
            "file": file_path,
            "sha256": sha256_text(gd_source),
        },
        "recipe": {
            "arm": _resolve_arm(tests_glob, arm),
            "tests_glob": tests_glob or "res://tests/",
        },
        "status": "started",
        "probe_manifest": probe_manifest,
    }

def _bundle_rows(manifest: dict, registry: dict, hits: set) -> tuple:
    """T/I/C 三表 + entry_states（per-entry measured/partial 车道）。

    inner-class 方法按设计被插桩剪枝 → partial_instrumentation（t_equal_i
    恒 False）。"""
    t_rows: list[dict] = []
    i_rows: list[dict] = []
    c_rows: list[dict] = []
    entry_states: list[dict] = []
    per_function = {p["fid"]: p for p in manifest["per_function"]}
    instrumentable_fids = {
        e["fid"] for e in registry["entries"] if e["instrumentable"]
    }
    for entry in registry["entries"]:
        fid = entry["fid"]
        pf = per_function.get(fid, {})
        t_ids = list(pf.get("t_line_ids", []))
        i_ids = sorted(
            p["line"] for p in manifest["probe_plan"] if p["fid"] == fid
        )
        covered_ids = sorted(line for line in i_ids if line in hits)
        t_rows.append(
            {"fid": fid, "kind": entry["kind"],
             "t_lines": len(t_ids), "line_ids": t_ids}
        )
        i_rows.append({"fid": fid, "i_lines": len(i_ids)})
        c_rows.append(
            {"fid": fid, "covered": len(covered_ids),
             "covered_line_ids": covered_ids}
        )
        if fid in instrumentable_fids:
            entry_states.append(
                {"fid": fid,
                 "state": ("measured" if len(t_ids) == len(i_ids)
                           else "partial_instrumentation"),
                 "t_equal_i": len(t_ids) == len(i_ids)}
            )
        else:
            entry_states.append(
                {"fid": fid, "state": "partial_instrumentation",
                 "t_equal_i": False}
            )
    return t_rows, i_rows, c_rows, entry_states

def _bundle_header(run_uuid: str, file_path: str, gd_source: str,
                   tests_glob: "str | None", recovered: bool,
                   manifest: dict, arm: "str | None") -> dict:
    """bundle 头段：evidence_version / target / recipe / probe_manifest。"""
    return {
        "evidence_version": EVIDENCE_VERSION,
        "run_uuid": run_uuid,
        "recovered": recovered,
        "target": {"file": file_path, "sha256": sha256_text(gd_source)},
        "recipe": {
            "arm": _resolve_arm(tests_glob, arm),
            "tests_glob": tests_glob or "res://tests/",
        },
        "probe_manifest": {
            "manifest_version": "probe-manifest/2",
            "inline": manifest,
        },
    }

def build_bundle(
    *,
    run_uuid: str,
    file_path: str,
    gd_source: str,
    tests_glob: str | None,
    hits_lines: list[int],
    probes_fired: int,
    gut_ok: bool,
    run_error: bool,
    timeout: bool,
    zero_tests: bool,
    vacuous: bool,
    recovered: bool = False,
    registry: dict | None = None,
    probe_manifest: dict | None = None,
    arm: str | None = None,
) -> dict:
    """Assemble the `coverage-evidence/2` bundle (T/I/C rows, sentinels,
    per-entry states). §SPEC-030: pass registry/probe_manifest in to avoid a
    second lark parse per run."""
    if registry is None:
        registry = build_file_registry(gd_source, file_label=file_path)
    if probe_manifest is None:
        probe_manifest = build_probe_manifest_v2(gd_source, registry)
    hits = set(hits_lines)
    t_rows, i_rows, c_rows, entry_states = _bundle_rows(
        probe_manifest, registry, hits)
    file_state = "vacuous" if not registry["entries"] else "bundle_only"
    doc = _bundle_header(run_uuid, file_path, gd_source, tests_glob,
                         recovered, probe_manifest, arm)
    doc.update({
        "T": t_rows,
        "I": i_rows,
        "C": c_rows,
        "census_gaps": probe_manifest["census_gaps"],
        "sentinels": {
            "probes_fired": probes_fired,
            "vacuous": vacuous,
            "run_error": run_error,
            "timeout": timeout,
            "zero_tests": zero_tests,
            "gut_ok": gut_ok,
            "transport_anomaly": 0,
        },
        "entry_states": entry_states,
        "file_state": file_state,
    })
    return doc
def write_bundle(evidence_dir: Path, bundle: dict,
                 name_suffix: str = "") -> Path:
    evidence_dir.mkdir(parents=True, exist_ok=True)
    # name_suffix: batch 模式（measurement run）同臂所有文件共享 run_uuid，无后缀
    # 会互相覆盖——每臂只剩最后一份 bundle（R3 实证缺陷）。
    out = evidence_dir / f"{bundle['run_uuid']}{name_suffix}.json"
    out.write_text(
        json.dumps(bundle, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return out

def prune_sinks(project_root: str, retention_days: int = RETENTION_DAYS) -> dict:
    """Explicit cleanup of `qa-coverage-hits-*` files older than the
    retention period (W1 ruling: user:// lives under HOME — no implicit
    automatic sweeps). Returns what was deleted for the report."""
    now = time.time()
    deleted: list[str] = []
    checked_dirs: list[Path] = []
    user_dir = _resolve_user_sink_dir(project_root)
    if user_dir:
        checked_dirs.append(Path(user_dir))
    checked_dirs.append(Path(project_root))
    for d in checked_dirs:
        if not d.is_dir():
            continue
        for f in d.glob(f"{SINK_PREFIX}*"):
            try:
                age_days = (now - f.stat().st_mtime) / 86400
                if age_days > retention_days:
                    f.unlink()
                    deleted.append(str(f))
            except OSError:
                continue
    return {
        "deleted": deleted,
        "retention_days": retention_days,
        "dirs_checked": [str(d) for d in checked_dirs],
    }

def clear_sink(sink_path: str | None, project_root: str,
               sink_name: str) -> None:
    """Delete this run's sink after the bundle landed (evidence moved).

    §SPEC-041 (D1): probes write the sink under user:// — the project-root
    copy is only a non-user:// fallback. Clearing must cover the actual
    write location or every Linux-channel run leaks its sink; unlink
    failure is fail-loud, never silent."""
    if sink_path and Path(sink_path).is_file():
        Path(sink_path).unlink()
    local = Path(project_root) / sink_name
    if local.is_file():
        local.unlink()
    user_sink = _resolve_user_sink(project_root, sink_name)
    if user_sink:
        us = Path(user_sink)
        if us.is_file():
            try:
                us.unlink()
            except OSError as e:
                raise RuntimeError(
                    f"clear_sink failed to remove user:// sink {us}: {e}"
                ) from e


def _windows_appdata_from_wsl() -> str | None:
    """WSL 下探测 Windows APPDATA 挂载点（win64 godot 的 user:// 落点）。

    返回 /mnt/<drive>/Users/<user>/AppData/Roaming 形式路径；非 WSL 环境返回 None。
    """
    for drive in ("c", "d", "e"):
        base = Path(f"/mnt/{drive}/Users")
        if not base.is_dir():
            continue
        try:
            users = [p for p in base.iterdir()
                     if p.is_dir() and (p / "AppData" / "Roaming" / "Godot").is_dir()]
        except OSError:
            continue
        if users:
            return str(users[0] / "AppData" / "Roaming")
    return None

def _resolve_user_sink_dir(project_root: str) -> str | None:
    """user:// sink DIRECTORY for the project (prune-sinks sweeps here)."""
    sink = _resolve_user_sink(project_root, "qa-coverage-hits-probe.txt")
    if sink:
        from pathlib import Path as _P
        return str(_P(sink).parent)
    return None

def _resolve_user_sink(project_root: str, sink_name: str) -> str | None:
    """定位 user:// sink 的 OS 路径（win64/Linux 两侧均可靠）。

    project 名取自 project.godot 的 config/name（缺省回退目录名）。
    找不到 app_userdata 目录时返回 None（读取端回退项目根 sink）。
    """
    project_name = None
    pg = Path(project_root) / "project.godot"
    if pg.is_file():
        m = re.search(r'config/name\s*=\s*"([^"]+)"', pg.read_text(encoding="utf-8"))
        if m:
            project_name = m.group(1)
    if not project_name:
        project_name = Path(project_root).resolve().name

    candidates = [
        os.path.expanduser(f"~/.local/share/godot/app_userdata/{project_name}"),
        os.path.expanduser(f"~/Library/Application Support/Godot/app_userdata/{project_name}"),
        os.path.join(env_get("APPDATA", ""), "Godot", "app_userdata", project_name),
    ]
    # win64 godot 跑在 WSL 侧：探针写进 Windows APPDATA（/mnt/c/Users/<user>/...），
    # Linux 侧 runner 必须跨过去读——否则 sink 永远"不存在"，探针点火被误判为 0
    # （硬化 实机实证：sink 写满 23940 行命中却读不到）。
    appdata_win = _windows_appdata_from_wsl()
    if appdata_win:
        candidates.append(os.path.join(
            appdata_win, "Godot", "app_userdata", project_name))
    for c in candidates:
        if c and os.path.isfile(os.path.join(c, sink_name)):
            return os.path.join(c, sink_name)
    return None
