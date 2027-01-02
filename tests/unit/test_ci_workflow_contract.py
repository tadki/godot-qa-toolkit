"""SEE-1718 §SPEC-004～006 + SEE-1821 换门契约（§SPEC-C2 / CMP-9）。

按《大计划》v1.3 §4「门禁前后对照」表逐项做 YAML 结构断言，强度不降为恒真：

- 旧门退役与通用红线：``ci-pytest.yml`` 已删除；所有 workflow 无面向 ``master``
  的 ``push``；全部 KOL 检出用 canonical slug ``Popkit-Games/KingOfLikes-Godot``、
  不残留旧 slug，secret 名与检出语义精确匹配（``ci-realmachine.yml`` 两处
  ``ref: master`` + ``native-fast-pytest`` 一处 ``ref: ae05b3e5...``）。
- ``ci-bazel.yml``（两条必需检查门）：job 集合与显示名精确等于
  ``{affected-fast-pytest: "Fast pytest (affected)",
  affected-real-godot: "Real-Godot tests (affected)"}``；两 job ``if`` 含
  ``pull_request.draft`` 且不含 ``shared/``；``pull_request.types`` 恰为四值
  含 ``ready_for_review``；命令带各自 ``--test_tag_filters``；零 ``pip install``；
  Bazel 8.9.0 官方直链 + sha256 核对；``actions/cache`` 恰 3 个窄路径条目且
  key/restore-keys 合模板；``actions/setup-node@v4``（``20``）在 KOL tar 步骤前；
  KOL tar 无 ``|| true`` / ``|| echo``；JUnit 上传步骤 ``if`` 含 ``always()``。
- ``ci-bazel-prewarm.yml``：``on`` 键集合恰为 ``{"schedule", "workflow_dispatch"}``
  （无 ``pull_request``），cron ``17 3 * * *``；无 ``pip install``；同模板三窄缓存；
  快慢两车道全量预热命令齐；KOL tar 无吞错。
- ``ci-realmachine.yml``（巡检层）：cron 仅 ``0 4 * * *`` 一班（每天一次，
  北京时间 12:00，依 Owner 2026-12-29 指令 §SPEC-CRON1）与手动触发；
  ``standalone-aggregate.if`` 含 ``always()`` 且 ``needs`` 含 ``standalone-shards``；
  ``standalone-shards`` / ``negative-probes`` 原生命令保留；``native-fast-pytest``
  存在且脚本无 ``bazel``，含 ``pip install -e '.[test]'``、两份合并报告文件名、
  三条原生命令字面、``actions/setup-node``、``if: always()`` 报告上传步骤；
  两份报告文件名仅出现在该 job；``notify-red.needs`` 含 ``native-fast-pytest``
  与 ``standalone-aggregate``。
- ``pyproject.toml``：``requires-python == ">=3.12"``；test extra 钉 ``ruff==``。

契约以 YAML 结构断言书写：这些文件里没有可执行行为，「行为」就是 GitHub
读取到的触发器和 job 元数据，改任意一项都会改变 CI 的实际判定。
"""


from __future__ import annotations  # gazelle:include_dep //:cat_.github_all_info,//:cat_root_all_info


import json
from pathlib import Path
import re
import tomllib

import yaml

# PyYAML 经硬依赖 gdtoolkit（其 requires 含 pyyaml>=5.1）进入 CI 环境，
# 不需要额外的 test extra。
REPO_ROOT = Path(__file__).parents[2]
WORKFLOW_DIR = REPO_ROOT / ".github" / "workflows"

KOL_CANONICAL_SLUG = "Popkit-Games/KingOfLikes-Godot"
KOL_LEGACY_SLUG = "tadki/KingOfLikes-Godot"
KOL_SECRET_EXPR = "${{ secrets.KOL_CHECKOUT_TOKEN }}"
OLD_PYTEST_WORKFLOW = "ci-pytest.yml"
BAZEL_WORKFLOW = "ci-bazel.yml"
PREWARM_WORKFLOW = "ci-bazel-prewarm.yml"
REALMACHINE_WORKFLOW = "ci-realmachine.yml"

