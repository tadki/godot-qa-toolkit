# 测试侧约定：Bazel 快车道与真机车道

本册讲本库自测的 Bazel 快车道与真机车道：账本与新鲜度、依赖锁、KOL 输入与双车道语义、选测粒度与闭包边界、CI 门禁与缓存、常用命令。两条车道定义见 [README.md](README.md)，静态 lint 与 18 条上限见 [testing-lint.md](testing-lint.md)，真机运行器与 CI 见 [testing-gate.md](testing-gate.md) 与 [testing-ci-gate.md](testing-ci-gate.md)，回放契约见 [testing-replay.md](testing-replay.md)。取舍见 [ADR-0032](../adr/0032-bazel-ledger-selection-and-two-tier-ci.md)（账本选测与两层 CI、关闭 Nx / Turborepo）与 [ADR-0033](../adr/0033-python-baseline-312.md)（Python 3.12 基线）。

本文依据 `.bazelrc`、`MODULE.bazel`、根 `BUILD.bazel`、`bazel/defs.bzl`、`bazel/test_tables.bzl`、`bazel/real_inputs.bzl`、`tests/conftest.py` 与三份 workflow 写成；与代码不一致时以代码为准。

## 基础版本与全局配置

- **Bazel 版本**：`.bazelversion` 钉 `8.9.0`。`ci-bazel.yml` 与 `ci-bazel-prewarm.yml` 下载官方 `bazel-8.9.0-linux-x86_64` 并用 `sha256sum -c` 核对摘要 `bc4b5efbaf8b1d85913fb0e6873e40e4d9b33244d30cbbbbcd1b7835d940f8fa`（装到 `~/.cache/bazel-bin/8.9.0`）。
- **`MODULE.bazel`**：Bzlmod 依赖 `rules_python` 2.5.2、`rules_python_gazelle_plugin` 2.5.2、`gazelle` 0.55.0（`repo_name = "bazel_gazelle"`）、`rules_go` 0.59.0；hermetic Python 只钉 `3.12`（`python.toolchain(python_version = "3.12")`、`pip.parse` 同 `python_version`）；`pip.parse` 以 `requirements_lock.txt` 建 hub `pypi`。`rules_python_config.explicit_init_py(default = True)` 不生成幻影 `__init__.py`。
- **`.bazelrc` 四项**：

| 配置项 | 当前值 | 语义与边界 |
|---|---|---|
| 磁盘缓存 | `build --disk_cache=~/.cache/bazel-disk-cache` | 参数须带 `=`（裸写吞下一行选项，空值关闭）；`~` 展开到 passwd 主目录而非 `$HOME`（改 `$HOME` 不能隔离盘缓存），各 worktree 共享；隔离盘缓存显式传 `--disk_cache=<绝对路径>` |
| 便捷链接 | `build --symlink_prefix=/` | 仓根不留 `bazel-*` 软链（`.gitignore` 等已兜底）；JUnit 取 `"$(bazel info bazel-testlogs)"`，不拼 `bazel-testlogs` |
| 抖动即红 | `common --flaky_test_attempts=1` | 禁重试掩盖抖动 |
| 本地并发 | `test --local_test_jobs=8` | 限 8 路防子进程挤爆计时敏感用例，命令行可覆盖 |

仓内不配远端缓存/执行与默认 `test_tag_filters`；`py_test` 无 `manual` 标签，裸 `bazel test //...` 含真机车道目标（`REAL_GODOT_LABELS` 由生成器从标记派生）。主检出 `/home/jerry/tools/godot-qa-toolkit` 里不跑 Bazel，只在受管 worktree / 隔离副本跑。

## 常用命令

都在仓库根执行，按原生依赖图与结果缓存自动选测，无自写选测脚本。

```bash
# 本地日常快车道选测：排除 real_godot，未变目标命中缓存跳过（rc=0）
bazel test --test_tag_filters=-real_godot //...

# 本地全量一条命令：快车道 + 真机车道都按账本与缓存选测（rc=0）
bazel test //...

# 真机车道全量选测（默认沙箱，--local_test_jobs=4）
bazel test --test_tag_filters=real_godot //... --local_test_jobs=4

# 真机验收强制真跑一次（绕过结果缓存）
bazel test --test_tag_filters=real_godot //... --nocache_test_results --test_output=summary --local_test_jobs=4

# 强制真跑指定门目标（rc=0）
bazel test //:ruff_f821_test --nocache_test_results

# 增删测试或改 import 后更新 Gazelle 账本（rc=0，无 failed to parse 告警）
bazel run //:gazelle

# 列出 28 个真机目标
bazel query 'attr(tags, "real_godot", kind("py_test rule", //tests/...))' --output=label

# 定位本次运行的 JUnit test.xml 根目录
bazel info bazel-testlogs
```

| 检查 | 命令 | 通过条件与细则 |
|---|---|---|
| 新鲜度三目标 | `bazel test //:gazelle_test //:requirements_test //:gazelle_python_manifest_test` | rc=0；判据见 [testing-lint.md](testing-lint.md)「Bazel 适配 lint 与门目标」 |
| 三道静态门 | `bazel test //:ruff_f821_test //:import_gate_test //:complexity_gate_test` | rc=0（分别输出 `ruff F821 clean`、`import gate: compileall + 19 leaves PASS`、`complexity gate PASS`）；负控含 `F821`、叶子 import 失败、复杂度超限时非零退出 |
| KOL 名单一致性 | `bazel test //:kol_targets_manifest_test` | rc=0，`kol_targets: 5 entries PASS` |
| 18 条上限与基线 | `PYTHONPATH="$PWD/src" python3 tools/lint/see1819_cap.py` | 末行 `manifest_entries=101 checked_files=<非真机收集文件数> PASS`、rc=0（口径见 [testing-lint.md](testing-lint.md)） |

