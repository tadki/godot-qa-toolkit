# 测试侧约定：真机 CI 门

本文讲 `.github/workflows/ci-realmachine.yml`：作业构成、触发、装 Godot 与升版、
红源通知与通路自检。门本身（运行态门 `standalone`）见
[testing-gate.md](testing-gate.md)；必需检查见 [README.md](README.md)。

## 真机 CI 门（不拦截 PR）

`.github/workflows/ci-realmachine.yml`（`name: ci-realmachine`）在 GitHub 的 ubuntu
runner 上把运行态门整套跑一遍：装 Godot（缓存未命中时下载官方 zip，先校验 sha512
再安装，步骤见下文「装 Godot 与升版」）、检出 KOL 取 `addons/gut`、过预检，然后
8 片并行加聚合，另配显式失败演示、定向循环、通路自检与红源通知。它**不在必需
检查内**：PR 合入看 `ci-bazel.yml` 的两条必需检查（`Fast pytest (affected)` /
`Real-Godot tests (affected)`，非 Draft PR），真机 CI 门不拦 PR（Owner 2026-12-05 裁决）。
新增同层原生对照 job `native-fast-pytest`（不经 Bazel）跑全量原生 pytest、三道静态门
原生命令并上传两份合并报告 `bdd-step-resolution.json` / `pytest-run.json`，兜底账本
漏记；`standalone-aggregate` 的 `if` 带 `always()`，分片失败时聚合仍实跑并判红。

| 作业 | 做什么 | 何时跑 |
|---|---|---|
| `standalone-shards` | 运行态门的 8 个分片，矩阵并行，片号 0–7 | 常规轮 |
| `standalone-aggregate` | 聚合 8 片，退出码即门结论（`if` 带 `always()`） | 常规轮 |
| `native-fast-pytest` | 原生对照：全量快车道 pytest、F821 / Import / Complexity 三道原生命令、两份合并报告上传 | 常规轮 |
| `negative-probes` | 三条显式失败演示 | 常规轮 |
| `c3r13-loop` | c3r13 两条用例的定向循环 | 手动，`loop=true` |
| `webhook-probe` | 向红源通知的入口 POST 一份测试负载 | 手动，`probe_webhook=true` |
| `notify-red` | 门变红时经 webhook 通知 | 任一门作业失败或被取消；整轮被取消时不跑 |

- **触发**：定时每天两次，加手动 `workflow_dispatch`；不随 push 或 PR 触发。定时是
  北京时间 12:00 与 20:00（cron `0 4 * * *` 与 `0 12 * * *`，UTC）。
- **定时只在默认分支上生效。** GitHub 的 `schedule` 只触发 master 上的工作流文件。
- **定时触发时刻与 cron 对不上，原因未查。** 2026-12-06 07:45 UTC 实查（命令见
  下）：master 上事件类型为 `schedule` 的运行当时只有一条，run
  47562946235，创建于 2026-12-05 20:01:36 UTC，头 `65e822e`，结论 success，墙钟
  3 分 58 秒（实测，取 GitHub 的运行计时）。20:01 UTC 是北京时间的 04:01，恰好是
  `0 4 * * *` 这条按北京时间读的时刻，与 cron 写明的 UTC 时刻对不上；工作流合进
  master 之后的 2026-12-05 12:00 UTC 与 2026-12-06 04:00 UTC 两个时刻，当时都没有
  对应的运行。定时会触发，但不按 cron 写的时刻，原因未查。GitHub 文档写明：高负载
  时定时会延迟，负载足够高时排队的运行会被丢弃，并建议避开整点，而 cron 落在
  整点。公共仓库 60 天没有活动时，定时工作流会被自动停用。

查定时运行（2026-12-06 实查时只有这一条）：

```bash
gh run list --repo tadki/godot-qa-toolkit --workflow ci-realmachine.yml --event schedule
```

**手动触发**有两个布尔输入 `loop` 与 `probe_webhook`，缺省都是 `false`。都不勾是
完整的一轮；勾了哪个，就只跑对应的那一个作业，其余全部跳过。走 Actions 页面
（`ci-realmachine` → Run workflow），或用命令：

