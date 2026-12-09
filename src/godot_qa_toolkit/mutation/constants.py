"""SEE-1717 T-2（零行为迁移）：mutation 域中性常量。

`DEFAULT_TIMEOUT_S` 自 `runner.py` 迁入——runner↔merging 存在模块级环
（executor → merging、runner → executor），merging 此前只能靠模块尾部
惰性导入规避。常量入本模块（不依赖 mutation 域任何模块）后，两边都在
顶部正常导入，尾部导入及其对加载顺序的依赖退役。值不变（600）。
"""

from __future__ import annotations

DEFAULT_TIMEOUT_S = 600
