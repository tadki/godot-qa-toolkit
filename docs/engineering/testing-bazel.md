# 测试侧约定：Bazel 快车道与账本

本册讲本库自测的 Bazel 快车道：账本生成与新鲜度、依赖锁、KOL 输入与双车道语义、选测粒度与闭包边界、CI 阶段边界与常用命令。两条车道定义与原生 CI 见 [README.md](README.md)，静态 lint、18 条上限与门判据细则见 [testing-lint.md](testing-lint.md)，真机运行器与真机 CI 见 [testing-gate.md](testing-gate.md) 与 [testing-ci-gate.md](testing-ci-gate.md)，回放契约见 [testing-replay.md](testing-replay.md)。

本文依据 `.bazelrc`、`MODULE.bazel`、根 `BUILD.bazel`、`bazel/defs.bzl`、`bazel/test_tables.bzl` 与 `tests/conftest.py` 写成；与代码不一致时以代码为准。

## 基础版本与全局配置

- **Bazel 版本**：`.bazelversion` 钉 `8.9.0`（2026-12-27 实测 `bazel --version` 输出 `bazel 8.9.0`）。两个试跑 workflow 下载官方 `bazel-8.9.0-linux-x86_64` 并以 `sha256sum -c` 校验固定摘要 `bc4b5efbaf8b1d85913fb0e6873e40e4d9b33244d30cbbbbcd1b7835d940f8fa`。
- **`MODULE.bazel`**：Bzlmod 依赖 `rules_python` 2.5.2、`rules_python_gazelle_plugin` 2.5.2、`gazelle` 0.55.0（`repo_name = "bazel_gazelle"`）、`rules_go` 0.59.0；hermetic Python `3.12` 工具链（`python.toolchain(python_version = "3.12")`）；`pip.parse` 以 `requirements_lock.txt` 建 hub `pypi`。`rules_python_config.explicit_init_py(default = True)` 关闭 legacy 幻影 `__init__.py` 生成，runfiles 里不再虚构 `src/__init__.py`。
- **`.bazelrc` 四项**（实测生效）：

| 配置项 | 当前值 | 语义与边界 |
|---|---|---|
| 磁盘缓存 | `build --disk_cache=~/.cache/bazel-disk-cache` | 路径型参数须带 `=` 和路径（裸写吞下一行选项，空值关闭，`=true` 建 `true` 目录）；`~` 展开为 `$HOME`，同机各 worktree 共享 |
| 便捷链接 | `build --symlink_prefix=/` | 仓根不留 `bazel-*` 软链（`.gitignore`、`tests/ci/isolation_runner.py` 的 `IGNORE_COPY`、`.grepai/config.yaml` 均忽略兜底）；JUnit 用 `"$(bazel info bazel-testlogs)"`，不拼 `bazel-testlogs` |
| 抖动即红 | `common --flaky_test_attempts=1` | 禁重试掩盖抖动，偶发失败直接红 |
| 本地并发 | `test --local_test_jobs=8` | 16 核满载易挤占计时用例子进程，限 8 路，可命令行覆盖 |

仓内不配远端缓存/执行，不设默认 `test_tag_filters`；日常命令显式传 `--test_tag_filters=-real_godot`（`bazel test //...` 默认不含 `manual`）。

## 常用命令

都在仓库根执行。日常增量不用自写选测脚本：Bazel 按原生依赖图与缓存自动跳过未受影响目标。

```bash
# 日常快车道全量：排除 real_godot 标签，未变目标命中缓存跳过（通过判据：rc=0）
bazel test --test_tag_filters=-real_godot //...

# 真机车道全量（Bazel 原生选测与缓存；默认沙箱，--local_test_jobs=4）
bazel test --test_tag_filters=real_godot //... --local_test_jobs=4

# 真机验收强制真跑一次（绕过测试结果缓存）
bazel test --test_tag_filters=real_godot //... --nocache_test_results --test_output=summary --local_test_jobs=4

# 强制真跑指定目标，绕过测试结果缓存（通过判据：rc=0）
bazel test //:ruff_f821_test --nocache_test_results

# 增删测试或改 import 后更新 Gazelle 账本（通过判据：rc=0，无 failed to parse 告警）
bazel run //:gazelle

# 列出本阶段 27 个真机目标
bazel query 'attr(tags, "real_godot", kind("py_test rule", //tests/...))' --output=label

# 定位本次运行的 JUnit test.xml 根目录
bazel info bazel-testlogs
```