缓存差异：`//:gazelle_test` 自带 `external`、`no-cache`、`no-sandbox` 每次真跑；`//:gazelle_python_manifest.test`（`test_suite` 展开的 `go_test`）与 `//:requirements_test` 输入未变可命中缓存。

真机目标接线（输入钉法与升级见 [testing-ci-gate.md](testing-ci-gate.md)「Bazel 真机车道与 GUT 钉值」，影响因素见 [testing-gate.md](testing-gate.md)「真机影响因素盘点表」）：`REAL_GODOT_LABELS` 28 个目标去 `fast`/`manual` 加 `real_godot`（不带 `no-cache`，走原生结果缓存与依赖图选测）；`data` 加 `@godot_engine//:godot`、`@gut//:gut`、`@gut//:gut_cmdln`；`env` 传 `GQT_GODOT_BIN`（`$(rootpath @godot_engine//:godot)`）与 `GQT_FORMS_GUT_CMDLN`（`$(rootpath @gut//:gut_cmdln)`），由 `conftest._see1820_resolve_real_input_paths` 解析为绝对路径；`args` 前导 `["-p", "no:randomly", "-m", "real_godot"]`（漏 `-m` 会被默认 `not real_godot` 反选成 0 条）；默认沙箱、`timeout` 缺省 `"long"`，日常加 `--local_test_jobs=4`。

## 账本（BUILD）与 Gazelle 规则

- **粒度与命名**：根 `BUILD.bazel` 写 `# gazelle:python_generation_mode file` 按文件生成，目标名 = 文件 stem（`tests/unit/test_foo.py` → `//tests/unit:test_foo`）；`python_generation_mode_per_file_include_init false` 使 `__init__.py` 不生成 per-file 目标（`src/godot_qa_toolkit:__init__` 手写为 `py_library`）；`python_resolve_sibling_imports true` 解析同包兄弟导入。
- **宏映射与规则类型**：`tests/BUILD.bazel` 顶部 `# gazelle:map_kind py_test pytest_test //bazel:defs.bzl` 把 `py_test` 映射到 `bazel/defs.bzl` 的 `pytest_test` 宏（包装官方 `@rules_python//python:pytest_test.bzl`）。落地 kind 仍是 `py_test`（查 `kind("py_test rule", …)`，`kind("pytest_test rule", …)` 查不到）。`srcs` 只放测试文件，helper 进 `deps`、数据进 `data`。
- **按包生成例外**：`src/godot_qa_toolkit/` 下 `attrmap`、`gherkin`、`gutexec`、`mutation` 四个 `BUILD.bazel` 写 `# gazelle:python_generation_mode package`，收敛含包内循环依赖的包。
- **排除面与 wrapper**：根 `BUILD.bazel` 用 `# gazelle:exclude` 排除 `third_party`、`bazel`、`tools`、`desc` 四目录及 5 个 `see1819_gate_*.py` wrapper（根手写 `py_test` 用 `runpy.run_path` 调 `tools/` 实现，避免跨包直引 `tools/`）。`/desc/` 在 `.gitignore` 中，临时脚本放 `desc/tools/` 不被扫成目标。实现在 `tools/lint/{ruff_f821_gate,requirements_lock_check,kol_targets_manifest_check}.py` 与 `tools/gates/{import_gate,complexity_gate}.py`，经 `exports_files` 供根 `data` 引用；`tools/gates:gqt_cli` 为 `py_binary`（调 `godot_qa_toolkit.cli:main`）。
- **`resolve` 与动态依赖**：根 `BUILD.bazel` 3 条 `# gazelle:resolve`：`py grammar_override` → `//src/godot_qa_toolkit:grammar_override`，`_pytest` 与 `_pytest.fixtures` → `@pypi//pytest`。`importlib.import_module` 静态解析不到时一律在 `.py` 的 `import` 行尾用 `# gazelle:include_dep <模块标签>` 声明（原 `EXTRA_DEPS_BY_LABEL` 集中手抄表已退役）。`from . import X` 会被官方解析器跳过，仓内已改为绝对 import。

## 加测试、加依赖与升级 Bazel

### 加一个测试

1. 新建 `tests/unit/test_foo.py`：遵守 `not real_godot` 口径 ≤18 条与 `sys.path` / `__file__` 写法（见 [testing-lint.md](testing-lint.md)）。真机用例打 `pytest.mark.real_godot` 标记，然后运行生成器自动派生名单（一个文件只属一条车道，禁止手工往 `REAL_GODOT_LABELS` 里加标签）。
2. 更新账本并跑新测试与新鲜度门（标签 = 文件 stem，rc=0）：

```bash
# 更新 Gazelle 账本与真机派生名单（通过判据：rc=0）
python3 tools/lint/gen_repo_filegroups.py
bazel run //:gazelle

# 跑新测试目标并核对账本新鲜度（通过判据：rc=0）
bazel test //tests/unit:test_foo //:gazelle_test
```

