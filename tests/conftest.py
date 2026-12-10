import pytest

from bankguard.core import db


@pytest.fixture
def conn(tmp_path):
    connection = db.connect(tmp_path / "bankguard.db")
    yield connection
    connection.close()