| 检查 | 命令 | 通过条件与细则 |
|---|---|---|
| 新鲜度三目标 | `bazel test //:gazelle_test //:requirements_test //:gazelle_python_manifest_test` | rc=0；强制真跑加 `--nocache_test_results` 时 `Executed 3 out of 3 tests` 全过。各目标判据见 [testing-lint.md](testing-lint.md)「Bazel 适配 lint 与门目标」 |
| 三道静态门 | `bazel test //:ruff_f821_test //:import_gate_test //:complexity_gate_test` | rc=0（输出分别为 `ruff F821 clean`、`import gate: compileall + 19 leaves PASS`、`complexity gate PASS`）；负控分别含 `F821`、叶子 import 失败、复杂度超限，均非零退出 |
| KOL 名单一致性 | `bazel test //:kol_targets_manifest_test` | rc=0，`kol_targets: 4 entries PASS` |
| 18 条上限与基线 | `PYTHONPATH="$PWD/src" python3 tools/lint/see1819_cap.py` | 两棵 KOL tar 在位时末行 `manifest_entries=102 checked_files=518 PASS`、rc=0（详见 [testing-lint.md](testing-lint.md)） |

缓存差异：`//:gazelle_test` 是官方 `sh_test`，自带 `external`、`no-cache`、`no-sandbox`，每次真跑；`//:gazelle_python_manifest.test`（`go_test`，由 `test_suite` 展开）与 `//:requirements_test` 输入未变时可命中缓存跳过。

真机目标由 `bazel/real_inputs.bzl` 提供引擎/GUT 输入（盘点见 [testing-gate.md](testing-gate.md)「真机影响因素盘点表」）：标签去 `fast`/`manual` 加 `real_godot`、`args` 显式 `-m real_godot`（conftest 未传 `-m` 默认反选 `not real_godot`，漏传 0 条假绿；`-q` 两次只给「文件: 条数」汇总，逐 nodeid 加 `-v`）、默认沙箱、`timeout="long"`、`--local_test_jobs=4`。

## 账本（BUILD）与 Gazelle 规则

- **粒度与命名**：根 `BUILD.bazel` 写 `# gazelle:python_generation_mode file` 按文件生成，目标名 = 文件 stem（如 `tests/unit/test_foo.py` → `//tests/unit:test_foo`）；`python_generation_mode_per_file_include_init false` 使 `__init__.py` 不单独生成 per-file 目标（`//src/godot_qa_toolkit:__init__` 在 `src/godot_qa_toolkit/BUILD.bazel` 手写为 `py_library`）；`python_resolve_sibling_imports true` 解析同包兄弟导入。
- **宏映射与规则类型**：`tests/BUILD.bazel` 顶部指令 `# gazelle:map_kind py_test pytest_test //bazel:defs.bzl` 把 `tests/` 子树 `py_test` 映射到 `bazel/defs.bzl` 的 `pytest_test` 宏。宏包装官方 `pytest_test`（`@rules_python//python:pytest_test.bzl`），落地 kind 仍是 `py_test`：查询写 `kind("py_test rule", …)`，写 `kind("pytest_test rule", …)` 查不到。BUILD 生成 `pytest_test(...)` 调用，宏默认 `imports = ["../.."]`（可覆盖）；`srcs` 只放测试文件，helper 进 `deps`、运行期数据进 `data`。
- **按包生成例外**：`src/godot_qa_toolkit/` 下 `attrmap`、`gherkin`、`gutexec`、`mutation` 四个 `BUILD.bazel` 写 `# gazelle:python_generation_mode package`，把含包内循环依赖的四个包按包收敛。
- **排除面**：根 `BUILD.bazel` 用 `# gazelle:exclude` 排除 `third_party`、`bazel`、`tools`、`desc` 四目录及 5 个 `see1819_gate_*.py` wrapper 文件（它们由根 `BUILD.bazel` 手写 `py_test`）。`/desc/` 在 `.gitignore` 中，临时脚本放 `desc/tools/` 不被 Gazelle 扫成目标，也不令 `//:gazelle_test` 变红。
- **wrapper 与 `tools/` 布局**：根保留 5 个 `see1819_gate_*.py` 薄 wrapper（固定入口，`runpy.run_path` 调真实现；根 `py_test` 的 `srcs` 不跨包直引 `tools/`）。实现路径：`tools/lint/{ruff_f821_gate,requirements_lock_check,kol_targets_manifest_check}.py` 与 `tools/gates/{import_gate,complexity_gate}.py`。`tools/` 下无重复 `py_test`；脚本经各自 `BUILD.bazel` 的 `exports_files(..., visibility = ["//:__pkg__"])` 供根 `data` 引用（`see1819_cap_rule.py` 以 `//:__subpackages__` 可见给 `//tests:conftest`）。`tools/gates:gqt_cli` 是 `py_binary`（`tools/gates/gqt_cli_main.py` 调 `godot_qa_toolkit.cli:main`）。
- **`resolve` 与动态依赖**：根 `BUILD.bazel` 3 条 `# gazelle:resolve`：`py grammar_override` → `//src/godot_qa_toolkit:grammar_override`，`_pytest` 与 `_pytest.fixtures` → `@pypi//pytest`。`importlib.import_module` 对静态解析不透明，用源文件内注释指令 `# gazelle:include_dep`（如 `src/godot_qa_toolkit/attrmap/verdict_source.py`）或 `bazel/test_tables.bzl` 的 `EXTRA_DEPS_BY_LABEL` 声明。`from . import X` 会被官方解析器跳过，仓内相对导入已改为绝对 import（含 `__init__.py`）。