3. 运行期读取仓树/仓内文件的测试在自身 `.py` 的真实单行 `import` 语句行尾写注释 `# gazelle:include_dep //:cat_<类别>_info`（逗号分隔多类别；按所需目录类别取 `src_all`/`tests_all`/`docs_all`/`tools_all`/`root_all` 等，整仓 `all` 仅限跨类都读），Gazelle 自动生成 `deps`，不手改生成器 BUILD；机器审计 `tests/unit/test_see1825_scan_decl_guard.py` 拦漏声明与过度挂 `all`。起子进程运行项目 CLI 统一挂辅助库载体 `# gazelle:include_dep //:cli_subproc_py_info`；动态 import 模块用 `# gazelle:include_dep <模块标签>` 声明（原 `CLI_SUBPROC_TEST_LABELS` 与 `EXTRA_DEPS_BY_LABEL` 手抄表均已退役）。

#### Gazelle 覆盖外测试方式规范（§SPEC-055/056，常设防复发门守护）

**一、新增测试的唯一做法**

1. 测试文件放进对应车道的既有目录（普通单测 `tests/unit/`、BDD `tests/bdd/`、集成 `tests/integration/`、带 `pytest.mark.real_godot` 的真机用例），优先直接 `import` 被测函数做进程内断言；只有判据本身就是 CLI 进程契约、pytest 收集期行为或引擎拉起时才起子进程。
2. 跑 `python3 tools/lint/gen_repo_filegroups.py`（同步派生真机名单与类别包）与 `bazel run //:gazelle` 生成 BUILD 规则；除真机车道接线需要的结构标签外**不手工往测试 `tags` 里加标签**，不新建标签→输入/车道名单的集中字典。
3. 运行时推导不出的输入**只能**通过下面三种在范围内的声明方式获得；新增后跑 `//:scan_inputs_declared_test` 与 `//:gazelle_out_of_scope_lint_test` 全绿才算合规。

**二、三种在范围内的声明方式**

| 方式 | 写法与适用场景 | 例子 |
|---|---|---|
| ① 源文件内注解（`source_annotation`） | 在 `.py` 的单行 `import` 行尾写 `# gazelle:include_dep <标签>`（多个用逗号分隔），Gazelle 原生写进目标 `deps`。适合：按目录类别声明读仓输入（`//:cat_<类别>_info`）、动态 import 的具体模块标签（`//src/...:<模块>`）。 | `from pathlib import Path  # gazelle:include_dep //:cat_src_all_info` |
| ② 目标自身规则里生成器不管理的属性（`rule_attribute`） | 在根级 `# keep` 手写 `py_test` 门的 `data`/`env` 里声明输入或环境注入，或在 `# keep` 规则上固定属性。**所有非生成器 `pkg_files` 的 `# keep` 必须紧邻其上方带 `# keep_reason: <非空理由>`**，否则防复发门判红。 | 根 `BUILD.bazel` 手写门的 `data = [":cat_tools_all_info"]` 并配 `# keep_reason: …` |
| ③ 声明了该输入的辅助库（`helper_library`） | 用预先声明好输入的辅助库/载体经 `deps`（或经 ① 的 `include_dep` 进 `deps`）传递 runfiles。适合：CLI 子进程测试挂 CLI 载体（`data` 含 `gqt_cli` 与完整 `src` 闭包），共享夹具逻辑挂 `tests/support` 模块。 | `# gazelle:include_dep //:cli_subproc_py_info`（runfiles 自动带 `gqt_cli` 与完整 `src` `.py` 闭包） |

**三、何时必须用外部依赖标签**

- 输入是**外部可执行文件或外部样本包**（Godot 引擎 `@godot_engine`、GUT `@gut`、ruff 二进制 `@pypi//ruff`、KOL 样本 tar 等）或宿主系统工具（`bash`、`git`）时，不能放进源码类别包冒充源码：外部仓库目标必须以标签形式挂在目标 `data`/`deps`（方式②）或由辅助载体/宏挂载（方式③，例如真机车道由宏按派生的 `REAL_GODOT_LABELS` 自动挂 `@godot_engine`/`@gut` 与 `GQT_GODOT_BIN` 环境）。
- 系统 `bash`/`git` 属于宿主工具链 PATH 输入，测试里直接用命令名调用并在普查中归类为「外部工具链」；不得为调系统命令再建按标签手抄登记表。
- 确属声明了仍无法在默认缓存下保证正确、且对照实验验证不过的目标，按 §SPEC-052 打官方 `external` 标签永不缓存兜底（仅限此例外，须写明原因；`tags` 除真机车道与 `external` 兜底外一律不改）。

**四、禁止事项与常设门**

- 禁止在 `bazel/test_tables.bzl`、`bazel/defs.bzl` 或任何 `bazel/*.bzl` 新增按标签手抄的测试输入/车道名单或按测试标签作键的字典；`KOL_TARGET_LABELS` 是唯一经 Leader 批准带理由保留的名单（理由：`bazel/kol_targets_see1819.txt` 双向机器核验常设对账）。
- 生成文件（`bazel/repo_pkg_filegroups.bzl`、`bazel/test_tables.bzl`）带 `GENERATED ... DO NOT EDIT` 头，禁止手改，也不在其行尾手写 `# pin:` 注解（生成器重跑会抹掉注解）。
- 常设检查 `//:gazelle_out_of_scope_lint_test`（实现在 `tools/lint/gazelle_scope_lint.py`，含干净树正面对照与 7 条负控自测）对以上每类违规判红；普查机器核验与书面口径由 `//tests/unit:test_see1825_gazelle_scope_census` 守护（`tools/lint/gazelle_scope_census.py` 单源）。

### 加依赖与更新锁

