"""Function identity, probe→function mapping and instrumentation census (§SPEC-006),
PR-A re-anchor (§SPEC-024): this module is now a *registry consumer*.

Identity collection delegates to `registry.functions.build_file_registry`
(fid = path + class chain + name + occurrence; leaf-token spans; standalone
lambda entries) and line ownership delegates to
`registry.manifest.build_probe_manifest_v2` (build-time fid materialization —
no downstream line-range inference). The private coverage.runner imports of
M2 are gone (§SPEC-024 debt gate): the instrumentation line set and per-entry
T census arrive through probe-manifest/2, whose collector constants remain the
single source of truth inside registry.manifest.

Eligibility stays in the risk domain (a measurement policy, not a neutral
fact): gap lanes and the eligible verdict are aggregated here from the
registry/manifest facts.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from gdtoolkit.gd2py import convert_code

from godot_qa_toolkit.gdtoolkit_compat import ensure_parser_cache_dir

ensure_parser_cache_dir()

from godot_qa_toolkit.complexity.convert_errors import convert_and_validate
from godot_qa_toolkit.registry.functions import build_file_registry
from godot_qa_toolkit.registry.manifest import build_probe_manifest_v2


@dataclass(frozen=True)
class FunctionIdentity:
    function_id: str
    name: str
    lex_path: str
    start_line: int
    end_line: int
    cc: int
    kind: str
    body_hash: str
    t_lines: tuple[int, ...] = field(default=())


def collect_function_identities(gd_source: str, file_label: str) -> list[FunctionIdentity]:
    """func_def identities from the registry (lambda entries are exposed
    separately via file_profile; §SPEC-024 incremental disclosure). Per-entry
    T line ids are backfilled from probe-manifest/2's per-function census."""
    registry = build_file_registry(gd_source, file_label)
    manifest = build_probe_manifest_v2(gd_source, registry)
    per_function = {p["fid"]: p for p in manifest["per_function"]}
    identities: list[FunctionIdentity] = []
    for entry in registry["entries"]:
        if entry["kind"] != "func_def":
            continue
        pf = per_function.get(entry["fid"], {})
        identities.append(
            FunctionIdentity(
                function_id=entry["fid"],
                name=entry["name"],
                lex_path=".".join(entry["lex_scope"] + [entry["name"]]),
                start_line=entry["start_line"],
                end_line=entry["end_line"],
                cc=entry["cc_oracle"],
                kind=entry["kind"],
                body_hash=entry["body_hash"],
                t_lines=tuple(pf.get("t_line_ids", [])),
            )
        )
    return identities


def t_census(identities: list[FunctionIdentity]) -> set[int]:
    lines: set[int] = set()
    for identity in identities:
        lines.update(identity.t_lines)
    return lines


def _probe_rows(manifest: dict) -> list[dict]:
    """probe_plan rows in the M2 assertion shape: `function_id` aliases the
    materialized fid; `owner_ambiguous` reads the build-time ownership flag
    (unowned lines keep M2 semantics — fid None, ambiguous False)."""
    return [
        {
            "probe_id": probe["probe_id"],
            "line": probe["line"],
            "function_id": probe["fid"],
            "owner_ambiguous": probe.get("ownership") == "ambiguous",
            "owner_kind": probe["owner_kind"],
        }
        for probe in manifest["probe_plan"]
    ]


def build_probe_manifest(
    gd_source: str, identities: list[dict] | None = None,
    file_label: str | None = None,
) -> tuple[list[dict], list[int]]:
    """Adapter over probe-manifest/2 returning the M2-shaped (rows, manifest)
    pair so §SPEC-006 consumers keep their assertion shape.

    `rows` add `function_id` (from the materialized fid) and
    `owner_ambiguous` (probe-manifest/2 ownership == ambiguous) per line;
    unowned lines keep M2 semantics (fid None, ambiguous False).
    """
    label = file_label
    if not label and identities:
        first = identities[0]
        fid = getattr(first, "function_id", "") or first.get("function_id", "")
        label = str(fid).split("::", 1)[0] or "unknown.gd"
    registry = build_file_registry(gd_source, file_label=label)
    manifest = build_probe_manifest_v2(gd_source, registry)
    lines = [p["line"] for p in manifest["probe_plan"]]
    return _probe_rows(manifest), lines