## 加测试、加依赖与升级 Bazel

### 加一个测试

1. 新建 `tests/unit/test_foo.py`：遵守 `not real_godot` 口径 ≤18 条与 `sys.path` / `__file__` 写法（见 [testing-lint.md](testing-lint.md)）。真机用例放 `tests/real/`（`real_godot` 目标全部登记在 `bazel/test_tables.bzl` 的 `REAL_GODOT_LABELS`，纯真机与跨车道真机同一名单，不再带 `manual`）。
2. 跑 `bazel run //:gazelle` 生成账本，再跑 `bazel test //tests/unit:test_foo`（标签 = 文件 stem）与 `bazel test //:gazelle_test` 确认测试与账本新鲜度全绿。

```bash
# 更新 Gazelle 账本（通过判据：rc=0）
bazel run //:gazelle

# 检查账本新鲜度（通过判据：rc=0）
bazel test //:gazelle_test
```

3. 子进程调 `gqt` 或扫描仓树的目标核对 `CLI_SUBPROC_TEST_LABELS` / `SCAN_TEST_LABELS` 是否覆盖；个别特殊输入用 `EXTRA_DATA_BY_LABEL` / `EXTRA_DEPS_BY_LABEL` 补挂，不给宏加全树默认输入。

### 加依赖与更新锁

- **锁组成**（实测 `requirements.in` 非注释 27 行）：CI run `51794034715` Python 3.12 作业 `pip install -e '.[test]'` 实装的 **25** 个第三方包（含 `lark[regex]==1.2.2`）+ 官方 `pytest_test` 在 `rules_python` 2.5.2 下必需的 **2** 个插件例外 `pytest-bazel==1.0.0`、`pytest-randomly==3.16.0`。其余包与 CI 清单逐包等版本，不升级第三方包。
- **哈希与产物来源**：`requirements_lock.txt` 27 个包全带 `--hash=sha256:`（实测 27 项哈希标记），头注释 `# GENERATED by SEE-1819 lock tooling`——由自写制锁流程产出，不是 `bazel run @pypi//:requirements.update` 的直接产物。重新生成哈希需可访问 PyPI index 的网络环境；日常离线只读校验不需要网络。
- **更新步骤**：在能访问 PyPI 的环境改 `requirements.in`（`name==ver` 或 `name[extra]==ver`）→ 同步更新 `requirements_lock.txt` 的版本与 `--hash=sha256:` 并保持包集合一致 → `bazel run //:gazelle_python_manifest.update`（写回仓根 `gazelle_python.yaml`）→ `bazel test //:requirements_test //:gazelle_python_manifest_test` 确认绿。
- **模块映射清单**：`modules_mapping`（`@pypi` 的 `all_whl_requirements`）与 `gazelle_python_manifest` 宏生成 `gazelle_python.yaml`（包名 → import 模块映射）。`//:gazelle_python_manifest_test` 是 `test_suite`（`tests = [":gazelle_python_manifest.test"]`），包住官方 `go_test` 校验清单新鲜度；必须用 `test_suite` 而非 `alias`（派生目标不能直接用 `alias` 交给 `bazel test` 跑）。
- **离线锁检查取舍（D-008，2026-12-27 Atlas 裁决保留，披露给 Owner 终批）**：官方 `compile_pip_requirements` 的 `.test` 带 `requires-network` 和 `no-sandbox`，重跑 `pip-compile` 需访问 PyPI index，与离线 `--nofetch` 冲突；官方 `requirements_test` alias 带 `manual` 不进全量。故 `//:requirements_test` 调 `tools/lint/requirements_lock_check.py` 离线核对 `.in` 与锁版本一致（`MISSING_IN_LOCK` / `VERSION_DRIFT`）、有 sha256 哈希（`UNHASHED`）、无锁内多出包（`LOCK_ONLY_PACKAGES`）。末行 `requirements: .in=27 lock=27 PASS|FAIL`，rc 0 / 1。

### 升级 Bazel