- **锁组成与哈希**：`requirements.in` 非注释非空行 **27** 行实测 = Python 3.12 下 `pip install -e '.[test]'` 的 **25** 个第三方包（含 `lark[regex]==1.2.2`）+ 官方 `pytest_test` 在 `rules_python` 2.5.2 下必需的 `pytest-bazel==1.0.0`、`pytest-randomly==3.16.0` 两插件，不升级第三方包；`requirements_lock.txt` **27** 包全带 `--hash=sha256:`。
- **更新步骤**：联网改 `requirements.in` → 同步 `requirements_lock.txt` 版本与 `--hash=sha256:` 保持包集合一致（自写制锁流程产物，头注释 `# GENERATED by SEE-1819 lock tooling`，重算哈希需访问 PyPI）→ `bazel run //:gazelle_python_manifest.update` 写回 `gazelle_python.yaml`（包名→import 模块映射，新鲜度由 `//:gazelle_python_manifest_test` 校验）→ `bazel test //:requirements_test //:gazelle_python_manifest_test`（rc=0）。
- **离线锁检查**：`//:requirements_test` 调 `tools/lint/requirements_lock_check.py` 离线核对（官方 `compile_pip_requirements` 带 `requires-network` 与 `no-sandbox`，离线 `--nofetch` 跑不了）：查 `.in`/锁版本漂移（`MISSING_IN_LOCK` / `VERSION_DRIFT`）、缺哈希（`UNHASHED`）、多余包（`LOCK_ONLY_PACKAGES`）；末行 `requirements: .in=27 lock=27 PASS|FAIL`，rc 0 / 1。

### 升级 Bazel

1. 改 `.bazelversion`；同步改 `ci-bazel.yml` 两 job 与 `ci-bazel-prewarm.yml` 里 `Install Bazel …` 步骤的版本目录、下载 URL、sha256（三处当前硬编码 `8.9.0` 与上方 sha256）及缓存 key 版本段。
2. 在隔离副本跑新版本 `bazel --version`、`bazel run //:gazelle` 确认账本零 diff，再跑新鲜度三目标、三道静态门与受影响测试子集全绿后提交。

## 生产面适配边界

`bazel/src_adaptations_see1819.txt` 已按 §SPEC-050 退役（无代码消费者，仅存档未核对；128 条适配记录行为不变由全量测试、门禁 CI 与合并后 `gqt doctor` 兜底）。

## 依赖与 data 的按需挂法

宏 `bazel/defs.bzl` 的 `pytest_test` 是薄封装，不挂全树默认 `deps` / `data`：

- **标签 / env / args / imports**：普通目标加 `fast`（KOL 另加 `local`、`no-cache`、`no-remote-exec`；真机换 `real_godot`）；固定 `PYTHONDONTWRITEBYTECODE=1`、`PYTHONNOUSERSITE=1`（与根级手写门一致）；`args` 前加 `["-p", "no:randomly"]` 关随机顺序（`pyproject.toml` `addopts` 仍是 `-q --import-mode=importlib --strict-markers`，原生 `pytest` 不变）；默认 `imports = ["../.."]`。
- **`deps` 与基础 `data`**：`deps` 只加 `//src/godot_qa_toolkit:__init__` 与 `@pypi//pytest_timeout`（测试自身的类别载体/动态模块/CLI 载体由 `.py` `# gazelle:include_dep` 声明由 Gazelle 写入 `deps`）；基础 `data` 为 `//:gqt_pyproject`（`pyproject.toml` + `tests/test_count_baseline_see1819.txt`），`tests/bdd` 目标另加 `//:gqt_features`，KOL 目标另加两棵 tar。

测试车道与按目标挂法只保留「一个带理由保留的名单 + 一个生成器派生的名单」：

| 名称 | 所在文件 | 性质与理由 |
|---|---|---|
| `KOL_TARGET_LABELS` | `bazel/defs.bzl` | 5 个 KOL 目标加三标签与两棵 tar；因 `kol_targets_manifest_check.py` 正则直读该文件而放这里 |
| `REAL_GODOT_LABELS` | `bazel/test_tables.bzl` | 28 个真机目标名单；接线见「常用命令」末段 |
| `CLI_SUBPROC_TEST_LABELS` | `bazel/test_tables.bzl` | 子进程调 `gqt` 的目标 `data` 加 `//tools/gates:gqt_cli`（子进程输入，非 import `deps`） |
| `SCAN_TEST_LABELS` | `bazel/test_tables.bzl`（实测 44 标签） | `data` 加 `//:gqt_all_py_tree`、`//:gqt_repo_data_tree`、`//:gqt_features`、`//:github_tree` |
| `EXTRA_DATA_BY_LABEL` / `EXTRA_DEPS_BY_LABEL` | `bazel/test_tables.bzl` | 按单个目标精确补 `tests/fixtures/`、`benchmarks` 目标、`tests/bdd` 树与动态 `importlib` 模块 |

以下集中手抄表**全部已退役**：`SCAN_TEST_LABELS` 与 `EXTRA_DATA_BY_LABEL`（D-014 退役）、`CLI_SUBPROC_TEST_LABELS`（D-016 退役：无真子进程闭包的条目直接移出零替代，确有子进程的改挂 `//:cli_subproc_py_info` 载体自声明）、`EXTRA_DEPS_BY_LABEL`（D-016 退役：全部迁 `.py` `# gazelle:include_dep` 模块标签，宏 `_extra_for` 已删）。

替代的「按类别一次定义、自动包含」目录文件包机制如下：