```bash
# 完整的一轮
gh workflow run ci-realmachine.yml --repo tadki/godot-qa-toolkit --ref master
# 只跑通路自检
gh workflow run ci-realmachine.yml --repo tadki/godot-qa-toolkit --ref master \
  -f probe_webhook=true
# 只跑定向循环
gh workflow run ci-realmachine.yml --repo tadki/godot-qa-toolkit --ref master \
  -f loop=true
```

`--ref` 指向哪个分支，就跑那个分支上的工作流文件。工作流有改动的 PR 合并之前，把
`master` 换成分支名，跑的才是新版本。

- **装 Godot 先校验再安装。** 缓存未命中时，三个装 Godot 的作业（分片、显式失败
  演示、定向循环）都调 `tests/ci/install_godot.sh`：下载官方 zip，先按 sha512
  校验，校验不过就非零退出、不安装；校验通过才解压安装。期望的校验值与版本钉在
  工作流 `env` 的同一处（`GODOT_SHA512` 与 `GODOT_VERSION`）；校验值取自 Godot
  官方发布的 `SHA512-SUMS.txt`（官方不发布 sha256 的清单），钉住的校验值与其中
  `Godot_v4.6.2-stable_linux.x86_64.zip` 的条目逐字一致。缓存 key 带上校验值，
  版本或校验值一变缓存就失效；缓存命中时跳过下载与安装，复用的是校验过的二进制。
  升级 Godot 时原生 CI 改 `GODOT_VERSION` 与 `GODOT_SHA512`，并同步 `bazel/real_inputs.bzl`
  同名常量，步骤见下文「装 Godot 与升版」。
- **前置显式失败**：`standalone-shards` 先过预检 `tests/ci/ci_preflight.sh`。缺引擎、
  引擎版本不是 4.6.x、缺 GUT 来源（`KOL_CHECKOUT_TOKEN` 不可用时 KOL 检出被跳过）
  都具名拒绝，不静默绿。`negative-probes` 把三条拒绝路径各演示一次：运行器缺引擎
  退出 2、预检缺 GUT 退出 1、校验值不对时安装脚本非零退出且目标位置不出现二进制；
  哪一条没有按预期拒绝，该作业就失败。演示第三条要再下载一次官方 zip。
- **看结论**：`standalone-aggregate` 的退出码，以及日志里聚合的判定行（字段同
  [testing-gate.md](testing-gate.md) 的判定行）。分片作业全绿不等于门绿。聚合
  JSON、分片 JSON 与各段耗时（`timings-sa-*.json`）作为工件上传：
  `gate-sa-shard-<片号>` 与 `gate-sa-aggregate`，保留 30 天。
- **同一分支同时只跑一轮。** `concurrency` 组按分支，新的一轮会取消进行中的一轮。
  要手动跑定向循环或自检，先等正在进行的那一轮结束。
- **取消也算没过。** 作业撞上 `timeout-minutes`（分片 25 分钟、聚合 10 分钟）被
  GitHub 取消时，运行的结论是 `cancelled`，在 GitHub 上显示为灰色而不是红色。它
  仍然是一次没过的门，红源通知会为它发。整个运行被取消（被新一轮顶掉，或有人手动
  取消）时不发通知。
- **定向循环**：手动触发时把输入 `loop` 设为 `true`，常规作业全部跳过，只跑
  `c3r13-loop`：把 `test_c3r13_map_source_entries.py` 的两条真机用例连续跑 10 次，
  保留每轮现场工件（`c3r13-loop-keep`，保留 14 天）。一轮约 10 分钟。
  它在检出目录里直接跑真机用例，与「真机命令在 `/tmp` 下无 `.git` 的副本上跑」
  的约定不符，是有意的例外。
