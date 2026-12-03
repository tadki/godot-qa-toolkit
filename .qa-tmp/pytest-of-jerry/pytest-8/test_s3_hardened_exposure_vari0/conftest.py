import pytest


@pytest.fixture(autouse=True, scope='module')
def rogue_autouse():
    return {}