- 每个含 `BUILD.bazel` 的包有 `# keep` 的 `pkg_files`（`glob(["**"])`，排除缓存目录与 `third_party`，包内任何新文件与 `BUILD.bazel` 自动在内）。生成器 `tools/lint/gen_repo_filegroups.py` 生成 `bazel/repo_pkg_filegroups.bzl` 的 `CAT_SPECS`（`src_all`/`tests_all` 等目录类别、`root_all` 根包直属文件、`all` 整仓），并由 `bazel/repo_filegroups.bzl` 宏统一创建 `//:cat_<类别>_files` 与载体 `//:cat_<类别>_info`。
- 重生成与新鲜度：运行 `python3 tools/lint/gen_repo_filegroups.py`（或 `bazel run //tools/lint:gen_repo_filegroups`）；新鲜度与漏声明由 `test_see1825_scan_decl_guard` 机器拦截（读仓测试缺类别声明、过度挂 `all`、或 `.py` 声明后未跑 `bazel run //:gazelle` 同步 `deps` 都会判红）。类别包不会把无关目录的改动扩散给不读该目录的测试，不读仓的测试输入保持不变。
- 根级 `# keep` 手写 `py_test` 门在自身 BUILD 规则的 `data` 里声明各自需要的类别文件包或单文件输入。扫描入口另有「看得见树」哨兵护栏（`tests/support/lint_tree_guard.py`）：扫不到哨兵文件时判红，不以 0 文件/0 违规放行。
- 缓存可信度逐目标对照实验：在 `/tmp` 普通非硬链隔离副本上运行 `tests/integration/check_see1825_scan_input_decls.py --project-root <副本>`，预热默认缓存后逐目标「造违规 → 无 `--nocache_test_results` 实跑变红 → 还原恢复绿」并核验 `bazel run //:gazelle` 零 diff 与 `//tests:conftest` 闭包不变。确实声明不全或对照实验过不了的目标才打 `external` 标签并在批汇报单列原因。

`cat_<类别>_files` 只含本类别目录的文件：改 `docs/` 只触发声明了 `docs_all`（或 `all`）的读仓测试重跑，不再让所有扫描目标一起重跑。

- 机器门常设化：根级门 `//:scan_inputs_declared_test` 逐目标核对「类别输入声明与 `external` 永不缓存二选一、扫描入口哨兵护栏、未登记读仓目标机器判红、生成器新鲜且声明零手抄整数」；根级门 `//:gazelle_out_of_scope_lint_test` 守「无新增手抄标签表、保留表对账、非 `pkg_files` 的 `# keep` 必带 `keep_reason`、无绕过声明读仓、生成器新鲜、动态导入与 CLI 子进程均有声明」（含 7 条负控自测与干净正面对照）；`//tests/unit:test_see1825_gazelle_scope_census` 核对七类覆盖外普查台账与手抄表清零；`//tests/unit:test_see1825_no_hand_input_registry` 核对集中手抄输入表已不存在、约定内新增读仓测试与新包不改名单即被生成器覆盖、非读仓测试不挂类别包。「必要且等价」台账由 `python3 tools/lint/gen_necessity_ledger.py --out <路径>` 从机器读仓集合生成，由 `PYTHONPATH="$PWD/src" python3 tools/lint/scan_input_decl_audit.py --ledger <路径>` 校验一一对应（含负控自测）。

## KOL 输入与双车道语义

### 两棵 tar 与制取

KOL 私有树在沙箱外物化成 tar 放 `third_party/`（`.gitignore` 忽略、不入 git），根 `BUILD.bazel` 用 `exports_files` 暴露；不走 `http_archive`，避免私有内容进依赖下载缓存。

| 项 | 树 1（wp1a 复杂度/风险钉） | 树 2（fork_cli） |
|---|---|---|
| 路径 | `third_party/kol-232a1580.tar.gz` | `third_party/kol-fork-cli-tree.tar.gz` |
| 来源 | KOL `232a158055fee6e17f7cb15cb2b62cb310f1090a` | KOL `ae05b3e52f3465530f09d0630949493a849586f5` 为底，`addons/godot_mcp` 换成 godot-mcp `db4270e9fb1dca13fa87fd24923968a28a6c3e8c`（`vendor.json` commit，含 `launch/`） |
| 钉死 sha256 | `3dc46d80e9da06ca1958d0916812f24c3d6b24ffa9f8f2c8fa89755b82c5eff8`（`kol_snapshot.py` 的 `SNAPSHOT_TAR_SHA256`） | `19a2ce01b336902e627d7ec0d34d2e3ab556c6844fcf3acf8d38f5de4410a531`（`test_see1288_fork_cli.py` 的 `TREE2_TAR_SHA256`） |
| 结构与校验 | 单一顶层目录 `KingOfLikes-Godot-232a158055fee6e17f7cb15cb2b62cb310f1090a/`；`materialize_kol_tar` 取唯一顶层目录并查 `systems`、`scenes`、`autoload` | 根为 `./`；预构建 `server/dist`（含 `cli.js`）后删 `node_modules` |

- **树 1 制取**（`git archive` 带固定 `--prefix`，sha256 等于上表全值）：

```bash
# 指定本机 KOL 检出路径并准备输出目录
KOL_DIR=/path/to/KingOfLikes-Godot
mkdir -p third_party

# 生成树 1 tar（固定前缀与绝对输出路径；相对 -o 会随 git -C 改变基准目录）
git -C "$KOL_DIR" archive --format=tar.gz --prefix=KingOfLikes-Godot-232a158055fee6e17f7cb15cb2b62cb310f1090a/ \
  232a158055fee6e17f7cb15cb2b62cb310f1090a -o "$PWD/third_party/kol-232a1580.tar.gz"

# 核对 sha256 等于上表树 1 全值
sha256sum third_party/kol-232a1580.tar.gz
```

