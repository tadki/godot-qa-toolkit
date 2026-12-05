# Godot 二进制缓存方案设计（SEE-1292 ②b 产出，供 ②c 在 KOL / godot-mcp 落地同一方案）

> 依据 Owner 07:59Z 指令：「严格意义上 kol、qa toolkit、godot mcp 三个库都要想一想 ci 的缓存需要哪些」。本文是设计文档；qa-toolkit 本库的必需检查只需 pip 缓存（`.github/workflows/ci-pytest.yml`），真机 CI 门（`.github/workflows/ci-realmachine.yml`，SEE-1695 起）另按下文 §2 缓存 Godot 二进制；同一方案在 KOL 的 ci-gut-tests.yml 与 godot-mcp 的 headless Godot 层落地（②c / ②a 后续）。

> 2026-12-05 更正与补记（SEE-1695）：§2 模板 `mv` 的源路径漏了 `godot/` 一级（zip 解压进 `/tmp/godot/`），按本库真机 CI 门首轮实跑（run 47303289630）更正。本库的 `.github/workflows/ci-realmachine.yml`（不拦截 PR）自 SEE-1695 起沿用 §2 模板装 Godot，跑法见 [`testing.md`](testing.md)。

> 2026-12-05 补记（SEE-1702 §SPEC-035）：§2 模板加了「下载先校验再安装」一步，缓存 key 带上校验值；校验安装脚本是 `tests/ci/install_godot.sh`，本库真机 CI 门的三个安装段共用。缓存未命中、命中与校验值不对三条路径都在 CI 上实跑过，日志行见 [`testing.md`](testing.md)「真机 CI 门」一节。

## 1. 现状问题

KOL `ci-gut-tests.yml` 当前每次 run 用 `wget` 下载 Godot 4.6.2（~50MB zip）→ unzip → /usr/local/bin。实测该 run 总耗时 ~39s，下载安装段约占 8-15s 且受 GitHub release CDN 波动影响。godot-mcp 的 `launch/tests/hooks/see1273/test_see1273_t1_import.sh` 类 editor 可用测试需要 Godot 二进制，尚无 CI 层缓存方案。

## 2. 方案：actions/cache 缓存已解压二进制，下载先校验再安装

```yaml
env:
  GODOT_VERSION: '4.6.2'
  # 取自 Godot 官方 SHA512-SUMS.txt 里 Godot_v4.6.2-stable_linux.x86_64.zip 的条目
  GODOT_SHA512: 'b6e4d5a716085e9649905be2afe77f723f97853544fb33392ce3d32594c730a95d9eb4d1042ed51508904c9e1d996bd36b7c7a2bf4f93f5b1885e98d81b792e7'

- name: Cache Godot binary
  id: godot-cache
  uses: actions/cache@v4
  with:
    path: /usr/local/bin/godot
    key: godot-${{ runner.os }}-${{ env.GODOT_VERSION }}-stable-${{ env.GODOT_SHA512 }}
    # 注意：runner os 版本随 GitHub 镜像升级（ubuntu-22.04 → 24.04），
    # /usr/local/bin 下缓存的 ELF 依赖 glibc——key 里带 runner.os 已足够粗；
    # 若出现加载失败，把 key 升级为含 runner.image 的形式并作废旧 key。

- name: Install Godot (cache miss path, checksum verified)
  if: steps.godot-cache.outputs.cache-hit != 'true'
  run: |
    sh tests/ci/install_godot.sh "$GODOT_VERSION" "$GODOT_SHA512" /usr/local/bin
    godot --version
```

`tests/ci/install_godot.sh <version> <sha512> <install-dir>` 是下载、校验、安装三步的
单一出处：下载官方 zip，`sha512sum -c` 校验，校验不过立即非零退出、不安装，校验
通过才解压安装。目标目录不可写时才用 `sudo`。

设计要点：

1. **版本与校验值都进 key**：`godot-<os>-<version>-stable-<sha512>`。Godot 升版时改
   `GODOT_VERSION` 与 `GODOT_SHA512` 两处，key 自动跟着变；不升 key 会导致拿到旧
   二进制却以为装了新版（缓存的经典陷阱）。校验值一变缓存也失效，换了内容的同版本
   zip 不会经缓存绕过校验。