- **红源通知**：`notify-red` 在 `standalone-shards`、`standalone-aggregate`、
  `negative-probes`、`c3r13-loop` 任一结果为 `failure` 或 `cancelled` 时运行，经
  webhook 通知 Multica 里负责处理红源的 Atlas（接收端是一个只由 webhook 触发的
  autopilot）。负载带仓库、运行链接、运行号和出错的作业名。
  - 入口是自签证书的 HTTPS 入口。地址与证书放在仓库 secret
    `MULTICA_AUTOPILOT_WEBHOOK_URL` 与 `MULTICA_AUTOPILOT_WEBHOOK_CA`，不写进
    仓库、日志或工作流输出；CI 的请求必须带这张证书做校验。
  - 日志只打印状态行 `webhook notify: curl rc=<rc>, HTTP status=<code>`，2xx 才接着
    打印 `webhook notify delivered`。通知步骤是 `continue-on-error`：通知失败不改变
    门的结论，`notify-red` 作业本身也仍显示成功，所以送达与否要看这两行日志。
  - 地址的 secret 为空时跳过（`webhook skipped`）；证书的 secret 为空时具名失败。
  - 通路的搭建与撤掉办法记在 issue 里（SEE-1695、SEE-1702 的网络改动说明），不写进
    仓库。
  - 送达的验证现状：人为制造的红送达过一次
    （[run 47497726347](https://github.com/tadki/godot-qa-toolkit/actions/runs/47497726347)，
    被依赖的作业超时被取消，通知返回 200）；整轮被取消的一次
    （[run 47498192275](https://github.com/tadki/godot-qa-toolkit/actions/runs/47498192275)）
    没有发通知，与上面的约定一致。自然红下的送达还没有验证记录。
- **通路自检**：手动触发时把输入 `probe_webhook` 设为 `true`，只跑 `webhook-probe`：
  向同一个入口、用同一张证书 POST 一份测试负载（带 `probe: true`），打印
  `webhook probe: curl rc=<rc>, HTTP status=<code>`，2xx 才算自检通过，否则该作业
  红；两个 secret 任一为空时自检作业也红。这是从 GitHub 一侧验证入口可达的唯一
  手段。每跑一次自检，接收端的 autopilot 就会起一次 run，属预期，不要拿它做例行
  检查。自检返回 200 的记录有两次：代码头 `215c68b` 上一次
  （[run 47498360407](https://github.com/tadki/godot-qa-toolkit/actions/runs/47498360407)），
  master 上一次
  （[run 47513269144](https://github.com/tadki/godot-qa-toolkit/actions/runs/47513269144)）。

**耗时实测**（实测；整轮墙钟取 GitHub 计时接口的 `run_duration_ms`）。8 片形态
整轮全绿的运行有 9 次记录：其中 6 次在 217 到 226 秒之间；另 3 次是 master 上
198 秒（[run 47512881633](https://github.com/tadki/godot-qa-toolkit/actions/runs/47512881633)）、
分支上 217 秒
（[run 47516747000](https://github.com/tadki/godot-qa-toolkit/actions/runs/47516747000)，
走的是缓存未命中路径）与 227 秒
（[run 47550810011](https://github.com/tadki/godot-qa-toolkit/actions/runs/47550810011)，
代码头 `65e822e`；受测头 `74cb4df` 与它内容一致）。运行之间有波动。代码头
`65e822e` 这一轮的分段：

| 段 | 墙钟（秒） |
|---|---|
| `standalone-shards` 八片，片号 0 到 7（门内计时） | 131 / 131 / 146 / 147 / 169 / 165 / 176 / 130 |
| `standalone-shards` 八片（作业起止，含装环境） | 147 / 144 / 170 / 162 / 190 / 187 / 196 / 150 |
| `standalone-aggregate` | 8（门内计时）/ 25（作业起止） |
| `negative-probes` | 21（作业起止） |
| 整轮 | 227 |
| 各作业墙钟之和 | 1392（约 23.2 分钟，按作业起止时间戳） |

按上面三次运行推算，每天两次大约 45 到 46 个 runner 分钟（估计）。

定位（Owner 2026-12-05 裁决）：PR 合入只检查快车道；真机面每天两次在
CI 上检查，跑红经 webhook 通知 Atlas 安排处理，通知机制做在 GitHub CI 这一侧。

## 装 Godot 与升版

要装 Godot 的三个作业段（`standalone-shards`、`negative-probes`、`c3r13-loop`）
写法相同，每个作业段按下面的顺序走：

| 步骤 | 做什么 | 何时跑 |
|---|---|---|
| `Cache Godot binary` | `actions/cache@v4` 按键取回 `/usr/local/bin/godot`；键是 `godot-<runner.os>-<GODOT_VERSION>-stable-<GODOT_SHA512>` | 总是 |
| `Install Godot (cache miss path, checksum verified)` | 调 `tests/ci/install_godot.sh "$GODOT_VERSION" "$GODOT_SHA512" /usr/local/bin` | 缓存未命中 |
| `Godot health check` | `godot --version` | 总是；只有 `standalone-shards` 有这一步 |

- **缓存里存的是校验过的那一个可执行文件**，不是官方 zip。版本与校验值都在键里，
  任一处改了，旧缓存就取不到。取舍见
  [ADR-0012](../adr/0012-ci-godot-binary-verify-before-install.md) 与
  [ADR-0018](../adr/0018-ci-godot-cache-stores-the-unpacked-executable.md)。
- **`tests/ci/install_godot.sh <version> <sha512> <install-dir>` 是下载、校验、安装
  三步的单一出处。** 它下载官方 zip（`Godot_v<version>-stable_linux.x86_64.zip`），
  用 `sha512sum -c` 校验；校验不过就非零退出、不安装，校验通过才解压，把可执行
  文件移到 `<install-dir>/godot` 并加上执行位。`<install-dir>` 不可写时才用
  `sudo`。
- **日志对照。** 两条路径都在 CI 上走过。缓存未命中时，每个作业的日志是
  `Cache not found for input keys: godot-Linux-4.6.2-stable-<校验值>` →
  `install_godot: verifying sha512` → `godot.zip: OK` →
  `install_godot: checksum OK, installing`；缓存命中时是
  `Cache restored from key: godot-Linux-4.6.2-stable-<校验值>`，安装步骤跳过。
  显式失败演示里校验值不对的那一条是
  `sha512sum: WARNING: 1 computed checksum did NOT match` → `godot.zip: FAILED` →
  `install rc=1 (expect non-zero = refused at checksum)`。

**升级 Godot 版本。** 原生 CI（`.github/workflows/ci-realmachine.yml` 的 `env`）与 Bazel
真机车道（`bazel/real_inputs.bzl` 的同名常量）必须一起改，两文件里的 `GODOT_VERSION`
与 `GODOT_SHA512` 保持逐字一致：

1. 取新版本的校验值。把 `<版本>` 换成目标版本号，输出是官方清单里对应的那一行：

   ```bash
   curl -sL https://github.com/godotengine/godot/releases/download/<版本>-stable/SHA512-SUMS.txt \
     | grep ' Godot_v<版本>-stable_linux.x86_64.zip'
   ```

   官方只发布 `SHA512-SUMS.txt`，所以钉的是 sha512。以 4.6.2 为例，取回的值与
   工作流里钉的 `GODOT_SHA512` 逐字相同（2026-12-11 实测）。
2. 把校验值逐字抄进两处文件的 `GODOT_SHA512`，同时把两处文件的 `GODOT_VERSION`
   改成新版本号（Bazel 侧 `integrity` 由 `godot_integrity` 从新 `GODOT_SHA512`
   自动生成 `sha512-...` SRI 值，无需手算）。完整校验值不抄进文档。
3. 原生 CI 缓存 key 随版本与校验值变化，下一轮走缓存未命中路径；Bazel 侧引擎输入
   文件摘要变化使全部真机目标 action key 改变而重跑。工作流有改动的 PR 合并之前，
   把触发命令里的 `master` 换成分支名，跑的才是新版本；看日志里是否出现上面
   缓存未命中路径的那几行。

已知边界：

- 预检只接受 `4.6.x`（`tests/ci/ci_preflight.sh`）。升到 4.6 之外的版本，预检会
  具名拒绝，要同时改预检的版本判定。
- 键里只带 `runner.os`。缓存的二进制依赖 runner 镜像的 glibc，GitHub 升级镜像后
  如果加载失败，把镜像也加进键并作废旧键。
- CI 的 Godot 不替代本机的安装。两边用同一版本、同一校验值对账，避免 CI 绿而
  本机行为不同的版本漂移。

## Bazel 真机车道与 GUT 钉值

Bazel 真机车道（`.github/workflows/ci-bazel.yml` 的 `Real-Godot tests (affected)` job 与
`ci-bazel-prewarm.yml`）不装 Godot、不走 pip：引擎与 GUT 作为官方仓库规则输入由 Bazel
原生下载、校验并进缓存，步骤见 [testing-bazel.md](testing-bazel.md)。

- **CI 触发与必需门**：`Real-Godot tests (affected)` 与 `Fast pytest (affected)` 是
  ruleset `25349180` 的两条必需检查；`ci-bazel.yml` 对所有目标 master 的非 Draft PR
  生效（`types` 四值含 `ready_for_review`），Draft PR 跳过 job；`ci-bazel-prewarm.yml`
  只由定时与手动触发、预热 master 作用域三窄缓存供 PR 读取；JUnit `test.xml` 随
  `bazel-junit-<job>` 工件上传。正式全量真机验收与每天两次定时巡检仍为
  `ci-realmachine.yml` 调 `isolation_runner standalone`（每用例一进程）；
  Bazel 真机目标是每目标文件一个 pytest 进程，作选测必需门与本地日常。
- **引擎**：`bazel/real_inputs.bzl` 的 `http_archive(name = "godot_engine")` 用官方
  `Godot_v<版本>-stable_linux.x86_64.zip` 地址与 `integrity`（由 `godot_integrity` 把 `GODOT_SHA512`
  转为 SRI `sha512-<base64>`）拉取；`GODOT_VERSION`/`GODOT_SHA512` 与 `ci-realmachine.yml` 的
  对应值逐字一致（当前均为 4.6.2，完整校验值不写入文档）。升级引擎须同步改 `bazel/real_inputs.bzl`
  与 `ci-realmachine.yml` 两个文件里的 `GODOT_VERSION` 和 `GODOT_SHA512`，步骤见上文「升级 Godot 版本」。
- **GUT 钉值单点**：唯一常量是 `bazel/real_inputs.bzl` 的 `GUT_KOL_COMMIT`（40 位 KOL
  commit SHA），仓内 `grep -rnIF` 只出现这一处（文档只写常量名，不写完整钉值）。
  `git_repository(name = "gut", remote = "https://github.com/Popkit-Games/KingOfLikes-Godot.git",
  commit = GUT_KOL_COMMIT, init_submodules = False, sparse_checkout_patterns = ["addons/gut/"],
  build_file_content = …)` 只稀疏检出 `addons/gut/` 子树（不下载整仓、不含 `.git`），
  暴露 `@gut//:gut`（`glob(["addons/gut/**"])`）与 `@gut//:gut_cmdln` 两个 filegroup；
  不用 `strip_prefix`，不把 KOL 私有内容写入仓库下载缓存。
- **锁文件卫生**：module extension `//bazel:real_inputs.bzl%real_inputs` 返回
  `module_ctx.extension_metadata(reproducible = True)`，因此 `MODULE.bazel.lock` 不记录
  该扩展或 GUT 钉值（预检实测 lock 中 `real_inputs`/`KingOfLikes` 命中 0）；CI 缓存只
  保留三条窄 `actions/cache` 路径（Bazel 本体、`~/.cache/bazel/*/cache/repos`、磁盘缓存）。
- **GUT 升级步骤**：升级只改 `GUT_KOL_COMMIT` 这一处常量——把它改为 KOL 仓目标 commit
  （确认其 `addons/gut` 树与当前不同且可正常跑绿），直接跑
  `bazel test --test_tag_filters=real_godot //... --local_test_jobs=4` 确认全部真机目标
  重跑（无需改 BUILD；首轮因 GUT 输入摘要改变全部失配重跑，或加 `--nocache_test_results`
  强制真跑使 `(cached)=0`）并全绿；不要选缺少 `.gdignore` 或 `addons/gut` 布局不完整的提交
  （预检实测缺 `.gdignore` 会让重复副本被引擎导入导致 8 个真机目标红/超时）。同名常量
  仍是仓内唯一钉值出现处，文档与 workflow 不写完整 SHA。