- **树 2 制取**：`bazel/make_kol_tree2_tar.sh` 对两 commit `git archive` 拼装 `addons/godot_mcp`，在 `addons/godot_mcp/server` 跑 `npm ci --prefer-offline` 与 `npm run build` 后删 `node_modules`，用 GNU tar `--sort=name --mtime='UTC 2026-01-01' --owner=0 --group=0 --numeric-owner` 加 `gzip -n` 打包。硬性要求 `node`、`npm` 在 `PATH` 且 npm 成功，否则 stderr 报错 `exit 1`；末尾打印 `sha256sum`（跨机复现须 node/npm 构建一致）。

```bash
# 制取树 2 tar：KOL_DIR、GODOT_MCP_DIR 指向本机检出（期望 rc=0，打印 sha256 为上表树 2 全值）
KOL_DIR=/path/to/KingOfLikes-Godot GODOT_MCP_DIR=/path/to/godot-mcp \
  bash bazel/make_kol_tree2_tar.sh
```

### 目标、三标签与缓存边界

5 个 `KOL_TARGET_LABELS` 目标与 `bazel/kol_targets_see1819.txt` 由 `//:kol_targets_manifest_test` 核对一致。标签恰为 `["fast", "local", "no-cache", "no-remote-exec"]`（不带 `external`），`data` 同时挂两棵 tar：

| 目标 | 输入与用途 |
|---|---|
| `//tests/bdd:test_see1288_fork_cli` | 树 2 tar；fork CLI 真子进程执行，需宿主 `node` 与预构建 `server/dist` |
| `//tests/bdd:test_see1546_wp1a_kol` | 树 1 tar；wp1a BDD 真实 KOL 树钉 |
| `//tests/unit:test_complexity_wp1a_see1546` | 树 1 tar；复杂度真树钉 |
| `//tests/unit:test_risk_crap_contract` | 树 1 tar；风险真树钉（CRAP-Line 公式与状态契约） |
| `//tests/unit:test_risk_identity_shadow` | 树 1 tar；风险真树钉（identity/probe、shadow 选择与 performance 契约） |

- **标签语义与缓存边界**：`no-cache` 只关 disk cache（官方算本地缓存）与远端缓存的结果读写，不关本地 persistent action cache（同 output base 再跑仍可能 `(cached) PASSED`）；`local` 强制本地执行，`no-remote-exec` 禁远端执行。不用 `external`（每次重跑却仍写缓存；`gazelle_test` 的 `external` 属官方新鲜度宏）。
- **CI 三窄缓存路径**（`ci-bazel.yml` 两 job 与 prewarm 的 `actions/cache@v4` 各仅三条）：`~/.cache/bazel-bin/8.9.0`、`~/.cache/bazel/*/cache/repos`（`<output_user_root>/cache/repos`）、`~/.cache/bazel-disk-cache`。绝不缓存整个 `~/.cache/bazel`（含 `execroot`、`bazel-out`、`_tmp` 会把 KOL 内容带进 GitHub 缓存）。

### 双车道 fail-loud 与原生 skip

| 情形 | Bazel 车道（`TEST_SRCDIR` 或 `RUNFILES_DIR` 在位） | 原生 `pytest` 车道（非 Bazel） |
|---|---|---|
| 树 1 不可得 | 缺 tar 先输入解析红；夹具取不到一律 `pytest.fail`，`skipped=0` | 无 tar 且无 KOL 检出时 `test_see1546_wp1a_kol.py` 模块级 skip，另三文件部分函数 `skipif` 跳过；KOL 在位实跑 |
| 树 2 不可得 | 缺 tar 先输入解析红；收集期 `_tree2_path()` 无合格树 2 抛 `pytest.UsageError` 非零退出，`skipped=0` | `pytest.skip(..., allow_module_level=True)` 模块级跳过（D-006，2026-12-27 Atlas 裁决） |

- **原生对照 `fork_cli`**：`native-fast-pytest` 按树 2 底提交 `ae05b3e5…`（`submodules: recursive`）检出 KOL 到 `KingOfLikes-Godot` 并设 `SEE1288_REPO`；Bazel 车道用树 2 tar（含 `launch/`）实跑不跳过。

## conftest 适配：两侧共用与 Bazel 专有

`tests/conftest.py` 行为按车道区分（18 条上限钩子细则见 [testing-lint.md](testing-lint.md)）：

| 行为 | 生效车道 | 说明 |
|---|---|---|
| `collect_ignore_glob = ["*_boot.py"]` | 两侧全局 | 排除 `pytest_test` 生成的入口脚本 |
| `pytest_collection_modifyitems` 查 cap | 两侧执行 | 只查 18 条上限（`check_stale=False`），违规抛 `pytest.UsageError`；`SEE1819_CAP_REPORT_ONLY=1` 跳过 cap 段 |
| BDD 插件钩子与 `--bdd-step-report` | 钩子：BDD 子树；选项：两侧全局 | `tests/bdd/conftest.py` 挂 `tests.bdd.plugin` 钩子；根 `conftest.py` 仅以 `pytest_addoption` 注册 `--bdd-step-report` |
| 子进程 `PYTHONPATH` | Bazel 专有 | 把 runfiles `_main/src` 与各 hub `site-packages` 追加进 `PYTHONPATH` |
| `GQT_PERF_BUDGET_DIR` / `__main__.__spec__` | Bazel 专有 | 预算目录指到 `TEST_TMPDIR`（沙箱 `/var/tmp` 只读）；补空 `__main__.__spec__` 防 spawn/forkserver 二次进 pytest |
| 每用例后清 `lru_cache` | Bazel 专有 | 清 `attrmap.map_source`、`mutation.sitefold` / `channel_router` / `truth_select` 缓存（`pytest-bazel` 复用截断 `tmp_path`） |
| `HOME` 隔离 | Bazel 专有 | `TEST_SRCDIR` 在位时把 `HOME` 指到每用例独立 tmp 目录 |
| `_guard_repo_root_qa_cache` | 两侧 autouse | 清 `.qa-cache` 时 `getcwd()` 遇 `OSError` 容错返回 |

