import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv
from fastapi import HTTPException, Request, Response
from pymongo import ASCENDING, DESCENDING, MongoClient

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env", override=True)

MONGODB_URI = os.getenv("MONGODB_URI", "mongodb://127.0.0.1:27017").strip()
MONGODB_DB = os.getenv("MONGODB_DB", "smartswap").strip()

SESSION_SECRET = os.getenv("SESSION_SECRET", "change-me-in-production-smartswap-secret-key").encode("utf-8")
COOKIE_NAME = "smartswap_session"
SESSION_TTL_SECONDS = 60 * 60 * 24 * 7  # 7 days

_client: Optional[MongoClient] = None


def get_users_collection():
    global _client
    if _client is None:
        _client = MongoClient(MONGODB_URI, serverSelectionTimeoutMS=5000)
    return _client[MONGODB_DB]["users"]


def init_auth_db() -> None:
    users = get_users_collection()
    users.create_index([("email", ASCENDING)], unique=True)


def get_user_by_email(email: str) -> Optional[dict]:
    return get_users_collection().find_one({"email": email})


def create_user(email: str, organization: str, password_hash: str) -> None:
    get_users_collection().insert_one(
        {
            "email": email,
            "organization": organization,
            "password_hash": password_hash,
            "created_at": time.time(),
        }
    )


def list_all_users() -> list[dict]:
    cursor = get_users_collection().find(
        {},
        {"_id": 0, "email": 1, "organization": 1, "created_at": 1},
    ).sort("created_at", DESCENDING)
    return list(cursor)


def hash_password(password: str, salt: Optional[bytes] = None) -> str:
    salt = salt or secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 200_000)
    return f"{salt.hex()}:{dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        salt_hex, dk_hex = stored_hash.split(":", 1)
        salt = bytes.fromhex(salt_hex)
        expected_dk = bytes.fromhex(dk_hex)
        actual_dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 200_000)
        return hmac.compare_digest(actual_dk, expected_dk)
    except Exception:
        return False


def _sign_payload(payload: dict) -> str:
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    b64 = base64.urlsafe_b64encode(raw).decode("utf-8")
    sig = hmac.new(SESSION_SECRET, b64.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{b64}.{sig}"


def _verify_token(token: str) -> Optional[dict]:
    try:
        b64, sig = token.rsplit(".", 1)
        expected_sig = hmac.new(SESSION_SECRET, b64.encode("utf-8"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected_sig):
            return None
        payload = json.loads(base64.urlsafe_b64decode(b64.encode("utf-8")).decode("utf-8"))
        if payload.get("exp", 0) < time.time():
            return None
        return payload
    except Exception:
        return None


def set_session_cookie(response: Response, email: str, organization: str) -> None:
    payload = {
        "email": email,
        "org": organization,
        "exp": int(time.time() + SESSION_TTL_SECONDS),
    }
    token = _sign_payload(payload)
    is_prod = os.getenv("ENV", "production").lower() == "production" and os.getenv("HTTPS", "false").lower() == "true"
    response.set_cookie(
        key=COOKIE_NAME,
        value=token,
        max_age=SESSION_TTL_SECONDS,
        httponly=True,
        samesite="lax",
        secure=is_prod,
        path="/",
    )


def clear_session_cookie(response: Response) -> None:
    response.delete_cookie(key=COOKIE_NAME, path="/")


def get_current_user_optional(request: Request) -> Optional[dict]:
    token = request.cookies.get(COOKIE_NAME)
    if not token:
        return None
    return _verify_token(token)
def get_feedback_collection():
    get_users_collection()  # ensures _client is initialized
    return _client[MONGODB_DB]["feedback"]


def save_feedback(email: str, organization: str, rating: int, category: str, message: str) -> None:
    get_feedback_collection().insert_one(
        {
            "email": email or "anonymous",
            "organization": organization or "Unknown",
            "rating": rating,
            "category": category,
            "message": message,
            "created_at": time.time(),
        }
    )


def list_all_feedback() -> list[dict]:
    cursor = get_feedback_collection().find({}, {"_id": 0}).sort("created_at", DESCENDING)
    return list(cursor)

def require_authenticated_user(request: Request) -> dict:
    user = get_current_user_optional(request)
    if not user:
        raise HTTPException(status_code=401, detail="Authentication required. Please sign in.")
    return user