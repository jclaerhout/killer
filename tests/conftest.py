import pytest

import engine


@pytest.fixture
def conn(tmp_path):
    connection = engine.connect(tmp_path / "test.db")
    engine.init_db(connection)
    yield connection
    connection.close()
