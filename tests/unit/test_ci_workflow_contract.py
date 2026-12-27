"""SEE-1718 §SPEC-004～006 CI 配置契约。

三条规格在这里落成可判红的断言：

- §SPEC-004：所有 workflow 的 KOL 检出都用 canonical slug
  ``Popkit-Games/KingOfLikes-Godot``，不再依赖仓库转移的 redirect；secret 名
  与检出语义（path / ref / submodules / token 表达式）不变。
- §SPEC-005：没有任何 workflow 保留面向 ``master`` 的 ``push`` 触发；
  ``ci-pytest`` 精确保留 ``pull_request`` + ``workflow_dispatch``，
  ``ci-realmachine`` 精确保留两条 ``schedule`` + ``workflow_dispatch``。
- §SPEC-006：``pytest-unit`` 矩阵 job 的显示名逐版本渲染为
  ``Fast pytest (unit + BDD, Python <version>)``；workflow 文件名与 job id
  不变。矩阵值与 job 超时由 Owner 2026-12-27 评论
  ``01a2b567-94f9-7b4d-a10a-88282e6a3a10`` 裁决定为仅 Python 3.12、
  ``timeout-minutes: 15``（取代原 SEE-1659/SEE-1718 三版本矩阵钉）。

契约以 YAML 结构断言书写：这些文件里没有可执行行为，「行为」就是 GitHub
读取到的触发器和 job 元数据，改任意一项都会改变 CI 的实际判定。
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

# PyYAML 经硬依赖 gdtoolkit（其 requires 含 pyyaml>=5.1）进入 CI 环境，
# 不需要额外的 test extra。
REPO_ROOT = Path(__file__).resolve().parents[2]
WORKFLOW_DIR = REPO_ROOT / ".github" / "workflows"

KOL_CANONICAL_SLUG = "Popkit-Games/KingOfLikes-Godot"
KOL_LEGACY_SLUG = "tadki/KingOfLikes-Godot"
KOL_SECRET_EXPR = "${{ secrets.KOL_CHECKOUT_TOKEN }}"
PYTEST_WORKFLOW = "ci-pytest.yml"
REALMACHINE_WORKFLOW = "ci-realmachine.yml"

PYTHON_VERSIONS = ["3.12"]
PYTEST_JOB_ID = "pytest-unit"
PYTEST_JOB_NAME_TEMPLATE = "Fast pytest (unit + BDD, Python ${{ matrix.python-version }})"

REALMACHINE_CRONS = ["0 4 * * *", "0 12 * * *"]


def _load(name: str) -> dict:
    path = WORKFLOW_DIR / name
    assert path.is_file(), f"workflow missing: {path}"
    with path.open(encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def _triggers(doc: dict) -> dict:
    """GitHub 的 ``on:`` 在 YAML 1.1 里解析成布尔键 True，两种形态都收。"""
    for key in ("on", True):
        if key in doc:
            raw = doc[key]
            if raw is None:
                return {}
            if isinstance(raw, list):
                return {item: None for item in raw}
            assert isinstance(raw, dict)
            return raw
    raise AssertionError("workflow has no 'on:' trigger block")


def _workflow_names() -> list[str]:
    names = sorted(p.name for p in WORKFLOW_DIR.iterdir() if p.suffix in {".yml", ".yaml"})
    assert names, f"no workflow files under {WORKFLOW_DIR}"
    return names


def _kol_checkout_steps(doc: dict) -> list[tuple[str, dict]]:
    """返回 (job_id, step)：凡 from-KOL 的 actions/checkout 步骤。"""
    found: list[tuple[str, dict]] = []
    for job_id, job in (doc.get("jobs") or {}).items():
        for step in job.get("steps") or []:
            if not isinstance(step, dict):
                continue
            with_ = step.get("with") or {}
            repository = with_.get("repository")
            if isinstance(repository, str) and "KingOfLikes" in repository:
                found.append((job_id, step))
    return found


def test_every_kol_checkout_uses_canonical_slug() -> None:
    """§SPEC-004：不再依赖 api.github.com/repos/tadki/... 的转移 redirect。"""
    checked: list[str] = []
    for name in _workflow_names():
        doc = _load(name)
        for job_id, step in _kol_checkout_steps(doc):
            repository = step["with"]["repository"]
            assert repository == KOL_CANONICAL_SLUG, (
                f"{name}:{job_id} KOL checkout 仍用 {repository!r}，"
                f"应为 canonical {KOL_CANONICAL_SLUG!r}"
            )
            checked.append(f"{name}:{job_id}")
    assert sorted(checked) == [
        f"{PYTEST_WORKFLOW}:{PYTEST_JOB_ID}",
        f"{REALMACHINE_WORKFLOW}:c3r13-loop",
        f"{REALMACHINE_WORKFLOW}:standalone-shards",
    ], f"KOL 检出点集合变化：{sorted(checked)}"


def test_no_legacy_kol_slug_anywhere_in_workflows() -> None:
    """§SPEC-004：旧 slug 完全不得残留（本地目录名 ``KingOfLikes-Godot`` 不带 owner 前缀）。"""
    for name in _workflow_names():
        text = (WORKFLOW_DIR / name).read_text(encoding="utf-8")
        assert KOL_LEGACY_SLUG not in text, f"{name} 仍引用旧 slug {KOL_LEGACY_SLUG}"


def test_kol_checkout_secret_and_semantics_unchanged() -> None:
    """§SPEC-004：secret 名与检出语义不变（真机测试行为不被改名波及）。"""
    pytest_doc = _load(PYTEST_WORKFLOW)
    pytest_steps = _kol_checkout_steps(pytest_doc)
    assert len(pytest_steps) == 1
    _, pytest_step = pytest_steps[0]
    pytest_with = pytest_step["with"]
    assert pytest_with["token"] == KOL_SECRET_EXPR
    assert pytest_with["path"] == "KingOfLikes-Godot"
    assert pytest_with["submodules"] == "recursive"

    realmachine_doc = _load(REALMACHINE_WORKFLOW)
    realmachine_steps = _kol_checkout_steps(realmachine_doc)
    assert len(realmachine_steps) == 2
    for job_id, step in realmachine_steps:
        with_ = step["with"]
        assert with_["token"] == KOL_SECRET_EXPR, f"{job_id}: token 表达式被改动"
        assert with_["path"] == "KingOfLikes-Godot", f"{job_id}: 检出路径被改动"
        assert with_["ref"] == "master", f"{job_id}: 检出分支被改动"


def test_no_workflow_pushes_on_master() -> None:
    """§SPEC-005：所有 workflow 都不得保留 master push 触发。"""
    offenders: list[str] = []
    for name in _workflow_names():
        triggers = _triggers(_load(name))
        if "push" not in triggers:
            continue
        push = triggers["push"]
        if push is None:
            offenders.append(f"{name}: push（全部分支，含 master）")
            continue
        branches = (push or {}).get("branches")
        if branches is None:
            offenders.append(f"{name}: push（未限定分支，含 master）")
        elif {"master", "main"} & {str(branch) for branch in branches}:
            offenders.append(f"{name}: push.branches={branches}")
    assert not offenders, "仍有 master push 触发：" + "; ".join(offenders)


def test_ci_pytest_triggers_are_pull_request_and_dispatch_only() -> None:
    """§SPEC-005：PR 合入只跑一遍快速门禁，保留手动触发。"""
    triggers = _triggers(_load(PYTEST_WORKFLOW))
    assert set(triggers) == {"pull_request", "workflow_dispatch"}, (
        f"{PYTEST_WORKFLOW} 触发器应为 pull_request + workflow_dispatch，"
        f"实际 {sorted(triggers)}"
    )


def test_ci_realmachine_triggers_are_two_schedules_and_dispatch() -> None:
    """§SPEC-005：真机面保留每天两次定时 + 手动触发。"""
    doc = _load(REALMACHINE_WORKFLOW)
    triggers = _triggers(doc)
    assert set(triggers) == {"schedule", "workflow_dispatch"}, (
        f"{REALMACHINE_WORKFLOW} 触发器应为 schedule + workflow_dispatch，"
        f"实际 {sorted(triggers)}"
    )
    crons = [entry["cron"] for entry in triggers["schedule"]]
    assert crons == REALMACHINE_CRONS, f"定时表达式变化：{crons}"


def test_pytest_job_display_name_reflects_fast_unit_and_bdd() -> None:
    """§SPEC-006：矩阵 check 显示名体现内容与 Python 版本；Owner 2026-12-27
    裁决钉 job 超时 15 分钟与单 3.12 矩阵（评论 `01a2b567-94f9-7b4d-a10a-88282e6a3a10`）。"""
    doc = _load(PYTEST_WORKFLOW)
    assert doc.get("name") == "ci-pytest", "workflow 显示名被改动"
    jobs = doc["jobs"]
    assert PYTEST_JOB_ID in jobs, f"job id {PYTEST_JOB_ID} 被改名"
    job = jobs[PYTEST_JOB_ID]

    matrix = job["strategy"]["matrix"]
    assert matrix["python-version"] == PYTHON_VERSIONS, (
        f"矩阵值被改动：{matrix['python-version']}"
    )
    assert job.get("timeout-minutes") == 15, (
        f"job timeout-minutes 应为 15，实际 {job.get('timeout-minutes')!r}"
    )
    assert job.get("name") == PYTEST_JOB_NAME_TEMPLATE, (
        f"job 显示名模板应为 {PYTEST_JOB_NAME_TEMPLATE!r}，实际 {job.get('name')!r}"
    )

    rendered = [
        job["name"].replace("${{ matrix.python-version }}", version)
        for version in matrix["python-version"]
    ]
    assert rendered == [f"Fast pytest (unit + BDD, Python {v})" for v in PYTHON_VERSIONS]
    assert len(set(rendered)) == len(rendered), f"显示名重复，无法分辨：{rendered}"


@pytest.mark.parametrize("workflow,expected_name", [
    (PYTEST_WORKFLOW, "ci-pytest"),
    (REALMACHINE_WORKFLOW, "ci-realmachine"),
])
def test_workflow_files_and_display_names_unchanged(workflow: str, expected_name: str) -> None:
    """§SPEC-006：workflow 文件名与其显示名保持不变。"""
    doc = _load(workflow)
    assert doc.get("name") == expected_name


PR_TYPES_SEE1754 = ["opened", "synchronize", "reopened", "ready_for_review"]
F821_GATE_STEP_ID = "f821-undefined-names-gate"


def test_ci_pytest_pull_request_types_explicit_for_ready_transition() -> None:
    """SEE-1754 §SPEC-009：``on.pull_request.types`` 显式四值——默认形态
    不含 ``ready_for_review``，draft 转 ready 不会触发检查；显式列出后
    「转 ready」恢复触发。开/推/重开三个默认类型不得回退。"""
    triggers = _triggers(_load(PYTEST_WORKFLOW))
    pr = triggers.get("pull_request")
    assert isinstance(pr, dict), (
        f"{PYTEST_WORKFLOW} pull_request 触发器应有显式 types，实际 {pr!r}")
    assert pr.get("types") == PR_TYPES_SEE1754, (
        f"{PYTEST_WORKFLOW} pull_request.types 应为 {PR_TYPES_SEE1754}，"
        f"实际 {pr.get('types')!r}")


def test_ci_pytest_draft_skip_and_dispatch_survive() -> None:
    """SEE-1754 §SPEC-009：draft 跳过（job 级 if）与 workflow_dispatch
    保留；workflow 文件与显示名不变（既有契约不回退）。"""
    doc = _load(PYTEST_WORKFLOW)
    job = doc["jobs"][PYTEST_JOB_ID]
    condition = str(job.get("if") or "")
    assert "pull_request.draft" in condition and "github.event_name" in condition, (
        f"{PYTEST_JOB_ID} 的 draft 跳过条件丢失：{condition!r}")
    assert "workflow_dispatch" in _triggers(doc), "workflow_dispatch 触发器丢失"
    assert doc.get("name") == "ci-pytest"


def test_ci_pytest_runs_full_tree_f821_gate_after_install() -> None:
    """SEE-1754 §SPEC-009：安装后跑全树 ``ruff check --select F821 .``
    静态门——模块级标志未定义、``sys`` 未 import 这类缺陷在 CI 拦下。"""
    doc = _load(PYTEST_WORKFLOW)
    steps = doc["jobs"][PYTEST_JOB_ID]["steps"]
    names = [s.get("name") or "" for s in steps]
    gate_idx = [i for i, n in enumerate(names) if n == F821_GATE_STEP_ID]
    assert gate_idx, f"缺 {F821_GATE_STEP_ID} 步骤：{names}"
    install_idx = next(i for i, n in enumerate(names)
                       if str(n).startswith("Install"))
    assert gate_idx[0] > install_idx, "F821 门必须在 Install 之后执行"
    script = str(steps[gate_idx[0]].get("run") or "")
    assert "ruff check --select F821 ." in script, (
        f"F821 门命令被改动：{script!r}")


def test_test_extra_pins_ruff() -> None:
    """SEE-1754 §SPEC-009：ruff 经 test extra 进入 CI 安装面
    （pip install -e '.[test]' 是 CI 五处安装点的唯一入口）。
    pyproject 解析走文本切片——tomllib 是 3.11+ stdlib，测试树禁用
    （SEE-1726 py310 兼容门）。"""
    text = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    marker = "[project.optional-dependencies]"
    start = text.index(marker)
    section = text[start:text.index("\n[", start + len(marker))]
    ruff_lines = [line.strip().strip('"') for line in section.splitlines()
                  if line.strip().startswith('"ruff')]
    assert ruff_lines, f"test extra 缺 ruff 钉版：{section!r}"
    assert ruff_lines[0].startswith("ruff=="), (
        f"ruff 必须钉版（Owner 依赖政策）：{ruff_lines[0]!r}")