REALMACHINE_CRONS = ["0 4 * * *"]
PREWARM_CRON = "17 3 * * *"
PR_TYPES_SEE1754 = ["opened", "synchronize", "reopened", "ready_for_review"]
KOL_TREE2_REF = "ae05b3e52f3465530f09d0630949493a849586f5"

BAZEL_JOBS = {
    "affected-fast-pytest": "Fast pytest (affected)",
    "affected-real-godot": "Real-Godot tests (affected)",
}
BAZEL_URL = (
    "https://github.com/bazelbuild/bazel/releases/download/8.9.0/"
    "bazel-8.9.0-linux-x86_64"
)
BAZEL_SHA256 = (
    "bc4b5efbaf8b1d85913fb0e6873e40e4d9b33244d30cbbbbcd1b7835d940f8fa"
)
CACHE_PATHS = [
    "~/.cache/bazel-bin/8.9.0",
    "~/.cache/bazel/*/cache/repos",
    "~/.cache/bazel-disk-cache",
]
CACHE_KEY_HASH = "${{ hashFiles('MODULE.bazel', 'requirements_lock.txt') }}"
CACHE_TEMPLATE = {
    "~/.cache/bazel-bin/8.9.0": {
        "key": "bazel-bin-${{ runner.os }}-8.9.0-bc4b5efb",
        "restore": [],
    },
    "~/.cache/bazel/*/cache/repos": {
        "key": (
            "bazel-repos-${{ runner.os }}-"
            f"{CACHE_KEY_HASH}-${{{{ github.job }}}}-${{{{ github.sha }}}}"
        ),
        "restore": [
            f"bazel-repos-${{{{ runner.os }}}}-{CACHE_KEY_HASH}-${{{{ github.job }}}}-",
            f"bazel-repos-${{{{ runner.os }}}}-{CACHE_KEY_HASH}-",
        ],
    },
    "~/.cache/bazel-disk-cache": {
        "key": (
            "bazel-disk-${{ runner.os }}-"
            f"{CACHE_KEY_HASH}-${{{{ github.job }}}}-${{{{ github.sha }}}}"
        ),
        "restore": [
            f"bazel-disk-${{{{ runner.os }}}}-{CACHE_KEY_HASH}-${{{{ github.job }}}}-",
            f"bazel-disk-${{{{ runner.os }}}}-{CACHE_KEY_HASH}-",
        ],
    },
}
THIRD_PARTY_MARKER = "third_party/kol-232a1580.tar.gz"
NATIVE_REPORT_FILES = ["bdd-step-resolution.json", "pytest-run.json"]
F821_CMD = "ruff check --select F821 ."
IMPORT_COMPILEALL = "python -m compileall -q src/godot_qa_toolkit"
COMPLEXITY_CMD = "gqt measure complexity tests/fixtures/complex.gd --warn 10 --max 15"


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


def _steps_text(job: dict) -> str:
    return "\n".join(json.dumps(step, ensure_ascii=False)
                     for step in job.get("steps") or [] if isinstance(step, dict))


def _json(obj) -> str:
    return json.dumps(obj, ensure_ascii=False)


def _step_index(steps: list, needle: str) -> int:
    for i, step in enumerate(steps):
        if needle in _json(step):
            return i
    raise AssertionError(f"step containing {needle!r} not found")