def _uses_sanitized_projection(gd_source: str) -> bool:
    """SEE-1769 §SPEC-003 收窄：只有被改名的**函数名或类声明名**才让文件
    不可评分——局部变量改名（如 `var from`）不影响资格（radon 名与
    registry 名仍逐一对得上）。语法漂移不吞：具名上抛。"""
    from godot_qa_toolkit.grammar_override import GrammarDriftError

    try:
        python_code = convert_code(gd_source)
    except GrammarDriftError:
        raise
    except Exception:
        return False
    try:
        from godot_qa_toolkit.complexity.sanitizer import sanitize_python_ir

        _code, report = sanitize_python_ir(python_code)
    except GrammarDriftError:
        raise
    except Exception:
        return False
    return report.has_function_or_class_rename


GAP_LANE_LAMBDA = "lambda_decision_gap"
GAP_LANE_INNER = "partial_instrumentation"
GAP_LANE_VAR_DEF = "sanitized_ir_projection"
# SEE-1769 §SPEC-003 收窄：`sanitized_ir_projection` 车道只吃「被改名的
# 函数名或类声明名」——局部变量改名不影响资格。
# SEE-1667 B-BUG-012：按调用形态识别的披露车道（资格判定不变——
# setter/纯数据/信号类文件不转为可评分，只把不合格原因写进 negatives）。
GAP_LANE_SETTER = "unowned_property_accessor"
GAP_LANE_CONVERT_ERROR = "convert_error"
LANE_NO_FUNCS = "no_instrumentable_functions"

_GAP_LANE_REASONS = {
    GAP_LANE_LAMBDA: "lambda decision bodies are outside the probe "
                     "ownership registry (lambda_gap)",
    GAP_LANE_INNER: "inner-class methods keep t_equal_i=False — "
                    "partial instrumentation lane",
    GAP_LANE_VAR_DEF: "sanitized IR projection: a function or class "
                      "declaration name was renamed during conversion",
}

# GDScript 4 属性访问器块（var x = 0: 下缩进的 set(value): / get: 行）。
_PROPERTY_ACCESSOR_RE = re.compile(r"(?m)^\s+(?:set\s*\(|get\s*[:=(])")
_SIGNAL_DECL_RE = re.compile(r"(?m)^\s*signal\s+\w+")


def negative_disclosure(profile: dict, gd_source: str) -> "tuple[str | None, str]":
    """不合格负例的车道与原因披露（SEE-1667 B-BUG-012）。

    gap_lane 在场即沿用既有车道并给出解释文案；否则按调用形态识别——
    属性访问器块（unowned 探针行）、零可插桩函数（纯信号/纯数据）；
    兜底保证 gap_lane 与 reason 双非空（不再静默）。"""
    lane = profile.get("gap_lane")
    if lane is not None:
        return lane, (profile.get("gap_reason")
                      or _GAP_LANE_REASONS.get(lane, lane))
    if _PROPERTY_ACCESSOR_RE.search(gd_source):
        return GAP_LANE_SETTER, (
            "property accessor blocks (set/get) are outside the probe "
            "ownership registry — setter lines are unowned probe rows "
            "(t_equal_i fails)")
    if not profile.get("functions"):
        if _SIGNAL_DECL_RE.search(gd_source):
            return LANE_NO_FUNCS, (
                "no instrumentable functions — file declares signals only")
        return LANE_NO_FUNCS, (
            "no instrumentable functions — pure data file (variable "
            "declarations only, no regular funcs)")
    census = profile.get("census") or {}
    if census.get("unowned"):
        return GAP_LANE_SETTER, (
            f"probe census has {census['unowned']} unowned lines without a "
            "recognized accessor form — ownership incomplete")
    return LANE_NO_FUNCS, "ineligible without a recognized disclosure form"


