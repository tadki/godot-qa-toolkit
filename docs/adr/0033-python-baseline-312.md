# ADR-0033：Python 基线收敛为 3.12

- **状态**：Accepted
- **日期**：2026-12-26（Owner 裁决，北京时间 10:18、10:54）
- **关联**：SEE-1816（《大计划》v1.3）、SEE-1818（矩阵先收敛 3.12）、SEE-1821（阶段 3 落地），PR #147；CI 门禁与工具链现状见 [testing-bazel.md](../engineering/testing-bazel.md)、[testing-ci-gate.md](../engineering/testing-ci-gate.md)，版本钉见 `pyproject.toml`

## 背景

仓库早期跑 Python 3.10 / 3.11 / 3.12 三版本门禁，起因是 v0.4.3 混入仅 Python 3.12 支持的写法，在 3.11 导入即崩并漏进发布，于是加多版本兼容门禁与 3.10 专扫测试。但多版本矩阵带来三处实测代价：

- **依赖面随 Python 版本漂移**：同一 CI run 里 3.10 lane 实装 `gdtoolkit==4.5.0`、`regex==2026.9.29`（`gdtoolkit==4.8.0` 要求 `>=3.11`，在 3.10 无解），3.11 / 3.12 lane 实装 `gdtoolkit==4.8.0`、`regex==2026.12.23`；三条 lane 跑的不是同一组依赖版本，且机器时间约为三倍（当时实测最慢 3.10 检查 8 分 58 秒、3.12 为 5 分 47 秒）。
- **运行环境已可由工具链单点钉死**：Bazel `MODULE.bazel` 的 hermetic Python 工具链与 `pip.parse` 均钉 `python_version = "3.12"`，门禁与预热零 pip、不再依赖 runner 预装哪个 Python。继续锁 3.10 语法反而禁止代码使用 3.12 标准库能力（如标准库 `tomllib`）。
- **命名维度错位**：按 `Python 3.12` 兼容版本给检查 job 命名，没有表达该检查管的是快车道还是真机车道；换基线版本还会迫使 ruleset 必需检查名跟着改。

## 决策

Owner 裁决（2026-12-26 10:18、10:54）：gqt **只支持、只测、只按 Python 3.12 写**，CI 检查按内容/功能域命名而不按 Python 版本命名。

1. **对外声明与工具链统一 3.12**：`pyproject.toml` `requires-python = ">=3.12"`；`MODULE.bazel` 保持 `python.toolchain(python_version = "3.12")` 与 `pip.parse(python_version = "3.12")` 单版本 hermetic 工具链。生产与测试代码统一按 Python 3.12 语法与标准库编写。包版本 `version = "0.4.5"` 与发布 tag 对齐规则不因本次基线切换改变。
2. **退役 3.10 兼容专扫与按版本安装钉扎**：删除专扫 3.10 兼容写法的 `test_test_tree_imports_stay_py310_compatible` 与 `tests/unit/test_py310_compat_src_scan_see1659.py`；随旧 `ci-pytest.yml` 删除安装步骤的版本钉扎（`matrix.python-version`、`Setup Python ${{ matrix.python-version }}`、按矩阵版本 `pip install -e '.[test]'`）及 `Fast pytest (unit + BDD, Python …)` 版本命名 job。`requires-python` 与工具链钉值由契约测试 `test_requires_python_312`、`test_module_bazel_python_toolchain_is_312_only` 钉住。
3. **CI 检查按内容命名**：必需检查命名为 `Fast pytest (affected)` 与 `Real-Godot tests (affected)`，原生对照 job 显示名为 `Native full pytest (control)`；新检查名与 job 显示名只表达测试内容/车道，不带 Python 版本号。
4. **跨仓消费边界（dev-forge）**：dev-forge 与 gqt 无代码层耦合，本决策不改动 dev-forge 仓库。当前 dev-forge CI（`dev-forge/.github/workflows/ci.yml`）用 `actions/setup-python` 钉 `python-version: "3.11"`，`pip install` 钉 tag 安装 `v0.4.5` 旧版 gqt，因此本次 `requires-python` 升到 `>=3.12` 不影响其现有钉版安装；但 **gqt 下一次按 `>=3.12` 基线发版后，dev-forge 若要升级消费新版 gqt，必须先把其安装 gqt 的 CI Python 升到 3.12**。KOL 仓 CI 安装 gqt 已是 Python 3.12，不受此约束。该前置条件在父 issue SEE-1816 记录知会，不列兼容性测试行、不建跨仓改动单。

## 备选方案与否决理由

- **继续保留 3.10 / 3.11 / 3.12 多版本矩阵**：否决（Owner 2026-12-26 10:18、10:54）。Bazel 已把 Python 工具链统一钉在 3.12，跨版本兼容不再是发布目标；多版本反而带来依赖解析差异、三倍安装与运行开销。
- **保留 py310 兼容专扫测试「以防回退」**：否决。它与 `requires-python = ">=3.12"` 直接冲突，会把标准库 `tomllib` 等 3.12 能力挡在门外；Owner 明确「我们所有的 Python 代码就按 Python 3.12 来」。
- **CI job 继续带 `Python 3.12` 后缀以便一眼看出解释器版本**：否决（Owner 2026-12-26 10:54）。job 名应对齐其管理的测试内容（快车道/真机），版本已由 `MODULE.bazel` 与 `pyproject.toml` 单源声明；把版本写进必需检查名会把未来基线调整变成 ruleset 变更。
- **本阶段顺手把 dev-forge CI 改成 3.12 或加跨仓兼容测试行**：否决（Owner 2026-12-26 10:18：两项目耦合不深，「只管我们 GQT 库」）。dev-forge 当前安装的是钉 tag 的 `v0.4.5` 旧包，不会被新 `requires-python` 影响；只需在它未来升级 gqt 前满足 Python 3.12 前置。

## 后果与代价

- **收益**：依赖锁、hermetic 工具链与运行代码只用一套 Python 3.12 面，消除跨版本依赖漂移；代码可直接用 3.12 语法与标准库；退役 py310 专扫与多版本安装矩阵降低维护与 CI 成本；检查名稳定表达测试内容，后续换 Python 补丁/次版本不再改检查名。
- **代价与约束**：
  - 低于 3.12 的环境不能再 `pip install` 新基线之后的 gqt（pip 会按 `Requires-Python: >=3.12` 拒绝安装）。外部消费方升级新版 gqt 前必须先自备 Python 3.12+，其中 dev-forge CI 当前仍为 3.11，发版知会与升级顺序约束见上文决策第 4 点。
  - 本地原生 `python3 -m pytest` 与 `bash scripts/install.sh` 也要求宿主 `python3` 为 3.12+（3.12 以下宿主只能借 Bazel hermetic 3.12 跑测试）。
  - 包版本仍钉 `0.4.5`（`test_see1726_version.py` 保留 `0.4.5` 一致性断言），版本号随正式发布 tag 单独升级，不借 Python 基线切换顺带改版本号。
