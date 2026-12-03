import os
import pytest

from tests.support.real_godot import require_real_godot


def test_unmarked_fast_lane():
    env = {**os.environ}
    assert env