1. 改 `.bazelversion` 版本号；同步改 `.github/workflows/ci-bazel.yml` 与 `ci-bazel-prewarm.yml` 里 `Install Bazel …` 步骤的版本目录、下载 URL 与 sha256 期望值（两处当前都硬编码 `8.9.0` 与上方 sha256），以及缓存 key 里的版本段。
2. 在隔离副本用新版本跑 `bazel --version`、`bazel run //:gazelle` 确认账本零 diff，再跑新鲜度三目标、三道静态门与受影响测试子集全绿后再提交。

## 生产面适配边界

阶段 1 生产面适配清单 `bazel/src_adaptations_see1819.txt`（2026-12-27 在 `203a416f` 实测与 `git diff --name-only origin/master...HEAD -- src scripts ':(exclude)**/BUILD.bazel'` 双向差 0）：**128** 个非 `BUILD.bazel` Python 文件 = `relative-import-to-absolute` **122**（含 `mutation/channel_router.py` 的 `_file_res_path` 与 `mutation/resume2.py` 的 `entry_path` 两处等价小适配）+ `lazy-import-to-importlib` **6**。本阶段（SEE-1820）不新增 `src/` 适配；新增适配文件须登记清单与理由。

合计 122 + 6 = **128**（上述两文件已含在 122 内，不另加）。行为不变由全量测试、原生 CI、打包与合并后 `gqt doctor` 兜底；新增适配文件须登记清单与理由。

## 依赖与 data 的按需挂法

宏 `bazel/defs.bzl` 的 `pytest_test` 是薄封装，不挂全树默认 `deps` / `data`：

- **标签 / env / args / imports**：普通目标加 `fast`（KOL 加三标签、纯真机目标去 `fast` 换 `real_godot`+`manual`，见下两节）；固定 `PYTHONDONTWRITEBYTECODE=1`、`PYTHONNOUSERSITE=1`（根 5 个手写门 `py_test` 同样设这两个 `env`）；`args` 前加 `["-p", "no:randomly"]` 关掉 `pytest-randomly` 使 Bazel 重跑用例顺序稳定（`pyproject.toml` 未改，`addopts` 仍是 `-q --import-mode=importlib --strict-markers`，原生 `pytest` 行为不变）；默认 `imports = ["../.."]`。
- **`deps`**：只加 `//src/godot_qa_toolkit:__init__`（包初始化入口，import 任意子包必先执行）与 `@pypi//pytest_timeout`（`pytest.mark.timeout` 在 `--strict-markers` 下须注册），外加 `EXTRA_DEPS_BY_LABEL`。
- **基础 `data`**：`//:gqt_pyproject`（`pyproject.toml` + `tests/test_count_baseline_see1819.txt`）；`tests/bdd` 包内目标另加 `//:gqt_features`；KOL 目标另加两棵 tar。

名单表位置（五张按目标表在 `bazel/test_tables.bzl`，只有 `KOL_TARGET_LABELS` 在 `bazel/defs.bzl`）：

| 常量表 | 所在文件 | 挂法与理由 |
|---|---|---|
| `KOL_TARGET_LABELS` | `bazel/defs.bzl` | 4 个 KOL 目标加三标签与两棵 tar；留在 `defs.bzl` 因 `kol_targets_manifest_check.py` 正则直读该文件 |
| `REAL_GODOT_LABELS` | `bazel/test_tables.bzl` | 27 个真机目标（10 纯真机 + 17 `tests/real`）：去 `fast`/`manual`、打 `real_godot`，加 `-m real_godot`、`timeout="long"`、引擎/GUT `data` 与 `env` |
| `CLI_SUBPROC_TEST_LABELS` | `bazel/test_tables.bzl` | 子进程调 `gqt` 的目标 `data` 加 `//tools/gates:gqt_cli`（runfiles 带完整 CLI 树；是子进程输入而非 import `deps`） |
| `SCAN_TEST_LABELS` | `bazel/test_tables.bzl`（实测 39 标签） | 扫描目标 `data` 加 `//:gqt_all_py_tree`、`//:gqt_repo_data_tree`、`//:gqt_features`、`//:github_tree` |
| `EXTRA_DATA_BY_LABEL` / `EXTRA_DEPS_BY_LABEL` | `bazel/test_tables.bzl` | 按单个目标精确补 `tests/fixtures/`、`benchmarks` 目标、`tests/bdd` 源码树与动态 `importlib` 模块（如 `tests.unit.test_btidy_char_run_measurement`、`tests.support.r6_replay_flow`） |

