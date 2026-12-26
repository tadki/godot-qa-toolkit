# Bazel 快车道（SEE-1819）

`bazel test --test_tag_filters=-real_godot //...` 是快车道的 Bazel 形态：账本
（BUILD 文件）由官方 Gazelle 按文件生成，选测靠 Bazel 原生 `rdeps`（改了什么
只重跑受影响的目标），缓存是 Bazel 原生磁盘缓存（官方默认位置，全 worktree
共用）。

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
- 树 2（fork_cli）：`third_party/kol-fork-cli-tree.tar.gz`，sha256 `3601dd29…`，
  来自 KOL `ae05b3e5…` + godot-mcp 子模块物化（含预构建 `server/dist/cli.js`）。
- 制取：对本地 KOL 检出 `git archive <sha>`（树 2 另做 `addons/godot_mcp` 的
  子模块物化与 `npm ci && npm run build`，见 `bazel/kol_targets_see1819.txt`）。
- 这些目标带 `local`、`no-cache`、`no-remote-exec` 三标签：Bazel 的磁盘缓存
  在官方定义里算本地缓存（CI 上传的正是它），所以 `no-cache` 是防私有内容
  落缓存的硬约束——每次 `bazel test` 这几条都真跑。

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
