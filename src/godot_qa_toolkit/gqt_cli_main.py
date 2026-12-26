"""py_binary 入口 shim：`gqt` 控制台脚本等价（供 import/complexity 门）。"""

import sys

from godot_qa_toolkit.cli import main

sys.exit(main())