`gqt_all_py_tree` 含 src 各包 `py_tree`、benchmarks 两个 `py_binary` 与 tests 各包 `py_tree` / `data_tree`；`gqt_repo_data_tree` 含 `scripts/**`、`docs/**`、`benchmarks/**`、根目录 `*.md`/`*.toml` 等配置和 `evidence/**`（排除 `BUILD.bazel`、`third_party/**` 等）。扫描目标挂了这些共享输入树，改 `docs/` 会触发它们重跑，属真实输入面。改文档后至少跑 `bazel test //:gazelle_test` 和真树治理扫描正门 `bazel test //tests/unit:test_see1594_governance_semantics_gate`（`//tests/unit:test_see1594_governance_scan` 是合成目录反例单测，不是真树扫描门）。

## KOL 输入与双车道语义

### 两棵 tar 与制取

KOL 私有树在沙箱外物化成 tar，作为工作区文件登记：tar 在 `third_party/`（被 `.gitignore` 忽略、不入 git），根 `BUILD.bazel` 用 `exports_files` 暴露；不走 `http_archive` 下载，避免私有内容进依赖下载缓存被上传。

| 项 | 树 1（wp1a 复杂度/风险钉） | 树 2（fork_cli） |
|---|---|---|
| 路径 | `third_party/kol-232a1580.tar.gz` | `third_party/kol-fork-cli-tree.tar.gz` |
| 来源 | KOL `232a158055fee6e17f7cb15cb2b62cb310f1090a` | KOL `ae05b3e52f3465530f09d0630949493a849586f5` 为底，`addons/godot_mcp` 换成 godot-mcp `db4270e9fb1dca13fa87fd24923968a28a6c3e8c`（KOL `vendor.json` 的 commit，含 `launch/`） |
| 钉死 sha256（代码常量） | `3dc46d80e9da06ca1958d0916812f24c3d6b24ffa9f8f2c8fa89755b82c5eff8`（`kol_snapshot.py` 的 `SNAPSHOT_TAR_SHA256`） | `19a2ce01b336902e627d7ec0d34d2e3ab556c6844fcf3acf8d38f5de4410a531`（`test_see1288_fork_cli.py` 的 `TREE2_TAR_SHA256`） |
| 结构与校验 | 单一顶层目录 `KingOfLikes-Godot-232a158055fee6e17f7cb15cb2b62cb310f1090a/`；`materialize_kol_tar` 取唯一顶层目录并查 `systems`、`scenes`、`autoload` 子目录 | 根为 `./`；预构建出 `server/dist`（含 `cli.js`）后删 `node_modules` |

- **树 1 制取**：`git archive --format=tar.gz` 带固定 `--prefix`（2026-12-27 在本机 KOL 检出实跑下方命令，sha256 实测精确等于 `3dc46d80…`）：

```bash
# 指定本机 KOL 检出路径并准备输出目录
KOL_DIR=/path/to/KingOfLikes-Godot
mkdir -p third_party

# 生成树 1 tar（固定前缀与绝对输出路径，字节可复现；相对 -o 会随 git -C 改变基准目录）
git -C "$KOL_DIR" archive --format=tar.gz --prefix=KingOfLikes-Godot-232a158055fee6e17f7cb15cb2b62cb310f1090a/ \
  232a158055fee6e17f7cb15cb2b62cb310f1090a -o "$PWD/third_party/kol-232a1580.tar.gz"

# 核对 sha256 等于上表树 1 全值
sha256sum third_party/kol-232a1580.tar.gz
```

- **树 2 制取**：`bazel/make_kol_tree2_tar.sh` 对两 commit 做 `git archive` 拼装 `addons/godot_mcp`，在 `addons/godot_mcp/server` 跑 `npm ci --prefer-offline` 与 `npm run build` 后删 `node_modules`，用 GNU tar `--sort=name --mtime='UTC 2026-01-01' --owner=0 --group=0 --numeric-owner` 加 `gzip -n` 打包。它硬性要求 `node`、`npm` 都在 `PATH` 且两步 npm 成功，否则 stderr 报错并 `exit 1`（不产出缺 `server/dist` 的 tar）；末尾打印产物 `sha256sum`（跨机复现须保持 node/npm 构建一致以匹配钉死值）。

```bash
# 制取树 2 tar：KOL_DIR、GODOT_MCP_DIR 指向本机检出（期望 rc=0，打印 sha256 为上表树 2 全值）
KOL_DIR=/path/to/KingOfLikes-Godot GODOT_MCP_DIR=/path/to/godot-mcp \
  bash bazel/make_kol_tree2_tar.sh
```

### 目标、三标签与缓存边界

4 个 KOL 目标在 `KOL_TARGET_LABELS`，与 `bazel/kol_targets_see1819.txt` 由 `//:kol_targets_manifest_test` 核对一致。实测它们的标签恰为 `["fast", "local", "no-cache", "no-remote-exec"]`（不带 `external`），且宏给这 4 个目标的 `data` 同时挂两棵 tar：

