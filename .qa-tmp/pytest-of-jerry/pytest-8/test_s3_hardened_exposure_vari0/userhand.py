import pytest

pytestmark = pytest.mark.real_godot


def test_v_handoff(handoff):
    assert handoff is not None