def test_old_ci_pytest_workflow_retired() -> None:
    """SEE-1821：旧必需检查 ``ci-pytest.yml`` 已退役（原生对照平移到
    ``ci-realmachine.yml`` 的 ``native-fast-pytest``）；全部 workflow 的 KOL
    检出用 canonical slug（不再依赖 transition redirect）。"""
    assert not (WORKFLOW_DIR / OLD_PYTEST_WORKFLOW).exists(), (
        f"{OLD_PYTEST_WORKFLOW} 应已删除（SEE-1821 换门）"
    )
    assert _workflow_names() == sorted([
        BAZEL_WORKFLOW,
        PREWARM_WORKFLOW,
        REALMACHINE_WORKFLOW,
    ])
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
        f"{REALMACHINE_WORKFLOW}:c3r13-loop",
        f"{REALMACHINE_WORKFLOW}:native-fast-pytest",
        f"{REALMACHINE_WORKFLOW}:standalone-shards",
    ], f"KOL 检出点集合变化：{sorted(checked)}"
    # 防回归：_kol_checkout_steps 只收 from-KOL 的检出步骤；非 KOL 仓库的
    # actions/checkout 不得混入 canonical slug 校验集合。
    synthetic = {
        "jobs": {
            "other": {
                "steps": [
                    {"uses": "actions/checkout@v4",
                     "with": {"repository": "example/Other-Repo"}},
                    {"uses": "actions/checkout@v4",
                     "with": {"repository": KOL_CANONICAL_SLUG}},
                ],
            },
        },
    }
    synthetic_hits = _kol_checkout_steps(synthetic)
    assert len(synthetic_hits) == 1, (
        f"非 KOL 仓库检出不应混入：{synthetic_hits!r}"
    )
    assert synthetic_hits[0][1]["with"]["repository"] == KOL_CANONICAL_SLUG


def test_no_legacy_kol_slug_anywhere_in_workflows() -> None:
    """§SPEC-004：旧 slug 完全不得残留（本地目录名 ``KingOfLikes-Godot`` 不带 owner 前缀）。"""
    for name in _workflow_names():
        text = (WORKFLOW_DIR / name).read_text(encoding="utf-8")
        assert KOL_LEGACY_SLUG not in text, f"{name} 仍引用旧 slug {KOL_LEGACY_SLUG}"


def test_kol_checkout_secret_and_semantics_unchanged() -> None:
    """§SPEC-004 + SEE-1821：secret 名与检出语义不变；``native-fast-pytest`` 用
    树 2 钉值 ``ae05b3e5...`` 并以 ``submodules: recursive`` 检出。"""
    realmachine_doc = _load(REALMACHINE_WORKFLOW)
    steps = _kol_checkout_steps(realmachine_doc)
    by_job = {job_id: step["with"] for job_id, step in steps}
    assert sorted(by_job) == [
        "c3r13-loop",
        "native-fast-pytest",
        "standalone-shards",
    ]
    for job_id, with_ in by_job.items():
        assert with_["token"] == KOL_SECRET_EXPR, f"{job_id}: token 表达式被改动"
        assert with_["path"] == "KingOfLikes-Godot", f"{job_id}: 检出路径被改动"
    for job_id in ("standalone-shards", "c3r13-loop"):
        assert by_job[job_id]["ref"] == "master", f"{job_id}: 检出分支被改动"
    native = by_job["native-fast-pytest"]
    assert native["ref"] == KOL_TREE2_REF, (
        f"native-fast-pytest ref 应为树 2 钉值 {KOL_TREE2_REF}，实际 {native['ref']!r}"
    )
    assert native["submodules"] == "recursive"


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


def test_ci_bazel_triggers_pr_master_with_ready_for_review() -> None:
    """SEE-1821：``ci-bazel.yml`` 触发只留 ``pull_request``（master + 显式四值
    types）与 ``workflow_dispatch``；Draft 转 ready 由 ``ready_for_review`` 触发。"""
    triggers = _triggers(_load(BAZEL_WORKFLOW))
    assert set(triggers) == {"pull_request", "workflow_dispatch"}, (
        f"{BAZEL_WORKFLOW} 触发器应为 pull_request + workflow_dispatch，实际 {sorted(triggers)}"
    )
    pr = triggers["pull_request"]
    assert pr.get("branches") == ["master"], f"pull_request.branches 应为 [master]：{pr.get('branches')!r}"
    assert pr.get("types") == PR_TYPES_SEE1754, (
        f"pull_request.types 应为 {PR_TYPES_SEE1754}，实际 {pr.get('types')!r}"
    )


