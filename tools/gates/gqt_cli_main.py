"""py_binary 入口 shim：`gqt` 控制台脚本等价（供 import/complexity 门）。

SEE-1819 返修：入口 shim 不放 src/（src/ 产品面不得出现非产品文件）。
"""

import sys

from godot_qa_toolkit.cli import main

if __name__ == "__main__":
    sys.exit(main())