def _profile_functions(func_entries: list) -> list[dict]:
    """函数行（§SPEC-027 derivation input: host lambda_gap > 0 →
    cc_unmeasured）。"""
    return [
        {
            "function_id": e["fid"],
            "name": e["name"],
            "lex_path": ".".join(e["lex_scope"] + [e["name"]]),
            "start_line": e["start_line"],
            "end_line": e["end_line"],
            "cc": e["cc_oracle"],
            "kind": e["kind"],
            "body_hash": e["body_hash"],
            "lambda_gap": e["lambda_gap"],
        }
        for e in func_entries
    ]


def _profile_gap_lane(gd_source, lambda_entries, registry) -> "str | None":
    """gap 车道判定（lambda / inner_class / sanitized var-def）。"""
    if bool(lambda_entries):
        return GAP_LANE_LAMBDA
    if bool(registry.get("inner_classes")):
        return GAP_LANE_INNER
    if _uses_sanitized_projection(gd_source):
        return GAP_LANE_VAR_DEF
    return None


def _convert_error_profile(file_label: str, reason: str) -> dict:
    """SEE-1769 §SPEC-009: risk classifies same as complexity/parity — a
    conversion/product validation failure is not a read error and never
    becomes an eligible file."""
    return {
        "file": file_label,
        "functions": [],
        "lambda_entries": [],
        "probes": [],
        "manifest": [],
        "census_gaps": [],
        "per_function": [],
        "census": {"probes_total": 0, "unowned": 0, "ambiguous": 0,
                   "owners_complete": True},
        "t_total": 0,
        "i_total": 0,
        "t_equal_i": True,
        "owners_complete": True,
        "has_lambda": False,
        "has_inner_class": False,
        "eligible": False,
        "gap_lane": GAP_LANE_CONVERT_ERROR,
        "gap_reason": reason,
    }


def file_profile(gd_source: str, file_label: str) -> dict:
    """Aggregate registry + probe-manifest/2 facts into the risk eligibility
    profile (§SPEC-024). File-level `t_equal_i`/`owners_complete` degrade to
    per-entry aggregation; lambda and inner-class registry entries surface in
    the profile as incremental disclosure (§SPEC-024 disclosure gate)."""
    _, convert_error = convert_and_validate(gd_source, file_label)
    if convert_error is not None:
        return _convert_error_profile(file_label, convert_error)
    registry = build_file_registry(gd_source, file_label)
    manifest = build_probe_manifest_v2(gd_source, registry)
    census = manifest["census"]
    per_function = manifest["per_function"]
    rows = _probe_rows(manifest)
    func_entries = [e for e in registry["entries"] if e["kind"] == "func_def"]
    lambda_entries = [e for e in registry["entries"] if e["kind"] == "lambda"]
    functions = _profile_functions(func_entries)
    # per-entry aggregation (§SPEC-024: file-level facts degrade to entries);
    # inner-class rows keep t_equal_i=False, so a partial-instrumentation
    # file stays ineligible by construction. Ambiguous ownership is an
    # ownership defect (owners_complete), not a T/I mismatch.
    t_total = sum(p["t_lines"] for p in per_function)
    i_total = sum(p["i_lines"] for p in per_function)
    t_equal_i = all(p["t_equal_i"] for p in per_function) and not census.get(
        "unowned"
    )
    owners_complete = census["owners_complete"]
    gap_lane = _profile_gap_lane(gd_source, lambda_entries, registry)
    eligible = (
        gap_lane is None
        and bool(func_entries)
        and t_equal_i
        and owners_complete
    )
    return {
        "file": file_label,
        "functions": functions,
        "lambda_entries": lambda_entries,
        "probes": rows,
        "manifest": [p["line"] for p in manifest["probe_plan"]],
        "census_gaps": manifest["census_gaps"],
        "per_function": per_function,
        "census": census,
        "t_total": t_total,
        "i_total": i_total,
        "t_equal_i": t_equal_i,
        "owners_complete": owners_complete,
        "has_lambda": bool(lambda_entries),
        "has_inner_class": bool(registry.get("inner_classes")),
        "eligible": eligible,
        "gap_lane": gap_lane,
    }