# ADR-0025：普通目录 `--tests` 的选面可枚举，与显式脚本清单同摘要，击杀可沿用

- **状态**：Accepted（Owner 2026-12-17 裁决 D-003「一起做」；口径由 Leader 2026-12-17 定稿并派单实现）
- **日期**：2026-12-19
- **关联**：SEE-1754 §SPEC-018 与 §SPEC-030 的 H1；补充 [ADR-0021](0021-differential-reuse-convergence-and-equivalence-ledger.md) 的 D3；字段见 [mutation-selection.md](../contracts/mutation-selection.md)「普通目录 `--tests` 的枚举选面」条

## 背景

差分复用要求击杀测试在该位点本次的选面里，才沿用已杀结论（ADR-0021 的 D3）。选面拿不到时按不在处理：`--tests` 指向普通目录时，gqt 枚举不出目录里有哪些测试脚本，该文件所有带证书的已杀位点一律以 `killer_not_selected` 重跑，只在 stderr 给一次性说明。这是 SEE-1756 记录在案的已知限制，留待 Owner 定；KOL 的 `res://tests/unit/` 就是这种面。Owner 2026-12-17 裁决一起做。

实现之后 Code Review 在 KOL 上对账，发现首版有漏：枚举把 `--tests` 目录当成配置根去读 `.gutconfig.json`，根配置的 `include_subdirs`、自定义 `prefix` 与 `tests.exclude` 全部落空，`res://tests/unit/` 漏掉 217 个脚本。

## 决策

- **普通目录按 GUT 的收集语义枚举**：`res://` 普通目录被枚举成排序稳定的脚本清单，规则与 GUT 同源——读项目根 `.gutconfig.json` 的 `include_subdirs` 与 `prefix`（缺省 `test_`），再排除 `.gqt-scope.json` 里 `tests.exclude` 列出的目录，只收文件名带前缀的 `.gd`。
- **与显式清单同摘要**：测试面摘要按枚举出的清单算，目录形态与含同一批脚本的显式 `.gd` 清单得到同一个摘要。证书有效且击杀测试在目录内的已杀位点可以沿用，目录跑完、显式清单重跑的反向同样成立；dry-run 预估与实跑同一判定。
- **枚举不出就保守重跑**：`.gd` 单脚本、选择目录、不存在的路径不枚举，选面按未知处理，已杀位点照旧以 `killer_not_selected` 重跑并 stderr 一次性披露。空目录枚举为空清单，摘要回退目录 glob 键，已杀位点保守重跑。
- **不放宽证书校验**：沿用仍要过证书门与测试面摘要比较，只是多了能拿到选面的调用形态。

## 备选方案与否决理由

- **维持已知限制**：否决。Owner 裁决一起做；目录形态拿不到复用，与「每一项复用都必须实际起作用」的原则相悖。
- **要求调用方改传显式脚本清单**：否决。把工具内部的枚举责任转嫁给使用者，脚本增减后清单还会过期。
- **另写一套目录收集规则**：否决。规则一旦与 GUT 漂移，枚举出的选面就不是真正会跑的测试；首版正是因为读配置的根不对而漏了 217 个脚本。

## 后果与代价

- **收益**：目录形态的调用也能沿用已杀结论；目录与显式清单两种写法可以互换而不丢复用。
- **代价与约束**：枚举依赖项目根的 `.gutconfig.json` 与 `.gqt-scope.json`，读不到时按缺省前缀、不递归处理。测试脚本增减后清单随之变化，摘要也变，依赖摘要的沿用按既有规则重跑。
- **核对**：零引擎对账脚本 `tests/integration/check_see1754_kol_reconcile.py` 在 KOL（`8ad2352a`）的隔离副本上实跑（2026-12-19）：`res://tests/unit/` 的产品枚举与独立按 GUT 语义的重枚举都是 223 个脚本，missing 与 extra 均为 0，目录与显式完整清单同摘要，退出码 0。
- **钉与文档**：`tests/unit/test_see1754_tests_directory_reuse.py`；现行口径写在 [mutation-selection.md](../contracts/mutation-selection.md)，判定位置见 [mutation-pipeline.md](../architecture/mutation-pipeline.md) §9.1。
