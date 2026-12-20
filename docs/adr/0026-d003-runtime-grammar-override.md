# ADR-0026：D-003 运行时语法覆盖层（gdtoolkit 字符串键 Lua 字典）

- **状态**：Accepted（Owner 2026-12-20 裁决「按你们的决策处理」，按默认方案实施）
- **日期**：2026-12-20
- **关联**：SEE-1769 D-003（来源 SEE-1766 F1）§SPEC-003、§SPEC-015，PR #131；解析面与消毒面见 [measure-static.md](../contracts/measure-static.md)，模块挂载见 [module-map.md](../architecture/module-map.md)

## 背景

GUT 官方插件等真实 Godot 4 项目使用字符串键的 Lua 风格字典
（`{"test_entry" = test_entry, ...}`），引擎（4.6.x）接受该语法。
gdtoolkit 的 `gdscript.lark`（4.5.0 至 4.8.0 均如此）里
`eq_dict_element: NAME "=" type_cast` 只接受裸标识符作键，因此 gqt 的
complexity / parity / risk / arch 对这些文件全部 `convert_error`
（KOL 全树修前 862 个 `.gd` 有 5 个失败）。根因有两处：

1. **依赖语法缺口**：上游语法规则过窄（升级依赖解决不了，4.8.0 未修）；
2. **消毒器口径窄**：本仓消毒器（WP1a）只消毒 `def`，`var from` 等其它
   Python 关键字标识符的转换产物仍是非法 Python。

## 决策

在仓内做**运行时语法覆盖层**（`godot_qa_toolkit/grammar_override.py`），
同时放宽消毒器（方案 B）。不改依赖来源、不改 site-packages、不做源级
归一化、不换解析链、不写回上游文件。

- **挂点（Harti 方案丁）**：`godot_qa_toolkit/__init__.py` 幂等挂
  `Parser._get_parser` 类级 wrap——任何 gqt 模块被导入都先跑包 init，
  CLI / 库直调 / pytest 直调 / fork 继承 / spawn 重新执行包 init 全部
  装上，新模块按构造绕不过；gdtoolkit 缺席即跳过（最小 CI 契约不变）。
- **注入面（Harti）**：仅 `gdscript.lark` 注入扩写规则
  `eq_dict_element: (NAME | string | rstring) "=" type_cast`（与真实
  引擎 4.6.2 的合法面一致）；`comments.lark` 直通上游原方法。
- **构建时机（Archi）**：安装时不读语法、不构建；首次解析时读安装版
  语法文本、断言被钉住的锚点规则恰好出现一次、替换、补丁文本原子写入
  gqt 自有命名空间（内容哈希命名，tmp + os.replace）、
  `Lark.open(..., cache=False)` 复刻上游全部构建选项——不落 pickle，
  上游缓存零污染。上游 4.5.0 的 `_get_parser` 签名无法传 `cache=False`，
  构建选项按其实现逐项复刻（`parser="lalr"`、`start="start"`、
  `postlex=GDScriptIndenter()`、`propagate_positions=add_metadata`、
  `maybe_placeholders=False`、`regex=True`）。
- **半补丁窗口（乙 + Archi）**：安装时若单例已实体化
  `_parser` / `_parser_with_metadata`（上游语法构建的旧对象）则删除重建
  （`CachedProperty` 落在实例 `__dict__`）；测试另有显式
  `reset_materialized_parsers()` 入口。顺序无关：先用上游语法解析得失败
  → 导入消费模块 → 再解析得 ok，且解析器对象不是同一个。
- **漂移即失败（Archi）**：锚点规则缺失/重复 → 具名
  `GrammarDriftError`（含 gdtoolkit 版本与期望规则）；CLI 边界
  （`cli.main`）转单 JSON 信封（`summary.error == failures[0].reason`），
  库直调保持具名上抛——不静默放行、不静默跳过。
- **消毒器（方案 B，三人一致）**：从「只认 `def` 的 follower 规则」放宽
  为按位置判定的全部 Python 关键字——下一个有效 token 是 `=`（赋值
  目标），或前一个有效 token 是 `def` / `class` / `for`（函数名 / 类
  声明名 / 循环变量）；真关键字使用位置不命中任一形态，原样保留。沿用
  token 级行内改名与避让，行结构不变；改名报告（含角色）供 risk 消费。
