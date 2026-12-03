import pytest

pytestmark = pytest.mark.real_godot


def test_consumes(rogue_positional):
    assert rogue_positional is not None
