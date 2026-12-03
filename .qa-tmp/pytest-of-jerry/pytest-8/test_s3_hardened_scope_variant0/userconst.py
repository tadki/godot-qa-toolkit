import pytest

pytestmark = pytest.mark.real_godot


def test_consumes(rogue_const):
    assert rogue_const is not None
