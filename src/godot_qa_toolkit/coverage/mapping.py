"""coverage 的行级映射唯一真源消费（SEE-1594 §SPEC-025）。

目标：direct `measure coverage` / `measure risk` / mutation prefilter 都消费
**同一**行级归属映射（test-attribution/6），不再有第二套 direct GUT 执行路径。

本模块是唯一的覆盖消费实现，复用既有单一来源链（不复制 projection）：
- 映射缺失/过期时的续新：P4a（§SPEC-005）起经调用方透传的显式
  `prepare_fn` 构建（生产链 = cli_measure_coverage 注入的
  `attrmap.map_contract.refresh` 组合适配；本模块不再 import
  map_contract，§SPEC-035/S1 单一委托语义不变）；
- `truth_select.resolve_selection` —— 新鲜性判定，不可用即 fail-loud（续新
  已单点收口 `refresh`，调用点固定不续新，§SPEC-035/S4）；
- `coverlink.project_coverage_from_map` —— 由行事实投影 covered 行集（零第二
  次插桩、零 GUT）。

无法取得新鲜/可用映射时抛 `CoverageMappingError`（fail-loud，绝不静默回退到
旧 direct GUT）。
"""

from __future__ import annotations

from pathlib import Path

truth = __import__('importlib').import_module('godot_qa_toolkit.mutation.truth_select')  # see1819-bazel-adaptation
from godot_qa_toolkit.coverage.instrument import _collect_executable_lines


class CoverageMappingError(RuntimeError):
    """映射不可用 / 投影前置失配（fail-loud，禁止静默回退 direct GUT）。"""

    def __init__(self, reason: str, detail: str | None = None) -> None:
        super().__init__(reason if not detail else f"{reason}: {detail}")
        self.reason = reason
        self.detail = detail


def _mapping_ensure(project_root: Path, path: Path, timeout_s: int | None,
                    prepare_fn) -> None:
    """映射自动构建（mutation 同款路径；mode=off 只读跳过）。裸名二进制
    不在 PATH → 具名 fail-loud；构建失败转 CoverageMappingError（CLI 恒出
    可解析 JSON，绝不静默回退旧 direct GUT）。

    P4a（§SPEC-005）：续新动作改为显式 `prepare_fn` 注入（生产链由
    cli_measure_coverage 传入 `attrmap.map_contract.refresh` 组合适配）；
    本模块不再 import map_contract——coverage 只读域与地图维护正门解耦
    （预期图 r2.6：mapping→map_contract 边移除、cli→map_contract 计划边
    落图）。未透传 `prepare_fn` 且需要续新 → 具名失败（不设全局默认回
    调，禁止第二续新入口静默兜底）。"""
    from godot_qa_toolkit.gutexec.engine import godot_command
    import shutil as _shutil

    root = Path(project_root).resolve()
    if truth.mode() == "off":
        return
    _cmd = godot_command()
    if "/" not in _cmd and "\\" not in _cmd and _shutil.which(_cmd) is None:
        raise CoverageMappingError(
            "godot_binary_unusable",
            f"godot binary not found in PATH: {_cmd} "
            f"(set GQT_GODOT_BIN or --godot-bin)")
    if prepare_fn is None:
        # P4a：无全局默认回调——生产调用点必须透传 CLI 提供的
        # prepare_fn（attrmap.map_contract.refresh 组合适配）。
        raise CoverageMappingError(
            "attribution_map_build_failed",
            "prepare_fn missing: coverage refresh requires an explicit "
            "prepare_fn threaded from the CLI entry (P4a; no global "
            "default callback)")
    # §SPEC-032/D1（C3-R1 F3）：单一委托、失败具名——prepare_fn 失败
    # 直接转具名 CoverageMappingError，不再回退 ensure_map（双续新路径
    # 已裁）。
    try:
        prepare_fn(str(root), [str(path)], timeout_s=timeout_s or 600)
    except Exception as e:  # noqa: BLE001 — 单一委托失败具名转域
        # C3-R2 项2：备份目录残留由创建处自清（arms/diagnose mkdir 后
        # 失败自删）——此处不再做全量扫描式清理（会误删他进程刚建的目录）
        raise CoverageMappingError(
            "attribution_map_build_failed",
            f"{type(e).__name__}: {e}") from e


