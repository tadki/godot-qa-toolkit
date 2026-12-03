import os
import pytest

pytestmark = pytest.mark.real_godot


def test_v_annassign():
    env: dict = os.environ
    assert env


def test_v_tuple():
    env, other = os.environ, {}
    assert env and other is not None


def test_v_walrus():
    if (env := os.environ):
        assert env


def test_single_key_ok():
    assert os.environ.get('PATH')