def test_ci_bazel_jobs_names_and_draft_guard() -> None:
    """SEE-1821 §1.1/§1.5：job 集合、显示名精确等于两条必需检查名；两 job 的
    ``if`` 只按 Draft 跳过（含 ``pull_request.draft``、不含 ``shared/`` 分支
    硬编码）；timeout 30 / 60 分钟。"""
    doc = _load(BAZEL_WORKFLOW)
    assert doc.get("name") == "ci-bazel"
    jobs = doc["jobs"]
    assert set(jobs) == set(BAZEL_JOBS), f"ci-bazel job 集合变化：{sorted(jobs)}"
    for job_id, display in BAZEL_JOBS.items():
        job = jobs[job_id]
        assert job.get("name") == display, f"{job_id} 显示名应为 {display!r}，实际 {job.get('name')!r}"
        condition = str(job.get("if") or "")
        assert "pull_request.draft" in condition and "github.event_name" in condition, (
            f"{job_id} 的 Draft 跳过条件丢失：{condition!r}"
        )
        assert "shared/" not in condition, f"{job_id} if 仍硬编码分支：{condition!r}"
    assert jobs["affected-fast-pytest"].get("timeout-minutes") == 30
    assert jobs["affected-real-godot"].get("timeout-minutes") == 60


def test_ci_bazel_test_commands() -> None:
    """SEE-1821 §1.1：日常 CI 命令逐字等于 §6 ``CI_BAZEL_TEST_CMDS``（不带
    ``--nocache_test_results``，不带 ``--keep_going``）。"""
    jobs = _load(BAZEL_WORKFLOW)["jobs"]
    expected = {
        "affected-fast-pytest":
            "bazel test --test_tag_filters=-real_godot //... --test_output=summary",
        "affected-real-godot":
            "bazel test --test_tag_filters=real_godot //... --local_test_jobs=4 --test_output=summary",
    }
    for job_id, cmd in expected.items():
        job = jobs[job_id]
        runs = [str(step.get("run") or "").strip() for step in job["steps"]
                if isinstance(step, dict) and step.get("run")]
        assert cmd in runs, f"{job_id} 缺定稿命令 {cmd!r}：{runs}"
        assert "pip install" not in _steps_text(job), f"{job_id} 出现 pip install"
        assert "--nocache_test_results" not in cmd and "--keep_going" not in cmd
    text = (WORKFLOW_DIR / BAZEL_WORKFLOW).read_text(encoding="utf-8")
    assert "pip install" not in text
    for job_id in BAZEL_JOBS:
        steps = jobs[job_id]["steps"]
        install = steps[_step_index(steps, "Install Bazel 8.9.0")]
        run = str(install.get("run") or "")
        assert BAZEL_URL in run, f"{job_id}: Bazel 下载 URL 缺失"
        assert BAZEL_SHA256 in run and "sha256sum -c" in run, f"{job_id}: sha256 核对缺失"
    # 防回归：_step_index 找不到步骤必须显式抛 AssertionError（fail-fast），
    # 不得静默返回哨兵值让后续断言在错误步骤上继续。
    missing_raised = False
    try:
        _step_index([{"name": "probe"}], "__see1821_missing_step__")
    except AssertionError:
        missing_raised = True
    assert missing_raised, "_step_index 对缺失步骤必须抛 AssertionError"


def test_narrow_cache_entries_follow_template() -> None:
    """SEE-1821 §1.1/§6：``actions/cache`` 恰 3 条窄缓存（Bazel 本体、repository
    cache、disk cache），path 精确等于三窄路径（无裸 ``~/.cache/bazel``），
    key/restore-keys 与公共模板逐字一致（PR restore-keys 命中 master 预热 key）；
    ``ci-bazel.yml``（两 job 共用同一模板表达式、按 ``github.job`` 隔离缓存 key）
    与 ``ci-bazel-prewarm.yml`` 一致。"""
    for workflow in (BAZEL_WORKFLOW, PREWARM_WORKFLOW):
        doc = _load(workflow)
        per_job: dict[str, list] = {}
        for job_id, job in doc["jobs"].items():
            entries = [(s["with"]) for s in job["steps"]
                       if isinstance(s, dict) and s.get("uses") == "actions/cache@v4"]
            assert len(entries) == 3, f"{workflow}:{job_id} actions/cache 应恰 3 条，实际 {len(entries)}"
            for with_ in entries:
                path = with_["path"]
                assert path in CACHE_TEMPLATE, f"{job_id}: 非三窄缓存路径 {path!r}"
                assert with_["key"] == CACHE_TEMPLATE[path]["key"], f"{job_id}: key 偏离模板 {with_['key']!r}"
                restore = [ln.strip() for ln in str(with_.get("restore-keys") or "").splitlines() if ln.strip()]
                assert restore == CACHE_TEMPLATE[path]["restore"], f"{job_id}: restore-keys 偏离模板 {restore!r}"
            per_job[job_id] = sorted(w["path"] for w in entries)
        for job_id, paths in per_job.items():
            assert paths == sorted(CACHE_PATHS), f"{workflow}:{job_id} 缓存路径集合变化：{paths}"


