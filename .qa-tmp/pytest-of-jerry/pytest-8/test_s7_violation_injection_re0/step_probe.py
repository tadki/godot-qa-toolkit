import os
import pytest
from pytest_bdd import given

pytestmark = pytest.mark.real_godot


@given('a step that builds env')
def a_step():
    return {**os.environ}
