from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.api import app
from db.database import initialize_database


@pytest.fixture(autouse=True)
def seeded_database() -> None:
    initialize_database()


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)