def test_kol_tar_failfast_and_node20_order() -> None:
    """SEE-1821 §1.1：``actions/setup-node@v4``（``20``）在 KOL tar 步骤之前；KOL
    制 tar 步骤无 ``|| true`` / ``|| echo`` 吞错，token 走局部 ``git -C ... config`` 注入，
    无步骤级 ``if: env.KOL_TOKEN != ''`` 静默跳过（ci-bazel 与 prewarm 同验）。"""
    for workflow in (BAZEL_WORKFLOW, PREWARM_WORKFLOW):
        doc = _load(workflow)
        for job_id, job in doc["jobs"].items():
            steps = job["steps"]
            node_idx = _step_index(steps, "actions/setup-node@v4")
            assert steps[node_idx]["with"]["node-version"] == "20", f"{job_id}: node-version 应为 20"
            tar_idx = next(i for i, s in enumerate(steps)
                           if isinstance(s, dict) and THIRD_PARTY_MARKER in _json(s))
            assert node_idx < tar_idx, f"{job_id}: setup-node 必须在 KOL tar 步骤之前"
            tar = steps[tar_idx]
            assert "env.KOL_TOKEN" not in str(tar.get("if") or ""), f"{job_id}: KOL tar 不得静默跳过"
            run = str(tar.get("run") or "")
            assert "|| true" not in run and "|| echo" not in run, f"{job_id}: KOL tar 含吞错"
            assert "KOL tar fail-fast: KOL_CHECKOUT_TOKEN is empty" in run
            assert "x-access-token:${KOL_TOKEN}@github.com" in run
            assert "make_kol_tree2_tar.sh" in run
        full = (WORKFLOW_DIR / workflow).read_text(encoding="utf-8")
        assert "|| true" not in full and "|| echo" not in full, f"{workflow}: 全文不得含 || true / || echo 吞错"
        # H-1 防回归：KOL tar 不得用 partial clone（--filter=），不得写 global git config；
        # 三个来源 SHA 都必须显式 fetch 进临时仓库，并用局部 git config 注入鉴权。
        assert "--filter=" not in run, f"{workflow}: KOL tar 不得使用 partial clone（--filter=）"
        assert "config --global" not in run, f"{workflow}: KOL tar 不得写 git config --global"
        for sha in ("232a158055fee6e17f7cb15cb2b62cb310f1090a",
                    "ae05b3e52f3465530f09d0630949493a849586f5",
                    "db4270e9fb1dca13fa87fd24923968a28a6c3e8c"):
            assert sha in run, f"{workflow}: KOL tar 缺显式 fetch SHA {sha}"
        assert "git -C /tmp/kol config url." in run and "git -C /tmp/godot-mcp config url." in run, (
            f"{workflow}: KOL tar 缺局部 git config 鉴权注入"
        )
        assert "fetch --depth=1 origin" in run
    # H-2 防回归：三个含 bazel test 的 job 在 Bazel test 步骤之前必须有一个具名
    # git 鉴权步骤，用 $HOME/.gitconfig（一次性 runner HOME）为 Bazel 内部 git fetch
    # 私有仓 @gut 提供凭据；$HOME/.gitconfig 不得进入任何 actions/cache path。
    auth_cmd = (
        'git config --global url."https://x-access-token:${KOL_TOKEN}@github.com/".insteadOf'
    )
    for wf, job_id in ((BAZEL_WORKFLOW, "affected-fast-pytest"),
                       (BAZEL_WORKFLOW, "affected-real-godot"),
                       (PREWARM_WORKFLOW, "prewarm")):
        doc = _load(wf)
        steps = doc["jobs"][job_id]["steps"]
        bazel_test_idx = min(
            i for i, s in enumerate(steps)
            if isinstance(s, dict) and str(s.get("name") or "").startswith("Bazel test")
        )
        auth_idx = [i for i, s in enumerate(steps)
                    if isinstance(s, dict) and auth_cmd in str(s.get("run") or "")]
        assert auth_idx, f"{wf}:{job_id} 缺 Bazel 仓库 git 鉴权步骤"
        assert auth_idx[0] < bazel_test_idx, f"{wf}:{job_id} 鉴权步骤必须在 Bazel test 之前"
        auth = steps[auth_idx[0]]
        assert auth.get("name") == "Configure git auth for Bazel repository fetch"
        assert (auth.get("env") or {}).get("KOL_TOKEN") == KOL_SECRET_EXPR
        auth_run = str(auth.get("run") or "")
        assert 'if [ -z "${KOL_TOKEN:-}" ]' in auth_run
        assert 'chmod 600 "$HOME/.gitconfig"' in auth_run
        assert "shared/" not in auth_run
        for s in steps:
            if isinstance(s, dict) and s.get("uses") == "actions/cache@v4":
                assert ".gitconfig" not in str(s["with"]["path"]), (
                    f"{wf}:{job_id} 缓存 path 不得包含 .gitconfig"
                )
    prewarm_text = (WORKFLOW_DIR / PREWARM_WORKFLOW).read_text(encoding="utf-8")
    assert "pull_request" not in prewarm_text, "prewarm 全文不得出现 pull_request"


