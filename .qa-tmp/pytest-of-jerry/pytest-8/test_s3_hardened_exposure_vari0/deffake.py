import pytest


@pytest.fixture(scope="module")
def forms_template():
    return {'fake': True}