| 目标 | 输入与用途 |
|---|---|
| `//tests/bdd:test_see1288_fork_cli` | 树 2 tar；fork CLI 真子进程执行，需宿主 `node` 与预构建 `server/dist` |
| `//tests/bdd:test_see1546_wp1a_kol` | 树 1 tar；wp1a BDD 真实 KOL 树钉 |
| `//tests/unit:test_complexity_wp1a_see1546` | 树 1 tar；复杂度真树钉 |
| `//tests/unit:test_risk_see1546` | 树 1 tar；风险真树钉 |

- **标签语义与缓存边界**：`no-cache` 使 disk cache（官方算本地缓存）与远端缓存都不读写结果，但不关本地 persistent action cache，第二次跑可能 `(cached) PASSED` 跳过执行（本地 action cache 复用，非写盘缓存）。`local` 强制本地执行，`no-remote-exec` 禁远端执行。不用 `external`：它每次重跑却仍写缓存（`gazelle_test` 的 `external` 属官方新鲜度宏，与防泄露无关）。
- **CI 缓存三条窄路径**（两个试跑 workflow 的 `actions/cache@v4` 各仅这三条）：① Bazel 本体 `~/.cache/bazel-bin/8.9.0`；② 仓库下载缓存 `~/.cache/bazel/*/cache/repos`（含 `*` 通配符，对应 `<output_user_root>/cache/repos`）；③ 磁盘缓存 `~/.cache/bazel-disk-cache`。绝不缓存整个 `~/.cache/bazel`（含 `execroot`、`bazel-out`、测试 `_tmp`，会把 KOL tar 与解包树带进 GitHub 缓存）。缺 tar 时 Bazel 输入解析即红。

### 双车道 fail-loud 与原生 skip

| 情形 | Bazel 车道（`TEST_SRCDIR` 或 `RUNFILES_DIR` 在位） | 原生 `pytest` 车道（非 Bazel） |
|---|---|---|
| 树 1 不可得 | 缺 tar 先在 Bazel 输入解析红；`kol_snapshot` 夹具仍取不到（`SEE1819_KOL_TAR` 指向缺失文件、无 tar 且无 `KOL_ROOT`/`SEE1288_REPO`/并排 `KingOfLikes-Godot` 检出、`git archive`+`git fetch` 均取不到 SHA）一律 `pytest.fail`，`skipped=0` | `should_skip_without_kol()` 为真（tar 与检出都无）时 `test_see1546_wp1a_kol.py`、`test_complexity_wp1a_see1546.py`、`test_risk_see1546.py` 模块级 skip；tar 或检出任一在位则实跑（失败仍 `pytest.fail`） |
| 树 2 不可得（tar sha 不符或无 `launch/`，`SEE1819_KOL_TREE2` / `SEE1288_REPO` / 并排检出也不合格） | 缺 tar 先在输入解析红；收集期 `_tree2_path()` 仍无合格树 2 则抛 `pytest.UsageError`，收集非零退出，`skipped=0` | `pytest.skip(..., allow_module_level=True)` 模块级跳过，收集不抛异常、不中断测试树（D-006，2026-12-27 Atlas 裁决） |

- **原生 CI `fork_cli` 仍跳过（如实披露）**：`ci-pytest.yml` 在 `KOL_TOKEN`（`secrets.KOL_CHECKOUT_TOKEN`）非空时把 KOL 按 `ref: ae05b3e5…`、`submodules: recursive` 检出到 `KingOfLikes-Godot` 并设 `SEE1288_REPO`（token 空则该步骤跳过）。已核查记录表明该锚点 `addons/godot_mcp` 未含 `launch/`（与注释「submodules 拉 godot_mcp 含 launch/」预期不符；本 PR 未改 `ci-pytest.yml`），故原生 CI 上 `fork_cli` 仍按上表模块级 skip、未实跑；Bazel 车道用 `third_party` 树 2 tar（含 `launch/` 的 `db4270e9`）实跑不跳过。

## conftest 适配：两侧共用与 Bazel 专有

`tests/conftest.py` 各项行为按生效车道区分（18 条上限钩子的完整规则见 [testing-lint.md](testing-lint.md)）：

