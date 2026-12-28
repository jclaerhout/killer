import pytest

import config as configuration
import engine
from app import create_app
from helpers import MISSIONS, Party


@pytest.fixture
def conn(tmp_path):
    connection = engine.connect(tmp_path / "test.db")
    engine.init_db(connection)
    yield connection
    connection.close()


@pytest.fixture
def config(tmp_path):
    """Une installation complète et jetable, sans rapport avec data/ ni missions.txt."""
    missions = tmp_path / "missions.txt"
    missions.write_text("\n".join(MISSIONS), encoding="utf-8")
    return configuration.Config(
        admin_pin="4321",
        port=8000,
        forced_url="http://killer.test:8000",
        data_dir=tmp_path / "data",
        missions_file=missions,
        wifi_password="motdepasse-wifi",
    )


@pytest.fixture
def app(config):
    return create_app(config)


@pytest.fixture
def party(app):
    party = Party(app)
    yield party
    party.conn.close()
