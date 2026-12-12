"""MongoDB connection (PyMongo, sync). Endpoints are plain `def`, so FastAPI runs them in a threadpool."""
from pymongo import ASCENDING, MongoClient
from pymongo.database import Database

from config import settings

_client = None


def get_database() -> Database:
    """FastAPI dependency; tests override it with an in-memory database."""
    global _client
    if _client is None:
        _client = MongoClient(settings.mongodb_uri, serverSelectionTimeoutMS=5000)
    return _client[settings.mongodb_db]


def ensure_indexes(db: Database) -> None:
    db.users.create_index([("email", ASCENDING)], unique=True, name="uniq_email")