| 行为 | 生效车道 | 说明 |
|---|---|---|
| `collect_ignore_glob = ["*_boot.py"]` | 两侧全局 | 排除 `pytest_test` 生成的 `<name>_boot.py` 入口脚本；原生无此跟踪文件，零影响 |
| `pytest_collection_modifyitems` 查 cap | 两侧执行 | 先调 `tests.bdd.plugin.pytest_collection_modifyitems` 再查 cap（`check_stale=False`），违规抛 `pytest.UsageError`；`SEE1819_CAP_REPORT_ONLY=1` 跳过 cap 段供全树脚本评估 |
| 子进程 `PYTHONPATH` | Bazel 专有 | 导入时把 runfiles 的 `_main/src` 与各 hub `*/site-packages` 追加进 `PYTHONPATH` 供 `sys.executable` 子进程用 |
| `GQT_PERF_BUDGET_DIR` / `__main__.__spec__` | Bazel 专有 | 预算目录缺省指到 `TEST_TMPDIR` 下（沙箱 `/var/tmp` 只读）；`__main__.__spec__` 为 `None` 时补 `ModuleSpec("__main__", None)`，防 spawn/forkserver 子进程二次进 pytest |
| 每用例后清 `lru_cache` | Bazel 专有 | `_see1819_bazel_tmp_path_cache_reset` 清 `attrmap.map_source`、`mutation.sitefold`、`mutation.channel_router`、`mutation.truth_select` 缓存（`pytest-bazel` `tmp_path_retention_policy=failed` 截断 30 字符前缀复用 `tmp_path`） |
| `HOME` 隔离 | Bazel 专有 | `_see1819_home_isolated` 在 `TEST_SRCDIR` 在位时把 `HOME` 指到每用例独立 tmp 目录 |
| `_guard_repo_root_qa_cache` | 两侧 autouse | 清 cwd 下 `.qa-cache` 临时文件时 `getcwd()` 遇 `OSError`（cwd 被删）容错返回 |

## 选测粒度、conftest 闭包与目标计数

选测完全靠 Bazel 原生依赖图（`rdeps`）与缓存，没有自写选测脚本或 `pytest.main` runner。`//tests/...` 全部 **545** 个 `py_test` 目标在 BUILD 的 `deps` 都直接含 `//tests:conftest`（实测 545/545），所以每个测试依赖图都含 conftest 的传递闭包。

- **闭包实测**（2026-12-27 在 `203a416f` 查询）：`deps(//tests:conftest)` 与 `//src/...` 相交为 **59** 个 `py_library` 目标（直接 src 依赖是 `attrmap`、`gutexec` 两个包目标，加上 `tests/bdd:plugin` 等传递依赖）。查法：`bazel query 'deps(//tests:conftest) intersect kind("py_library rule", //src/...)' --output=label`。
- **影响面双探针口径**：改闭包外 `//src/godot_qa_toolkit:cli_envelope`，`rdeps` 命中 27 个真机目标中的 **11** 个（§SPEC-B4 实测真子集，选测生效）；改闭包内 `//src/godot_qa_toolkit:map_errors`，`rdeps` 命中全部真机目标（全量重跑是真实依赖，不靠削弱账本掩盖）。日常 `bazel test` 还叠加缓存：第二次非 KOL 目标全跳过，KOL 目标因本地 action cache 差异可落 `(cached)` 集合。
- **后续候选边界**：继续收敛 conftest 急切依赖边属后续优化候选（D-001，2026-12-26 Atlas 裁决登记，本 PR 未做、闭包未收窄）。

目标计数口径（2026-12-27 在 `203a416f` 实测 `bazel query` / `git ls-files`，随增删测试变化）：

| 口径 | 实测值 | 查法与构成 |
|---|---|---|
| `tests/**/test_*.py` 跟踪数 = `py_test` 目标数 | **545 = 545** | `git ls-files 'tests/**/test_*.py'` 对比 `bazel query 'kind("py_test rule", //tests/...)' --output=label` |
| `real_godot` 真机目标 | **27** | `attr(tags, "real_godot", kind("py_test rule", //tests/...))`，原 10 纯真机 + 17 `tests/real` 目标，均不再带 `manual` |
| `tests/` 下日常快车道目标 | **518** | `attr(tags, "fast", kind("py_test rule", //tests/...))`（545 - 27） |
| 日常 `bazel test --test_tag_filters=-real_godot //...` 目标总数 | **525** | **518** 个 `tests/` 目标 + **7** 个根目标（5 个手写 `py_test` 门、`//:gazelle_test`、套件展开的 `//:gazelle_python_manifest.test`） |

