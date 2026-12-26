"""槽化执行根取证单源（SEE-1810 DEF-4 保真度修复共用）：D12 槽化后
引擎腿按 `--path <槽根>` 拉起，执行时源树保持原文——假引擎与真实引擎
同形解析执行根（插桩文本与钩子只在执行根内），缺省回落构造根
（无 `--path` 的非槽形态调用）。与 test_canonical_increment_see1581 /
test_see1610_prod_removed_increment 两处既有夹具的修法同类。"""


from __future__ import annotations

import re
from pathlib import Path


def exec_root_of(cmd: str, fallback: Path) -> Path:
    """从 GUT argv 解析执行根（`--path <dir>`）；无 `--path` 回落
    fallback（构造根）。"""
    m = re.search(r"--path (\S+)", cmd)
    return Path(m.group(1)) if m else fallback