## 选测粒度、conftest 闭包与目标计数

选测靠 Bazel 原生 `rdeps` 与结果缓存。`tests/` 测试目标 `deps` 都直挂 `//tests:conftest`，依赖图都含其传递闭包。

- **闭包实测**（2026-12-29 于本分支 `bazel query`）：`deps(//tests:conftest) intersect kind("py_library rule", //src/...)` 为 **2** 个 `py_library`（`//src/godot_qa_toolkit/gutexec:gutexec`、`//src/godot_qa_toolkit:digest`）；`tests/bdd:plugin` 的 py_test `rdeps` 为 **13** 个 `//tests/bdd:*` 目标（非 BDD 单测不进入）。根 `conftest.py` 不静态 import `attrmap` 与 `tests.bdd.plugin`（模式环境变量名用常量 `GQT_ATTRIBUTION_MAP_MODE`、账本仅在 `map_source` 已入 `sys.modules` 时复位），业务侧只保留 `gutexec.perf`。
- **影响面双探针**（`rdeps` py_test 命中数、真机命中；2027-01-02 于 `1fd54cca` `bazel query` 实测）：`//src/godot_qa_toolkit:cli_envelope.py` 为 **210** 个、真机 **12/28**；`//src/godot_qa_toolkit:map_errors.py` 为 **71** 个、真机 **2/28**（公开错误类型定义在 `map_error_types.py`，`map_errors.py` 作兼容再导出，命中为直接引用兼容叶的目标与全树扫描类目标）。日常 `bazel test` 叠加结果缓存跳过未变目标。
- **公共背包防回归 lint**：`tests/unit/test_conftest_dependency_lint.py` 全 AST（含函数体内）检查根 `tests/conftest.py`：禁 `import *`；`godot_qa_toolkit*` / `tests.bdd*` import 须在白名单 `ALLOWED_ROOT_CONFTEST_IMPORTS`（仅 `godot_qa_toolkit.gutexec.perf`）；纯 Python AST 静态 `src/godot_qa_toolkit/` 传递闭包文件数上限 `MAX_SRC_CLOSURE_FILES = 10`（实测 8）。

目标计数口径（2027-01-02 于 `1fd54cca` 实测 `git ls-files` 与 `bazel query`，随增删测试变化）：

| 口径 | 实测值 | 查法与构成 |
|---|---|---|
| `tests/**/test_*.py` 数 = `py_test` 目标数 | **568 = 568** | `git ls-files 'tests/**/test_*.py'` 与 `bazel query 'kind("py_test rule", //tests/...)'` |
| `real_godot` 真机目标 | **28** | `attr(tags, "real_godot", kind("py_test rule", //tests/...))`（11 个 `tests/real/` 之外的目标 + 17 `tests/real`，无 `manual`） |
| `tests/` 下 `fast` 标签目标 | **540** | `attr(tags, "fast", kind("py_test rule", //tests/...))`（568 - 28） |
| 日常 `--test_tag_filters=-real_godot //...` 目标数 | **547** | `tests(//...) except attr(tags, "real_godot", tests(//...))` = 540 + 7 个根非真机测试目标（5 个手写门、`//:gazelle_test`、套件展开 `//:gazelle_python_manifest.test`）；`tests(//...)` 全展开 575 |

- `*_bootstrap` 是 `py_binary` 非测试目标，不计入上表。
- **与原生逐条对账方法**：同机放好两棵 tar 时，比对原生 `-m "not real_godot"` nodeid 与 `"$(bazel info bazel-testlogs)"` 下 `test.xml` 的 `<testcase>`（`classname` 转 `路径.py` + 类名拼 `name`，保留参数化后缀）的 `comm -3`。通过条件：双向差 0、`failures=0`、`errors=0`、KOL 无 `<skipped/>`；总条数不写死。

## CI 阶段边界与门禁切换