def test_ci_bazel_junit_upload_always() -> None:
    """SEE-1821（E2E-16）：两 job 末尾有 ``if: always()`` 的 JUnit 收集与
    ``upload-artifact@v4``（``bazel-junit-${{ github.job }}``）。"""
    doc = _load(BAZEL_WORKFLOW)
    for job_id in BAZEL_JOBS:
        steps = doc["jobs"][job_id]["steps"]
        uploads = [s for s in steps if isinstance(s, dict)
                   and str(s.get("uses") or "").startswith("actions/upload-artifact@v4")]
        assert len(uploads) == 1, f"{job_id}: 应恰 1 个 upload-artifact 步骤"
        up = uploads[0]
        assert "always()" in str(up.get("if") or ""), f"{job_id}: JUnit 上传须 if: always()"
        assert up["with"]["name"] == "bazel-junit-${{ github.job }}"
        assert up["with"]["path"] == "build/junit/"
        collect = [s for s in steps if isinstance(s, dict)
                   and "bazel info bazel-testlogs" in str(s.get("run") or "")]
        assert collect and "always()" in str(collect[0].get("if") or ""), (
            f"{job_id}: 缺 if: always() 的 JUnit 收集步骤"
        )


def test_ci_bazel_prewarm_triggers_schedule_and_dispatch_only() -> None:
    """SEE-1821 §1.2：预热只留定时（``17 3 * * *``）与手动，删除整个
    ``pull_request`` 触发，job 无 PR 判断；零 ``pip install``；全量预热命令齐。"""
    doc = _load(PREWARM_WORKFLOW)
    assert doc.get("name") == "ci-bazel-prewarm"
    triggers = _triggers(doc)
    assert set(triggers) == {"schedule", "workflow_dispatch"}, (
        f"{PREWARM_WORKFLOW} 触发器应为 schedule + workflow_dispatch，实际 {sorted(triggers)}"
    )
    crons = [entry["cron"] for entry in triggers["schedule"]]
    assert crons == [PREWARM_CRON], f"预热定时表达式变化：{crons}"
    text = (WORKFLOW_DIR / PREWARM_WORKFLOW).read_text(encoding="utf-8")
    assert "pip install" not in text
    job = doc["jobs"]["prewarm"]
    assert not job.get("if"), f"prewarm job 不应再有 PR 判断 if：{job.get('if')!r}"
    runs = "\n".join(str(s.get("run") or "") for s in job["steps"] if isinstance(s, dict))
    assert "bazel test --test_tag_filters=-real_godot //... --test_output=summary" in runs
    assert ("bazel test --test_tag_filters=real_godot //... --local_test_jobs=4 "
            "--test_output=summary") in runs


