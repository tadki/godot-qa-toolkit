import pytest

pytestmark = pytest.mark.real_godot


def test_v_fake(forms_template):
    assert forms_template is not None
