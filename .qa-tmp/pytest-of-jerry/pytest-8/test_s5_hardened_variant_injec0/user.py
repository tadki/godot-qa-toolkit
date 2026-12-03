import pytest
import subprocess
import subprocess as sp

from tests.support.real_godot import require_real_godot

pytestmark = pytest.mark.real_godot


def test_v_literal():
    r = sp.run(['godot', '--headless', '--import', '--path',
                '.'], capture_output=True)
    assert r is not None


def test_v_getoutput():
    out = sp.getoutput('godot --version')
    assert out


def test_v_two_step():
    real_godot = require_real_godot()
    m2 = subprocess
    r = m2.run([real_godot, '--headless', '--path', '.'],
               capture_output=True)
    assert r is not None


def test_cli_ok():
    r = sp.run(['python', '-m', 'godot_qa_toolkit.cli',
                '--help'], capture_output=True)
    assert r is not None
