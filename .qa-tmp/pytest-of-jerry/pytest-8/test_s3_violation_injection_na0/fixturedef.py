import pytest


@pytest.fixture(scope='module')
def rogue_module_fixture():
    return 1
