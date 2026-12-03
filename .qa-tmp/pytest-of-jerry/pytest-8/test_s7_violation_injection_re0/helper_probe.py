import os
import pytest

from tests.support.real_godot import require_real_godot

pytestmark = pytest.mark.real_godot


def _env_helper():
    return dict(os.environ)


@pytest.fixture
def a_fixture():
    return os.environ.copy()


def test_uses_helper():
    assert _env_helper() and a_fixture
