import pytest


@pytest.fixture(scope='module')
def rogue_shared():
    return {}


@pytest.fixture
def handoff(rogue_shared):
    return rogue_shared
