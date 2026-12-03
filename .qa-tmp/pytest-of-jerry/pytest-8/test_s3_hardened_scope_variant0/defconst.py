import pytest

SHARED_SCOPE = 'module'


@pytest.fixture(scope=SHARED_SCOPE)
def rogue_const():
    return {}
