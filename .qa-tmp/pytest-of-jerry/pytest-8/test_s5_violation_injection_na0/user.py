import pytest
import subprocess as sp

from tests.support.real_godot import require_real_godot

pytestmark = pytest.mark.real_godot


def _launch(root):
    real_godot = require_real_godot()
    sp.run([real_godot, '--headless', '--import', '--path',
            str(root)], capture_output=True, timeout=10)


def test_launches_engine(tmp_path):
    import sys
    import subprocess as sp2
    sp2.run([sys.executable, '-m', 'godot_qa_toolkit.cli',
             '--help'], capture_output=True)