def test_ci_realmachine_triggers_are_daily_schedule_and_dispatch() -> None:
    """§SPEC-CRON1（Owner 2026-12-29 评论 01a2c05a）：真机面每天一次定时 + 手动触发。"""
    doc = _load(REALMACHINE_WORKFLOW)
    assert doc.get("name") == "ci-realmachine"
    triggers = _triggers(doc)
    assert set(triggers) == {"schedule", "workflow_dispatch"}, (
        f"{REALMACHINE_WORKFLOW} 触发器应为 schedule + workflow_dispatch，"
        f"实际 {sorted(triggers)}"
    )
    crons = [entry["cron"] for entry in triggers["schedule"]]
    assert crons == REALMACHINE_CRONS, f"定时表达式变化：{crons}"
    jobs = doc["jobs"]
    shards = _json(jobs["standalone-shards"])
    assert "python -m tests.ci.isolation_runner standalone" in shards
    assert "tests/ci/standalone-durations.json" in shards
    assert "tests/ci/install_godot.sh" in shards
    probes = _json(jobs["negative-probes"])
    assert "tests/ci/ci_preflight.sh" in probes and "tests/ci/install_godot.sh" in probes


def test_realmachine_aggregate_always_and_native_needs() -> None:
    """SEE-1821 §1.3：``standalone-aggregate`` 的 if 带 ``always()`` 且
    needs 含 ``standalone-shards``；``notify-red.needs`` 含 ``native-fast-pytest``
    与 ``standalone-aggregate``。"""
    jobs = _load(REALMACHINE_WORKFLOW)["jobs"]
    agg = jobs["standalone-aggregate"]
    assert "always()" in str(agg.get("if") or ""), f"aggregate if 缺 always()：{agg.get('if')!r}"
    assert "standalone-shards" in (agg.get("needs") or [])
    needs = jobs["notify-red"]["needs"]
    assert "native-fast-pytest" in needs and "standalone-aggregate" in needs, f"notify-red.needs：{needs}"


def test_native_fast_pytest_job_present_and_no_bazel() -> None:
    """SEE-1821 §1.3：新增原生对照 ``native-fast-pytest``（显示名
    ``Native full pytest (control)``）：脚本无 ``bazel``，含
    ``pip install -e '.[test]'``、两份合并报告文件名、三条原生命令字面、
    ``actions/setup-node``、``if: always()`` 报告上传。"""
    doc = _load(REALMACHINE_WORKFLOW)
    jobs = doc["jobs"]
    assert "native-fast-pytest" in jobs
    job = jobs["native-fast-pytest"]
    assert job.get("name") == "Native full pytest (control)"
    assert "loop" in str(job.get("if") or "") and "probe_webhook" in str(job.get("if") or "")
    assert job.get("timeout-minutes") == 30
    text = _steps_text(job)
    assert "bazel" not in text.lower(), "native-fast-pytest 不得出现 bazel"
    assert "pip install -e '.[test]'" in text
    for fname in NATIVE_REPORT_FILES:
        assert fname in text, f"缺合并报告文件名 {fname}"
    for literal in (F821_CMD, IMPORT_COMPILEALL, COMPLEXITY_CMD):
        assert literal in text, f"缺原生命令字面 {literal!r}"
    node = [s for s in job["steps"] if isinstance(s, dict)
            and str(s.get("uses") or "").startswith("actions/setup-node@")]
    assert node, "native-fast-pytest 缺 actions/setup-node"
    uploads = [s for s in job["steps"] if isinstance(s, dict)
               and str(s.get("uses") or "").startswith("actions/upload-artifact@")]
    assert uploads and "always()" in str(uploads[0].get("if") or "")
    assert uploads[0]["with"]["name"] == "bdd-migration-reports-native"
    assert "build/pytest.rc" in text
    steps = job["steps"]
    upload_idx = steps.index(uploads[0])
    tail = steps[-1]
    assert upload_idx == len(steps) - 2, "上传步骤应在末尾验证步骤之前"
    assert "if" not in tail, (
        f"末尾验证步骤不得带 if: always()（用默认 success() 传播失败）：{tail.get('if')!r}"
    )
    tail_run = str(tail.get("run") or "")
    assert 'cat build/pytest.rc' in tail_run and '"$rc" = "0"' in tail_run, (
        f"末尾验证步骤须断言 pytest.rc 等于 0：{tail_run!r}"
    )
    pytest_step = next(s for s in steps if isinstance(s, dict)
                       and "build/pytest.rc" in str(s.get("run") or "")
                       and "pytest tests/" in str(s.get("run") or ""))
    assert pytest_step.get("if") in (None, ""), "pytest 步骤本身不得用 always() 掩盖退出码"
    assert "exit 0" in str(pytest_step.get("run") or "")
    for gate_name in ("F821 undefined-names gate (native)",
                      "Import gate (compileall + every leaf command --help)",
                      "Complexity gate (self-consumed)"):
        gate = next(s for s in steps if isinstance(s, dict) and s.get("name") == gate_name)
        assert gate.get("if") in (None, ""), f"{gate_name} 不得带 if 掩盖失败"


