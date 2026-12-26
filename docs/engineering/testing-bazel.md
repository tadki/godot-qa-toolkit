# Bazel 快车道（SEE-1819）

`bazel test --test_tag_filters=-real_godot //...` 是快车道的 Bazel 形态：账本
（BUILD 文件）由官方 Gazelle 按文件生成，选测靠 Bazel 原生 `rdeps`（改了什么
只重跑受影响的目标），缓存是 Bazel 原生磁盘缓存：`.bazelrc` 写
`build --disk_cache=~/.cache/bazel-disk-cache`（Bazel 8.9.0 的 `--disk_cache`
是路径型参数——裸写会吞下一行选项、`=` 空值等于关闭、`=true` 会建名叫 `true`
的目录；显式路径且 `~` 展开为各机 `$HOME`，本机全 worktree 与 CI runner 各自
指向同一个盘缓存目录）。CI 的 `actions/cache` 只缓存三个明确目录：Bazel 本体
（`~/.cache/bazel-bin/8.9.0`）、依赖下载缓存（`~/.cache/bazel/cache/repos`）、
磁盘缓存（`~/.cache/bazel-disk-cache`）——绝不缓存整个 `~/.cache/bazel`（里面
有 `execroot`、`bazel-out` 和测试 `_tmp`，会把 KOL tar 与解包树带进 GitHub 缓存）。

## 常用命令

| 命令 | 什么时候用 |
|---|---|
| `bazel test --test_tag_filters=-real_godot //...` | 日常/CI：快车道全部目标（有缓存则跳过） |
| `bazel test <目标> --nocache_test_results` | 强制真跑一个目标 |
| `bazel run //:gazelle` | 改了 import/加了文件后更新账本（BUILD） |
| `bazel test //:gazelle_test //:requirements_test //:gazelle_python_manifest_test` | 账本/锁/清单过期即红 |
| `bazel test //:ruff_f821_test //:import_gate_test //:complexity_gate_test` | 三道静态门 |

## 加一个测试

1. 新建 `tests/unit/test_foo.py`（遵守 18 条上限：`tools/lint/see1819_cap.py`）。
2. `bazel run //:gazelle` 生成目标；目标名 = 文件 stem（`//tests/unit:test_foo`）。
3. 第三方依赖加进 `requirements.in` → `bazel run //:gazelle_python_manifest.update`
   或手工同步 `requirements_lock.txt`（带哈希）；`//:requirements_test` 红即过期。

## KOL 输入（私有树，不入缓存）

- 树 1（wp1a 复杂度/风险钉）：`third_party/kol-232a1580.tar.gz`，
  sha256 `3dc46d80…`，来自 KOL `232a158055fee6e17f7cb15cb2b62cb310f1090a`。
- 树 2（fork_cli）：`third_party/kol-fork-cli-tree.tar.gz`，sha256 `19a2ce01…`，
  来自 KOL `ae05b3e5…` + godot-mcp `db4270e9…`（vendor.json 的 commit）物化
  （含预构建 `server/dist/cli.js`）。
- 制取（可复现，同一来源 → 同一个 sha256）：
  `KOL_DIR=<KOL 检出> GODOT_MCP_DIR=<godot-mcp 检出> bash bazel/make_kol_tree2_tar.sh`
  ——KOL `git archive ae05b3e5`、godot-mcp `git archive db4270e9` 到
  `addons/godot_mcp/`，`npm ci && npm run build` 出 `server/dist`（node 可用时），
  去 node_modules，GNU tar `--sort=name --mtime=UTC 2026-01-01 --owner=0 --group=0`
  + `gzip -n`。树 1 同法 `git archive 232a1580`。
- 这些目标带 `local`、`no-cache`、`no-remote-exec` 三标签：官方标签语义
  （Bazel `attributes/common/tags.html` / `ExecutionRequirements.java`）——
  `no-cache` 使 action/test 结果**不进本地磁盘缓存、也不进远端缓存**（原文
  「for the purposes of this tag, the disk cache is considered a local cache」），
  这是「私有内容不落盘」的硬约束；`no-remote-exec` 禁远端执行；`local` 不进
  沙箱/远端。注意：`no-cache` **不**禁用本地 persistent action cache（源码
  注释「the local action cache may still apply」），所以第二次 `bazel test`
  这几个目标会显示 `(cached) PASSED` 被跳过——那是「复用旧结果」而非「写进
  磁盘缓存」；`external` 标签则是「每次无条件重跑、但仍照写缓存」，不用于
  本防泄露约束（且「KOL 消费目标每次真跑」作为防假绿手段已按 v1.1 §6 废止）。

## 依赖与 data 的按需挂法（SEE-1819 返修 1 · H1）