- `*_bootstrap` 是 `manual` 的 `py_binary` 而非测试目标，不计入上面测试目标数。真机目标 `args` 显式 `-m real_godot`；`pytest_configure` 在未传 `-m` 时设默认 `markexpr = "not real_godot"` 反选，漏传会 0 条假绿。
- **与原生逐条对账方法**：同机、同样放好两棵 KOL tar 时，原生收集 `-m "not real_godot"` 的 nodeid，Bazel 汇总本次 `"$(bazel info bazel-testlogs)"` 下 `test.xml` 的 `<testcase>`：`classname`（模块点路径，可带点号类名）拆成 `路径.py` 与 `::` 连接的类名后拼 `name`（保留参数化后缀），统一成「路径::类…::名称」键做 `comm -3`。通过条件：双向差为 0，`failures=0`、`errors=0`，KOL 用例无 `<skipped/>`。总条数不写死。

## CI 阶段边界与试跑 workflow

- **必需检查未切 Bazel**：`ci-pytest.yml` 与 `ci-realmachine.yml` 相对 `origin/master` 本 PR 净 diff 为 **0**（`git diff --exit-code origin/master HEAD -- .github/workflows/ci-pytest.yml .github/workflows/ci-realmachine.yml` 返回 rc=0）；`pyproject.toml` 的 `requires-python` 仍为 `>=3.10`（未改）。
- **ruleset 现状**：ruleset `25349180` 现有 **1** 条必需检查 `Fast pytest (unit + BDD, Python 3.12)`（`strict=true`），`ci-pytest.yml` 仅跑 Python `3.12`、`timeout-minutes: 15`。这是 Owner 2026-12-27 在 SEE-1818 的全局裁决、已生效于 `origin/master`（`fe6a38fb`），不是本 PR 改的，也不是本 PR 回退 3.10 / 3.11（详见 [README.md](README.md)「CI 触发与必需检查」）。
- **阶段 2 真机车道现状**：27 个真机目标（原 10 纯真机 + 17 `tests/real`）由宏统一挂 `real_godot`、去 `fast`/`manual`；原 17 个混合文件的真机用例已纯代码迁入 `tests/real/`，一条文件只属一条车道。必需门切到 Bazel 属阶段 3（本 PR 未做），`ci-pytest.yml` / `ci-realmachine.yml` 本 PR 零 diff。
- **两个非必需试跑 workflow**（均不在 ruleset 内）：

| 项 | `ci-bazel.yml` | `ci-bazel-prewarm.yml` |
|---|---|---|
| 名与 job | 名 `ci-bazel`；job `Fast pytest (affected)`（ID `affected-fast-pytest`，超时 30 分钟）与 `Real-Godot tests (affected)`（ID `affected-real-godot`，超时 60 分钟） | 名 `ci-bazel-prewarm`；job ID `prewarm`，超时 40 分钟 |
| `on` 触发 | `pull_request`（`branches: [master]`，未配 `types`，默认 `opened`/`synchronize`/`reopened`）、`workflow_dispatch` | `schedule`（`17 3 * * *` UTC）、`workflow_dispatch`、`pull_request`（`types` 显式含 `ready_for_review` 共四值） |
| job `if` 与 Draft | `workflow_dispatch` 或非 Draft 且 `head_ref == 'shared/SEE-1820'`。Draft PR 跳过 job（skipping，0 分钟）；未配 `ready_for_review`，转 ready 本身不触发它（待下次 `synchronize` 或手动） | 非 PR 事件或非 Draft 且 `head_ref == 'shared/SEE-1820'`。Draft PR 跳过 job，转 ready 触发一次；定时与手动不受 Draft 限制 |
| 末尾命令 | 快车道 `bazel test --test_tag_filters=-real_godot //... --test_output=summary`；真机 job `bazel test --test_tag_filters=real_godot //... --local_test_jobs=4 --test_output=summary`（零 pip，复用 Bazel 8.9.0 安装、KOL token `insteadOf` 与三条窄缓存） | 快车道全量预热 + 真机 `bazel test --test_tag_filters=real_godot //... --local_test_jobs=4 --test_output=summary`（全量预热进缓存） |

- **KOL tar 现场制取与缺 token 不假绿**：制备步骤 `if: env.KOL_TOKEN != ''`（`secrets.KOL_CHECKOUT_TOKEN`），现场生成两棵 tar；`KOL_TOKEN` 为空时该步骤跳过，后续 `bazel test` 因缺 tar 输入判红。制 tar 步骤里的 `|| true`/`|| echo` 吞错使失败点后移到缺输入红，因 KOL 测试 fail-loud 不会假绿（已知 LOW，留后续收口）。

## 首次预热（本机 dl.google.com 不可达时）

`rules_go` 的 Go SDK 用官方默认下载地址与校验值，仓库不写本机专用镜像。本机访问不到 `dl.google.com` 时，先在可访问环境跑 `bazel fetch //...` 或 `bazel run //:gazelle` 填充仓库缓存，或用官方 `--distdir=<本地归档目录>` 预置包。仓库缓存按内容 sha256 寻址，命中后离线运行不再访问该地址。