2. **下载先校验再安装**（SEE-1702 §SPEC-035）：未校验的二进制不进缓存、不进 PATH。
   钉的是 sha512，因为 Godot 官方发布页只提供 `SHA512-SUMS.txt`（`SHA256-SUMS.txt`
   实测 404）。缓存里存的是校验过的产物，命中即复用，不再校验。
3. **缓存对象是解压后的单个 ELF**（/usr/local/bin/godot），不是 zip：省去每次 unzip 的 ~3-5s；单文件也让 cache 体积最小（~130MB 解压后；GitHub Actions cache 单仓上限 10GB，单条无硬限，此体积可忽略）。
4. **cache-hit 时跳过下载**（`if: steps.godot-cache.outputs.cache-hit != 'true'`），但保留一步 `godot --version` 健康检查——缓存条目损坏时 fail fast 而非跑到测试层才炸。
5. **不用 setup-godot 类第三方 action**：减少供应链面；官方 release 直链 + 校验 + cache 已够。

升级 Godot 时取新的校验值，与 `GODOT_VERSION` 对应的那个发布页：

```bash
curl -sL https://github.com/godotengine/godot/releases/download/4.6.2-stable/SHA512-SUMS.txt \
  | grep ' Godot_v4.6.2-stable_linux.x86_64.zip'
```

输出是官方条目，逐字抄进 `GODOT_SHA512`。

落地现状（2026-12-05 实读）：

- **qa-toolkit 本库**：`.github/workflows/ci-realmachine.yml` 用的是上面带校验的形态。
- **KOL `ci-gut-tests.yml`**：仍是不带校验的早期写法，缓存 key 是
  `godot-<os>-4.6.2-stable`，下载后直接解压安装（KOL master `d16a4370`）。要对齐
  本节，需要把校验安装脚本一并带过去。
- **godot-mcp**：headless Godot 层尚未落地。

## 3. 免费额度评估（ubuntu runner 分钟计费）

| 项 | 数值 | 依据 |
|---|---|---|
| 计费 | Linux runner 1×（免费公共仓库无额度限制；私有仓库 2000 分钟/月） | GitHub Actions 计费文档 |
| 每次下载段耗时 | 无缓存 8-15s → 命中缓存 ~2s（restore + version check） | KOL ci-gut-tests run 34665814505 实测 39s 总耗时，下载段占比推算 |
| 月节省 | 假设 KOL ~200 runs/月 × ~10s ≈ 33 分钟 | 量级评估，非精确 |
| 缓存存储 | 单条 ~130MB；GitHub cache 总上限 10GB/仓，7 天未访问自动淘汰 | Actions 缓存文档 |
| Godot 导入缓存（可选进阶） | `.godot/` 目录（class cache 等）也可入缓存（key: godot-import-hash(project文件集)），headless `--import` 段 ~10-20s 可省。注意 `.godot/` 含平台相关二进制缓存，跨 runner 镜像升级可能失效——首期不启用，单独评估后落地 | 实测 t1_import 类步骤 |

结论：方案在免费额度内无压力——Linux runner 分钟单价 1×，节省为纯收益；存储占用可忽略。

## 4. 边界声明：GUI 实机层留 dev box（owner-order §5.1 红线）

- 本方案只覆盖 **headless 可用** 的 Godot 二进制（`--headless` 跑 GUT / `--import`）。
- **GUI 实机测（真实 editor 打开、截图、多 agent lease 冲突、AC-DECPL-009 类全链路回归）不在 CI 环境目标内**：GitHub runner 无显示服务且按 owner-order §5.1，实机验收必须 godot-mcp + 真实 editor 实测，禁止 headless CONDITIONAL PASS —— 该层永久留在 WSL2 dev box，CI 侧以 launch-special.yml 的 env bucket「documented skip」留档可见性（见 godot-mcp 分层先例）。
- CI 的 Godot 缓存不替代 dev box 的 Godot 安装；两套环境须用同一版本、同一校验值对账，避免「CI 绿但 dev box 行为不同」的版本漂移。

## 5. 落地清单（②c 消费）

- [ ] KOL `ci-gut-tests.yml`：Install 段对齐带校验的 §2 模板（现在是早期的不带校验写法；对齐时把校验安装脚本一并带过去）
- [ ] godot-mcp headless Godot 层（t1_import 类毕业进 CI 时）：同一模板 + docs/ci-cache-matrix.md 对账
- [ ] 各自 run 日志附 cache hit 证据行（`Cache restored from key: godot-...`）
