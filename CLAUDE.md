# godot-qa-toolkit 本地主仓库规则（SEE-1416 事件后比照 KOL 设立）

**主仓库本地路径**：`/home/jerry/tools/godot-qa-toolkit/`（WSL 规范检出，gqt 全局 CLI 的 editable 安装源）
- 非万不得已禁止防御性编程，尽可能使用事件驱动。

## 主仓库保护（比照 KingOfLikes CLAUDE.md §1 同款约束）

- **严禁切换本地主仓库分支，本地主仓库分支应永远为 master**
- **严禁直接在本地主仓库修改/提交代码**：agent 的一切代码工作必须走 Multica 受管 worktree（`multica repo checkout` 产出，位于 `~/.multica_workspaces/.repos/…/github.com+tadki+godot-qa-toolkit.git/worktrees/`）或独立任务检出；共享分支（`shared/SEE-XXX`）只允许在 worktree/独立检出内 checkout，**不得在本主检出上 checkout**
- 入主通道只有一条：worktree/共享分支 → GitHub PR → merge origin/master；repo-sync 负责把远端 master 同步回本主检出
- 本主检出上 **禁止运行 `gqt mutation` / `gqt measure coverage`** 之外的长驻流程；repo-sync daemon（`.dev/repo-sync/`）是本目录唯一的常驻写手，其余常驻进程不得指向本目录
- push 纪律：只推 `shared/SEE-XXX` 共享分支（显式 refspec），严禁直推 master
- **主检出里不跑 Bazel**：本地日常与门禁同为 Bazel 选测（快车道 `bazel test --test_tag_filters=-real_godot //...`、全量 `bazel test //...`），只在受管 worktree / 隔离副本跑；两条必需检查 `Fast pytest (affected)` 跑快车道选测、`Real-Godot tests (affected)` 跑真机选测 `bazel test --test_tag_filters=real_godot //... --local_test_jobs=4`；原生 `PYTHONPATH="$PWD/src" python3 -m pytest tests/` 作对照

## 测试脚本规范

- 测试脚本必须自包含：每个脚本自带 before_each/after_each 还原其触达的全部全局状态（autoload 单例、user:// 存档、场景树），不得依赖其他脚本的执行顺序或残留状态
- 测试只写行为断言，禁止源码文本/结构等非行为断言。

## 文档路由

写代码或改文档之前，按下表只读需要的那一两篇；全量清单见 `docs/README.md`（索引）。

| 要做什么 | 先读 |
|---|---|
| 写或改任何文档 | `docs/doc-maintenance.md`（拆解、耦合、自检、交付）；类别规范在 `docs/doc-specs/` |
| 改旗标、JSON 字段、退出码、写入边界 | `docs/contracts/` 对应域的分册（入口 `docs/contract.md`）与对应的 `docs/runbook/` 分册，同一提交更新 |
| 改跨模块依赖、缓存读写、执行层 | `docs/architecture/` 的 `module-map.md`、`artifacts-and-cache.md`、`gutexec.md` |
| 做重大取舍或推翻旧设计 | 新增 `docs/adr/NNNN-*.md`，现状文档只留链接 |

- 现状类文档只写当前态；文档与代码不一致时以代码为准并回改文档。

## 背景

2026-10-15/16 SEE-1416 事故：agent 在本主检出上 checkout 共享分支，与 repo-sync 的分支守卫（stash+强切 master）互相拉锯，导致 4 个 commit 直接落在本地 master 并被同步器如实推上 origin/master，绕过 PR。本规则防止复发；架构级修复（受管 worktree 化、repo-sync 守卫改跳过）另行 issue 跟进。
