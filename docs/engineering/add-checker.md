# 新增检查器

写给要给 gqt 加一个新检查器的贡献者。现有的检查器是 `gqt measure complexity` 与
`gqt measure arch`，两者写法相同。照本文做，新检查器能输出统一的 JSON 结论，经 CLI
暴露，并且不拖累没有重依赖的环境启动 CLI。

## 三层结构

| 层 | 位置 | 职责 |
|---|---|---|
| collector | `src/godot_qa_toolkit/<tool>/collector.py` | 只读地扫描输入，产出结构化的事实，不做判定 |
| gate | `src/godot_qa_toolkit/<tool>/gate.py` | 把 collector 的事实归并成统一 JSON，做通过与否的判定 |
| cli | `src/godot_qa_toolkit/cli.py` 的处理器函数 | 在函数体内导入 gate，把结果交给 `_emit` 输出 |

1. **collector 不判定。** 只产出事实。解析不了的文件也作为事实交回：两个 collector
   的 `collect_paths` 都返回两样，事实列表与 `unparseable`，后者每项带 `file` 与
   `reason`。
2. **gate 统一形态。** 输出至少含 `tool`、`ok`、`summary`、`failures`；`ok` 为真
   当且仅当没有 violation 且没有 unparseable。不可测按失败算，不静默跳过。`_emit`
   把结果作为一个 JSON 写到 stdout，`ok` 为真退出 0，否则退出 1。公共信封见
   [envelope.md](../contracts/envelope.md)，现有两个检查器的输出见
   [measure-static.md](../contracts/measure-static.md)。
3. **cli 延迟导入。** 检查器依赖 gdtoolkit 这类重依赖，所以处理器在函数体内才
   `from .<tool>.gate import ...`。`cli.py` 的顶层只导入不需要重依赖的包，这样没装
   重依赖的环境（只需要别的子命令的最小 CI runner）也能启动 CLI。
4. **规则 id 是开放集合，只加不减。** 定了名的规则 id 不改名、不删除；消费方过滤
   时要容忍没见过的值。

## 怎么做

以 `complexity` 为范本：`collect_paths` 一个函数收集，`run_gate` 一个函数判定。

1. 新建包 `src/godot_qa_toolkit/<tool>/`，放 `collector.py`（纯收集）与 `gate.py`
   （判定加 JSON）。另一个参照是 `arch/collector.py` 与 `arch/gate.py`。
2. 在 `cli.py` 注册子命令：在它所属域的父命令下 `add_parser("<tool>", ...)`，
   `set_defaults(func=<处理器>)`。处理器在现有的命名是 `cmd_<父命令>_<tool>`，函数
   体内导入 gate，返回 `_emit(...)`。现有的两个都是 `gqt measure` 的叶命令。
3. 写单测：collector 的反例一组，gate 的输出与判定一组。
4. 登记契约：在 `docs/contracts/` 对应域的分册里加一节子命令契约，入口
   `docs/contract.md` 的导航表同步登记。
5. 要在 CI 里把关的，参照 `.github/workflows/ci-pytest.yml` 里的自消费门
   （`gqt measure complexity tests/fixtures/complex.gd --warn 10 --max 15`）。
   加 CI 步骤要改 `.github/`，放进编码轮。

## 通过判据

命令都在仓库根目录执行。下表用现有的 `complexity` 举例；新检查器把 `<tool>` 与
测试文件换成自己的。

| 检查 | 命令 | 通过条件 |
|---|---|---|
| 子命令已注册 | `PYTHONPATH="$PWD/src" python3 -m godot_qa_toolkit.cli measure --help` | 退出码 0，子命令清单里有它 |
| 没有破坏延迟导入 | `grep -nE '^(from\|import) \.<tool>' src/godot_qa_toolkit/cli.py` | 无输出 |
| 输出与退出码合规 | `PYTHONPATH="$PWD/src" python3 -m godot_qa_toolkit.cli measure <tool> <路径>; echo "exit=$?"` | stdout 是一个 JSON 对象，含 `tool`、`ok`、`summary`、`failures`；没有违规与不可解析项时 `exit=0`，有时 `exit=1` |
| 单测通过 | `PYTHONPATH="$PWD/src" python3 -m pytest tests/unit/<测试文件>` | 退出码 0 |
| 全量快车道 | `PYTHONPATH="$PWD/src" python3 -m pytest tests/` | 退出码 0 |

以 `complexity` 实跑「输出与退出码」一项（2026-12-11 实测）：

```bash
# 无违规：summary 里 violations 与 unparseable 都是 0，退出码 0
PYTHONPATH="$PWD/src" python3 -m godot_qa_toolkit.cli measure complexity \
  tests/fixtures/complex.gd --warn 10 --max 15
# 把 --max 降到 5：同一文件出现 1 条 violation，退出码 1
PYTHONPATH="$PWD/src" python3 -m godot_qa_toolkit.cli measure complexity \
  tests/fixtures/complex.gd --warn 10 --max 5
```

## 已知边界

- 本文只适用于「静态扫描加判定」这一种形态的检查器，即现有的 `complexity` 与
  `arch`。