def _mapping_select(root: Path, path: Path, timeout_s: int | None) -> dict:
    """选面决策（fail-loud，不回退 GUT；畸形 arms_state 转具名域错误）。"""
    try:
        sel = truth.resolve_selection(str(root), str(path),
                                      timeout_s=timeout_s)
    except truth.MutationSelectionError as e:
        # SEE-1623 M10/F4：detail 用 e.detail（str(e) 已含 reason 前缀，
        # 再拼一次产生 auto_update_still_stale:… 双写）。
        raise CoverageMappingError(
            getattr(e, "reason", None) or "attribution_selection_unavailable",
            getattr(e, "detail", None) or str(e)) from e
    except (TypeError, ValueError, AttributeError) as e:
        raise CoverageMappingError(
            "attribution_map_malformed",
            f"{type(e).__name__}: {e}") from e
    if sel.get("source") != "runtime_mapping":
        raise CoverageMappingError(
            sel.get("reason") or "attribution_selection_unavailable",
            "no fresh line-level mapping for target")
    return sel


def _mapping_doc(root: Path) -> tuple:
    """映射文档装载 + 顶层 instrumentable_lines 形状守卫（投影前验证——
    防止 _projection_map_reject 的 AttributeError 被兜底 except 遮蔽成
    projection_failed，§SPEC-025/027 域命名）。返回 (map_path, doc)。"""
    # C3-R18（定案 22）：map 装载走契约只读视图（零裸读/零路径查找）。
    from godot_qa_toolkit.map_error_types import MapContractError
    _see1819_imported_13 = __import__('importlib').import_module('godot_qa_toolkit.attrmap.map_read')  # see1819-bazel-adaptation
    _mc_view = _see1819_imported_13.view

    try:
        v = _mc_view(str(root))
    except MapContractError as e:
        msg = str(e)
        code = ("no_attribution_map"
                if "no attribution map" in msg else
                "attribution_map_unusable")
        raise CoverageMappingError(code, msg) from e
    map_path = v.map_path
    doc = v.doc
    inst_all = doc.get("instrumentable_lines")
    if inst_all is None:
        inst_all = {}
    if not isinstance(inst_all, dict):
        raise CoverageMappingError(
            "attribution_map_malformed",
            f"instrumentable_lines top-level malformed: "
            f"{type(inst_all).__name__}")
    return map_path, doc


def _mapping_project(root: Path, path: Path, rel: str, doc: dict,
                     scripts: list, tests_glob: "str | None", binary_kind,
                     identity, tests_face) -> set:
    """投影 covered 行集（coverlink 单源）；失败转具名域错误。"""
    from godot_qa_toolkit.coverlink import project_coverage_from_map

    covered, why = project_coverage_from_map(
        str(root), doc, str(path), scripts, tests_glob,
        binary_kind=binary_kind, identity=identity,
        current_recipe_pristine=(doc.get("recipe_hash_pristine")),
        tests_face=tests_face)
    if covered is None:
        raise CoverageMappingError("projection_failed", why or "unknown")
    return covered


def _mapping_report(path: Path, covered: set, inst: set, scripts: list,
                    tests_glob: "str | None", face: "str | None",
                    map_path, gherkin: "dict | None" = None) -> dict:
    """投影结果聚合（total/pct/契约键集）。SEE-1631：gherkin 臂命中
    披露块（不进 covered 行集——投影保持 gut_full 单源口径）。"""
    total = len(inst)
    cov = len(covered)
    pct = round(100.0 * cov / total, 2) if total else 100.0
    out = {
        "file": str(path), "covered_lines": covered,
        "instrumentable_lines": inst, "total_lines": total,
        "covered_count": cov, "coverage_percent": pct,
        "scripts": scripts, "tests_glob": tests_glob, "face": face,
        "map_path": str(map_path),
        "source": "line_mapping_projection",
    }
    if gherkin is not None:
        out["gherkin"] = gherkin
    return out


def gherkin_projection_lines(garm: dict, rel: str) -> set:
    """目标文件上的 gherkin 命中行集（test_to_lines ∪ script_to_lines
    双车道并集）。"""
    glines: set[int] = set()
    for _ident, by_rel in (garm.get("test_to_lines") or {}).items():
        glines |= set((by_rel or {}).get(rel) or [])
    for _script, by_rel in (garm.get("script_to_lines") or {}).items():
        glines |= set((by_rel or {}).get(rel) or [])
    return glines