- **换门目标必需检查与 ruleset 时点**：`ci-bazel.yml` 两 job 显示名 `Fast pytest (affected)`（`affected-fast-pytest`）与 `Real-Godot tests (affected)`（`affected-real-godot`）是本 PR 换门目标必需检查；**ruleset `25349180` 于 Owner 终批后合并前同步切换**为这两条新名（切换前线上 ruleset 必需检查实测仍为 `Fast pytest (unit + BDD, Python 3.12)`，不声称已生效）。触发为 `pull_request`（`branches: [master]`、`types` 四值含 `ready_for_review`）与 `workflow_dispatch`，无 `push`；两 job 跳过 Draft PR、转 ready 触发真跑；切换后须非 Draft 实跑两检查 `SUCCESS` 再合并（Draft `SKIPPED` 不算过）。
- **CI 命令与本地命令**：CI 跑 `bazel test --test_tag_filters=-real_godot //... --test_output=summary` 与 `bazel test --test_tag_filters=real_godot //... --local_test_jobs=4 --test_output=summary`（不加 `--keep_going` / `--nocache_test_results`，缓存未命中就真跑；本地去掉 `--test_output=summary` 即同一选测，本地全量 `bazel test //...` 含两车道）。零 pip，Python 3.12 由 hermetic toolchain 提供。
- **三窄缓存与 `${{ github.job }}` 隔离回退模板**（三处 job 逐字共用，完整 yaml 见 [testing-ci-gate.md](testing-ci-gate.md)）：
  - 路径仅三条 `~/.cache/bazel-bin/8.9.0`、`~/.cache/bazel/*/cache/repos`、`~/.cache/bazel-disk-cache`。bin `key: bazel-bin-${{ runner.os }}-8.9.0-bc4b5efb`（无 `restore-keys`）。
  - repos / disk 的 `key` 为 `bazel-<repos|disk>-${{ runner.os }}-${{ hashFiles('MODULE.bazel', 'requirements_lock.txt') }}-${{ github.job }}-${{ github.sha }}`；`restore-keys` 两行依次为 `bazel-<repos|disk>-${{ runner.os }}-${{ hashFiles('MODULE.bazel', 'requirements_lock.txt') }}-${{ github.job }}-`（本 job 车道前缀）和去掉 `${{ github.job }}-` 的公共前缀（回退命中另一车道或 prewarm 缓存）；都不中则全量真跑。
- **独立预热**：`ci-bazel-prewarm.yml` 只有 `schedule`（`17 3 * * *` UTC）与 `workflow_dispatch`（无 `pull_request`），job `prewarm` 无 `if`、零 pip，跑快慢全量预热保存 master 作用域缓存；prewarm 的 key 因 `github.job` 为 `prewarm` 由第二行公共前缀供 PR 回退命中。
- **KOL tar 实际机制（局部 `git -C ... config` + 无 `--filter` 三 SHA fetch，具名 fail-fast）**：`actions/setup-node@v4`（`20`）在 tar 步骤前；tar 步骤无 `if: env.KOL_TOKEN != ''`，首查 `KOL_TOKEN`（`${{ secrets.KOL_CHECKOUT_TOKEN }}`）为空即报 `KOL tar fail-fast: KOL_CHECKOUT_TOKEN is empty` 退出 1；在 `/tmp/kol`、`/tmp/godot-mcp` 用 `git -C /tmp/kol config url."https://x-access-token:${KOL_TOKEN}@github.com/".insteadOf "https://github.com/"`（godot-mcp 同理）把 token 写进**临时仓局部 `.git/config`**（不用 `git -c` 命令级注入、不写 `--global`，`.git` 在 `/tmp` 且 `git archive` 只取 tree）；**无 `--filter=` partial clone**，用 `git fetch --depth=1 origin <SHA>` 显式拉三个钉值 SHA（KOL `232a1580…`、`ae05b3e5…` 与 godot-mcp `db4270e9…`），再 `git archive` 树 1、跑 `bazel/make_kol_tree2_tar.sh` 制树 2；每步失败具名 `KOL tar fail-fast` 退出 1，无 `|| true` / `|| echo` 吞错。
- **`Configure git auth for Bazel repository fetch`（`Bazel test` 前的 `@gut` 鉴权）**：三窄缓存之后、`Bazel test` 之前（门禁两 job 与 prewarm 一致）执行：查 `KOL_TOKEN` 非空后 `git config --global url."https://x-access-token:${KOL_TOKEN}@github.com/".insteadOf "https://github.com/"` 写 `$HOME/.gitconfig` 并 `chmod 600`。原因：`real_inputs.bzl` 的 `git_repository(name = "gut")` 由 Bazel server 子进程 fetch 私有 KOL 仓，只读 `$HOME` 全局 git 配置、读不到 `/tmp/kol` 局部 config。`$HOME/.gitconfig` 不在任何 `actions/cache` `path` 内、不进测试 `env`、runfiles 或 tar。
- **旧门退役、原生对照与 JUnit**：`ci-pytest.yml`（旧 `Fast pytest (unit + BDD, Python 3.12)`）与 py310 兼容专扫已删除；`ci-realmachine.yml` 原生 `standalone` 每天一次（北京时间 12:00，UTC `0 4 * * *`，保留手动触发；Owner 2026-12-29 指令 `01a2c05a` 与《大计划》v1.4）全量真机（`standalone-aggregate` 带 `always()`），原生对照 `native-fast-pytest`（`Native full pytest (control)`，不经 Bazel）跑全量快车道原生 pytest（记 `build/pytest.rc` 后 `exit 0`）+ F821/Import/Complexity 三原生命令（不带 `if`），`if: always()` 上传 `bdd-migration-reports-native`（`bdd-step-resolution.json`、`pytest-run.json` 只在此 job 产出），末步 `Verify native pytest result` 不带 `if` 断言 `rc=0`；`notify-red.needs` 含它与 `standalone-aggregate`。Bazel 两 job 以 `if: always()` 从 `bazel info bazel-testlogs` 收集 `test.xml` 上传 `bazel-junit-${{ github.job }}`。`tests/real/` 17 文件 41 条 + 其余 11 个真机文件 34 条 = 28 目标 75 条。细节见 [testing-ci-gate.md](testing-ci-gate.md)。

## 首次预热（本机 dl.google.com 不可达时）

`rules_go` 的 Go SDK 走官方默认下载地址，仓内不写本机镜像。本机访问不到 `dl.google.com` 时，先在可访问环境跑 `bazel fetch //...` 或 `bazel run //:gazelle` 填仓库缓存，或用官方 `--distdir=<本地归档目录>` 预置；仓库缓存按 sha256 寻址，命中后离线不再访问。