def test_merged_reports_only_in_native_control_job() -> None:
    """SEE-1821 §1.3：两份合并报告文件名在全部 workflow 中只出现在
    ``ci-realmachine.yml`` 的 ``native-fast-pytest`` job。"""
    hits: list[str] = []
    for name in _workflow_names():
        doc = _load(name)
        for job_id, job in doc["jobs"].items():
            for step in job.get("steps") or []:
                if isinstance(step, dict) and any(f in _json(step) for f in NATIVE_REPORT_FILES):
                    hits.append(f"{name}:{job_id}")
    assert sorted(set(hits)) == [f"{REALMACHINE_WORKFLOW}:native-fast-pytest"], f"报告文件名位置变化：{sorted(set(hits))}"


def test_requires_python_312() -> None:
    """SEE-1821（C-S4）：``requires-python`` 收敛为 ``>=3.12``；包版本 ``0.4.5`` 不改动。"""
    data = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert data["project"]["requires-python"] == ">=3.12"
    assert data["project"]["version"] == "0.4.5"

def test_module_bazel_python_toolchain_is_312_only() -> None:
    """SEE-1821 §1.1（E2E-14）：hermetic Python 工具链与 pip hub 都钉 3.12，不含
    3.10/3.11 —— 改 ``MODULE.bazel`` 的 ``python_version`` 时该断言必须变红。"""
    text = (REPO_ROOT / "MODULE.bazel").read_text(encoding="utf-8")
    assert 'python.toolchain(python_version = "3.12")' in text, (
        "MODULE.bazel 缺 python.toolchain(python_version = \"3.12\")"
    )
    assert re.search(r'pip\.parse\([^)]*python_version\s*=\s*"3\.12"', text, flags=re.S), (
        "pip.parse 的 python_version 应为 3.12"
    )
    versions = re.findall(r'python_version\s*=\s*"([^"]+)"', text)
    assert versions == ["3.12", "3.12"], f"MODULE.bazel python_version 只能有 3.12：{versions}"
    assert 'use_repo(python, "python_3_12")' in text
    for forbidden in ("3.10", "3.11"):
        assert f'python_version = "{forbidden}"' not in text, (
            f"MODULE.bazel 不得出现 Python {forbidden} 工具链"
        )


def test_test_extra_pins_ruff() -> None:
    """SEE-1754 §SPEC-009 + SEE-1821：ruff 经 test extra 钉版进入 CI 安装面
    （Owner 依赖政策，3.12 下用 ``tomllib`` 结构化断言，强度不降）。"""
    data = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    extras = data["project"]["optional-dependencies"]["test"]
    ruff = [dep for dep in extras if dep.startswith("ruff")]
    assert ruff == ["ruff==0.17.7"], f"test extra ruff 钉版被改动：{ruff!r}"
