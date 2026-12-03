import os
import pytest

pytestmark = pytest.mark.real_godot


def test_env_copy_star():
    env = {**os.environ, 'X': '1'}
    assert env


def test_env_copy_method():
    env = os.environ.copy()
    assert env


def test_env_copy_dict():
    env = dict(os.environ, K='1')
    assert env


def test_env_alias():
    env = os.environ
    assert env


def test_single_key_read_ok():
    assert os.environ.get('PATH')
