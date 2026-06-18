import pytest

from hexpi_car_dealership.followups_db import FollowupStore


@pytest.fixture()
def store(tmp_path):
    s = FollowupStore(str(tmp_path / "test.db"))
    s.open()
    yield s
    s.close()