统一入口宏 `bazel/defs.bzl:pytest_test` 是**薄封装**：给所有测试挂 `fast` 标签、
`PYTHONDONTWRITEBYTECODE`/`PYTHONNOUSERSITE`、`//:gqt_pyproject`（pytest 配置
`pyproject.toml` + 18 条基线文件）、`//src/godot_qa_toolkit:__init__` 与
`@pypi//pytest_timeout`。其余按「真实读取」挂：

- `tests/bdd` 子树：`//:gqt_features`（`.feature`）。
- `CLI_SUBPROC_TEST_LABELS`（`bazel/defs.bzl`，逐名）：子进程会跑 `gqt` 的目标
  → 把 `//tools/gates:gqt_cli`（py_binary，runfiles 带完整 CLI 树）放 `data`
  （语义如实：不是测试自身的 Python import deps）。
- `SCAN_TEST_LABELS`（`bazel/defs.bzl`，逐名）：读真实仓树（`src/`、`tests/`、
  `scripts/`、`docs/`、`.github/`、`benchmarks/`）的全仓扫描型目标 → 挂
  `//:gqt_all_py_tree` `//:gqt_repo_data_tree` `//:gqt_features` `//:github_tree`。
  这些重跑面大是真实的。`gqt_all_py_tree` 现含 src 各子包 `py_tree`、benchmarks
  两个目标与 tests 各包 py_tree/data_tree（否则扫描型测试在沙箱里只看到顶层文件）。
- `EXTRA_DATA_BY_LABEL` / `EXTRA_DEPS_BY_LABEL`（`bazel/defs.bzl`，逐目标）：
  读 `tests/fixtures/`（complex.gd、see1550_forms、see1769/gut）、
  `benchmarks/*.py`、`tests/bdd` 自身源码、以及动态 `importlib.import_module`
  引用（`tests.unit.test_btidy_char_run_measurement`、`tests.support.r6_replay_flow`）
  等精确补的输入。

## 并发与沙箱适配（`.bazelrc` / conftest，原生零变化）

- `.bazelrc`：`test --local_test_jobs=8`——16 核机上 16 路 sandbox 满载会互相
  挤占，导致计时敏感用例（BDD 60s 场景超时、stage_timings 对账）抖动。
- `tests/conftest.py`（只在 `TEST_SRCDIR` 在位的 Bazel 车道生效）：
  - `GQT_PERF_BUDGET_DIR` 指向 `TEST_TMPDIR`（沙箱里 `/var/tmp` 只读）；
  - `__main__.__spec__` 补 `ModuleSpec("__main__")`（rules_python 的 pytest_test
    启动模板无 `__main__` 守卫，multiprocessing spawn/forkserver 子进程会二次
    进 pytest）；
  - `collect_ignore_glob = ["*_boot.py"]`（runfiles 里 `<name>_boot.py` 是
    pytest_test 的入口脚本，不是测试）；
  - 每用例后清进程级 `lru_cache`（pytest-bazel 的 `tmp_path_retention_policy=failed`
    使 30 字符同前缀用例复用同一 tmp_path）。
- 满载/逐条环境差异之外，`local` 标签只有 KOL 四个目标（见上）。

## `local` 标签目标清单

| 目标 | 需要的宿主资源 | 原因 |
|---|---|---|
| `//tests/bdd:test_see1288_fork_cli` | 宿主 node/npm 与预构建 `server/dist`（树 2 tar） | fork CLI 真子进程执行；`local`/`no-cache`/`no-remote-exec` 防私有内容落缓存 |
| `//tests/bdd:test_see1546_wp1a_kol` | KOL 快照树（树 1 tar） | 真树大量文件读取 + 子进程；同上三标签（`local`/`no-cache`/`no-remote-exec`） |
| `//tests/unit:test_complexity_wp1a_see1546` | KOL 快照树（树 1 tar） | 同上 |
| `//tests/unit:test_risk_see1546` | KOL 快照树（树 1 tar） | 同上 |

## conftest 强制闭包（选测粒度的诚实说明）

每个测试的收集阶段都会执行 `tests/conftest.py`，而它静态依赖 26 个核心 src
目标（attrmap/gutexec/gherkin/6 个 measurement 文件等）。这 26 个目标里任何一个
改了，所有测试目标都会重跑——这是真实依赖，Bazel 的保守判定是对的，不要靠
削弱账本掩盖。其余模块（如 `complexity:collector`）影响面 ~140 目标，选测生效。
26 目标闭包明细可用 `bazel query 'deps(//tests:conftest) intersect //src/...'`
实查；继续收敛这些急切边是后续优化候选（不是本阶段必做）。

## 首次预热（本机 dl.google.com 不可达时）

`MODULE.bazel` 的 Go SDK 用官方默认地址。本机访问不到时：先在任何可达环境
跑一次 `bazel run //:gazelle`（或 `bazel fetch //...`）填充仓库缓存；仓库缓存
按内容 sha256 寻址，官方 URL 下载会直接命中缓存，无需镜像或改地址。