def _gherkin_projection_disclosure(doc: dict, rel: str,
                                   covered: set) -> "dict | None":
    """SEE-1631 §SPEC-005：coverage 投影的 gherkin 命中披露（行集/百分比
    parity 不变；仅披露 gherkin 覆盖行与 gut 投影的差集）。
    SEE-1631 §SPEC-015：gherkin 臂 state!=valid 时不得把其边当命中——
    披露转为具名 unavailable，行集不出场；valid 时披露不变。"""
    garm = (doc.get("arms") or {}).get("gherkin")
    if not isinstance(garm, dict):
        return None
    if not (garm.get("test_to_lines") or garm.get("script_to_lines")):
        return None
    gh_state = ((doc.get("arms_state") or {}).get("gherkin") or {})
    if gh_state.get("state") != "valid":
        return {"unavailable": True,
                "state": gh_state.get("state"),
                "invalid_reason": gh_state.get("invalid_reason"),
                "covered_lines": [], "gherkin_only_lines": [],
                "consumption": ("not disclosed: invalid gherkin arm edges "
                                "are not truth (state=%s)"
                                % (gh_state.get("state"),))}
    glines = gherkin_projection_lines(garm, rel)
    if not glines:
        return None
    return {"covered_lines": sorted(glines),
            "gherkin_only_lines": sorted(glines - set(covered)),
            "consumption": ("disclosed_only: projection stays gut_full "
                            "(single-source caliber unchanged)")}


def _mapping_target(project_root: Path, file_path: str) -> tuple:
    """目标锚定 + rel 解析 + 源码读入。返回 (path, rel, src)。"""
    from godot_qa_toolkit.source_io import anchor_to_project_root

    root = Path(project_root).resolve()
    path = Path(anchor_to_project_root(file_path, str(root)))
    if not path.is_file():
        raise FileNotFoundError(f"coverage target not found: {file_path}")
    try:
        rel = path.resolve().relative_to(root).as_posix()
    except ValueError as e:
        raise CoverageMappingError("target_outside_project", str(e)) from e
    return path, rel, path.read_text(encoding="utf-8")


def filter_selection_face(scripts, tests_glob: str) -> list:
    """SEE-1623 M9：显式 tests 面过滤 + 空选择面哨兵（单一出处）。

    面过滤按边界匹配：目录以 `face/` 为前缀，单文件精确相等。过滤后
    0 脚本 = 空 选择面（glob 写错或映射面不含该面）→ 具名
    CoverageMappingError——绝不静默产出权威外观的 0.0%（F1 缺陷）。"""
    face = tests_glob
    prefix = face if face.endswith("/") else face + "/"

    def _in_face(s: str) -> bool:
        s = str(s)
        return s == face or s.startswith(prefix)

    out = [s for s in scripts if _in_face(s)]
    if not out:
        raise CoverageMappingError(
            f"empty selection face: tests_glob {face!r} matched no "
            "test scripts in the mapping selection — refusing "
            "authoritative 0.0% (named sentinel; check the glob or "
            "omit --tests to cover the mapped face)")
    return out


def project_file_coverage(
    project_root: str | Path,
    file_path: str,
    tests_glob: str | None = None,
    *,
    binary_kind: str | None = None,
    identity: dict | None = None,
    timeout_s: int | None = None,
    prepare_fn=None,
) -> dict:
    """由行级映射投影单文件覆盖（唯一消费实现，零 GUT/零第二次插桩）。

    返回 {file, covered_lines(set), instrumentable_lines(set), total_lines,
    covered_count, coverage_percent, scripts, tests_glob, face, map_path,
    source}。映射缺失/失效不可自动恢复 → `CoverageMappingError`。
    P4a：需要续新时经调用方透传的 `prepare_fn` 显式构建（缺省 None 且
    需要续新 → 具名失败；vacuous 目标先短路、永不触达）。"""
    from godot_qa_toolkit.coverlink import current_tests_face

    root = Path(project_root).resolve()
    path, rel, src = _mapping_target(project_root, file_path)
    if not _collect_executable_lines(src):
        return {"file": str(path), "covered_lines": set(),
                "instrumentable_lines": set(), "total_lines": 0,
                "covered_count": 0, "coverage_percent": 100.0,
                "scripts": [], "tests_glob": tests_glob, "face": None,
                "map_path": None, "source": "vacuous"}
    _mapping_ensure(root, path, timeout_s, prepare_fn)
    sel = _mapping_select(root, path, timeout_s)
    map_path, doc = _mapping_doc(root)
    tests_face = current_tests_face(str(root))
    scripts = list(sel.get("tests") or [])
    face = tests_glob or "res://tests/"
    if tests_glob:
        # SEE-1623 M9：空选择面具名哨兵（filter_selection_face 单一出处）。
        scripts = filter_selection_face(scripts, tests_glob)
    covered = _mapping_project(root, path, rel, doc, scripts, tests_glob,
                               binary_kind, identity, tests_face)
    inst = set(doc.get("instrumentable_lines", {}).get(rel, []))
    return _mapping_report(path, covered, inst, scripts, tests_glob, face,
                           map_path,
                           gherkin=_gherkin_projection_disclosure(
                               doc, rel, covered))