- **risk 车道收窄（Archi 提出、Refacty 收回退役主张、Harti 同意）**：
  `sanitized_ir_projection` 收窄为「被改名的是函数名或类声明名」；
  局部变量改名不影响资格。依据：risk 的 registry 与插桩走原始 AST，
  消毒器不参与出分；只有函数/类名改名才会让 radon 名与 registry 名
  对不上。parity 的 `missing_in_radon` 例子相应扩大为任何被改名的
  可调用名（配对语义不变）。

## 备选方案与否决理由

- **源级归一化**：词法安全做不到，AST 位置与原源码脱节，mutation 的
  span 替换与 coverage 插桩要跟着改，且 `var from` 在源上无法安全改名。
- **换解析链**：等于重写转换器与读数基线，属架构重构。
- **只等上游**：4.8.0 未修、无 ETA，KOL 常红的门落空。
- **导入切换式挂点（乙/丙）**：新模块直导或动态导入可绕过；导入期读
  语法会把漂移抛成裸 traceback。

## 后果与代价

- **收益**：引擎合法的字符串键 Lua 字典与 Python 关键字标识符不再让
  整个文件被判 `convert_error`；原本可测文件的 (file, name, line, cc)
  逐文件零差异。
- **代价：首次解析现场构建语法**。不落 pickle，每个进程对每种解析模式
  （带 / 不带 `gather_metadata`）在首次使用时各构建一次。本机实测
  （2026-12-20，Python 3.12、gdtoolkit 4.5.0、lark 1.2.2，16 核 WSL、
  load 约 4～5.5，5 个独立进程）：带 metadata 的首次解析 1.46～1.57 秒，
  不带的 1.37～1.53 秒，同进程第二次解析约 0.002 秒。对照上游语法：从
  自己的 pickle 缓存加载约 0.2 秒，冷缓存首次构建约 1.6 秒。稳定状态下
  每个进程因此多付约 1.3 秒，两种解析模式都用到时约 2.6 秒；重命令上
  可以忽略，小项目的静态命令会明显变慢。若之后 profile 显示值得缓存，
  再按同样命名空间补缓存。
- **读数变化**：risk 的 `sanitized_ir_projection` 车道收窄后，KOL 全树的
  negatives 从 316 降到 283（编码侧实测，见 SEE-1769 的实现交付）：33 个
  文件变为可评分（31 个原在 `sanitized_ir_projection`，2 个
  `error_tracker.gd` 原为 `convert_error`）；另有 3 个文件在
  `convert_error` 摘掉后露出既有车道——`GutBottomPanel.gd` 两份归
  `unowned_property_accessor`，`test_see868_*.gd` 归 `lambda_decision_gap`
  （QA 对这三个代表文件的抽查一致）。
- **上游既有的多收面（不修）**：上游语法本就接受、真实引擎拒绝的形态是
  「GDScript 保留字作等号字典键」。实测（2026-12-20，gdtoolkit 4.5.0 原
  语法；引擎 4.6.2 `--headless --check-only -s`）：抽查 30 个保留字，解析器
  接受 27 个（`true`、`false`、`null`、`self`、`void`、`super`、`if`、
  `class`、`pass` 等），只有 `func`、`not`、`await` 被拒；引擎对其中抽查的
  11 个全部拒绝。覆盖层不改变这一行为；`&"a"` StringName 键、数字键、
  表达式键与两种风格混排按引擎同款拒绝（具名 `convert_error`，见
  `tests/fixtures/see1769/gut/negative_*.gd`）。
- **维护成本与退出条件**：锚点断言期间每次升级 gdtoolkit 都要复验——上游
  改了规则形状，覆盖层会以 `GrammarDriftError` 失败一次，需要跟进补丁。
  上游侧的同面修复已提 PR（`Scony/godot-gdscript-toolkit#444`）。上游合入
  同面规则（`eq_dict_element` 接受 `string | rstring`）的版本发布后，锚点
  断言在该版本上的失败计数为 0，可按以下顺序退役：(1) 删除
  `grammar_override.py` 与 `__init__.py` 的安装调用；(2) 把
  `_build_patched_parser` 相关测试改为 no-op 断言或删除；(3) 退役按决策
  记录规范另记一篇 ADR，本篇只改「状态」一行。
- **风险**：包装第三方私有入口 `_get_parser`——由锚点断言、漂移即失败与
  上面的退出条件兜住。
