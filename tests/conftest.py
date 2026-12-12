import os
import sys
from pathlib import Path

os.environ["APP_ENV"] = "test"
os.environ["JWT_SECRET"] = "test-secret-" + "x" * 40
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import mongomock
import pytest
from fastapi.testclient import TestClient

import db
import main

CREDS = {"email": "Lead@Example.com", "password": "correct-horse-battery", "company": "Acme"}


@pytest.fixture
def mongo_db():
    database = mongomock.MongoClient()["smartswap_test"]
    db.ensure_indexes(database)
    return database


@pytest.fixture
def client(mongo_db):
    main.app.dependency_overrides[db.get_database] = lambda: mongo_db
    yield TestClient(main.app)
    main.app.dependency_overrides.clear()


@pytest.fixture
def auth_client(client):
    r = client.post("/api/auth/register", json=CREDS)
    assert r.status_code == 201
    return client


@pytest.fixture(scope="session")
def eng():
    from engine import SmartSwapEngine
    return SmartSwapEngine()
