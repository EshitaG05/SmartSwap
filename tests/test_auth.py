import time

import jwt
import pytest

import security
from auth import COOKIE_NAME
from config import settings
from conftest import CREDS


def login(client, email=CREDS["email"], password=CREDS["password"]):
    return client.post("/api/auth/login", json={"email": email, "password": password})


# ---------------------------------------------------------------- register
def test_register_sets_httponly_cookie_and_hashes_password(client, mongo_db):
    r = client.post("/api/auth/register", json=CREDS)
    assert r.status_code == 201 and r.json()["user"]["email"] == "lead@example.com"
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie
    stored = mongo_db.users.find_one({"email": "lead@example.com"})
    assert stored["password_hash"].startswith("$argon2") and CREDS["password"] not in str(stored)
    assert "password" not in r.text


def test_duplicate_email_case_insensitive(auth_client):
    r = auth_client.post("/api/auth/register", json={**CREDS, "email": "LEAD@example.COM"})
    assert r.status_code == 409


@pytest.mark.parametrize("payload", [
    {**CREDS, "password": "short"},
    {**CREDS, "password": "x" * 129},
    {**CREDS, "email": "not-an-email"},
    {**CREDS, "company": "c" * 101},
    {"email": CREDS["email"]},
])
def test_register_validation(client, payload):
    assert client.post("/api/auth/register", json=payload).status_code == 422


def test_unique_index_enforced(mongo_db):
    mongo_db.users.insert_one({"email": "a@b.com"})
    with pytest.raises(Exception):
        mongo_db.users.insert_one({"email": "a@b.com"})


# ---------------------------------------------------------------- login
def test_login_ok(auth_client):
    auth_client.cookies.clear()
    r = login(auth_client)
    assert r.status_code == 200 and COOKIE_NAME in r.cookies
    assert auth_client.get("/api/auth/me").json()["user"]["company"] == "Acme"


def test_wrong_password_and_unknown_user_look_identical(auth_client):
    a = login(auth_client, password="wrong-password-123")
    b = login(auth_client, email="ghost@example.com")
    assert a.status_code == b.status_code == 401 and a.json() == b.json()


def test_lockout_after_repeated_failures(auth_client):
    for _ in range(settings.max_failed_logins):
        assert login(auth_client, password="wrong-password-123").status_code == 401
    assert login(auth_client).status_code == 429          # correct password is refused while locked


def test_lockout_expires(auth_client, mongo_db):
    for _ in range(settings.max_failed_logins):
        login(auth_client, password="wrong-password-123")
    mongo_db.users.update_one({}, {"$set": {"locked_until": time.time() - 1}})
    assert login(auth_client).status_code == 200


def test_success_resets_failure_counter(auth_client, mongo_db):
    login(auth_client, password="wrong-password-123")
    assert login(auth_client).status_code == 200
    assert mongo_db.users.find_one({})["failed_logins"] == 0


def test_inactive_user_cannot_login(auth_client, mongo_db):
    mongo_db.users.update_one({}, {"$set": {"is_active": False}})
    assert login(auth_client).status_code == 401


# ---------------------------------------------------------------- logout / session / token abuse
def test_logout_clears_session(auth_client):
    assert auth_client.get("/api/auth/me").status_code == 200
    auth_client.post("/api/auth/logout")
    assert auth_client.get("/api/auth/me").status_code == 401


def _with_token(client, token):
    client.cookies.clear()
    client.cookies.set(COOKIE_NAME, token)
    return client.get("/api/auth/me").status_code


def test_tampered_token_rejected(auth_client):
    good = auth_client.cookies[COOKIE_NAME]
    assert _with_token(auth_client, good[:-3] + ("aaa" if not good.endswith("aaa") else "bbb")) == 401


def test_expired_token_rejected(auth_client, mongo_db):
    uid = str(mongo_db.users.find_one({})["_id"])
    tok = jwt.encode({"sub": uid, "exp": int(time.time()) - 10}, settings.jwt_secret, algorithm="HS256")
    assert _with_token(auth_client, tok) == 401


def test_token_signed_with_other_secret_rejected(auth_client, mongo_db):
    uid = str(mongo_db.users.find_one({})["_id"])
    tok = jwt.encode({"sub": uid, "exp": int(time.time()) + 600}, "y" * 40, algorithm="HS256")
    assert _with_token(auth_client, tok) == 401


def test_alg_none_token_rejected(auth_client, mongo_db):
    uid = str(mongo_db.users.find_one({})["_id"])
    tok = jwt.encode({"sub": uid, "exp": int(time.time()) + 600}, None, algorithm="none")
    assert _with_token(auth_client, tok) == 401


def test_token_without_exp_rejected(auth_client, mongo_db):
    uid = str(mongo_db.users.find_one({})["_id"])
    assert _with_token(auth_client, jwt.encode({"sub": uid}, settings.jwt_secret, algorithm="HS256")) == 401


def test_token_for_deleted_user_rejected(auth_client, mongo_db):
    mongo_db.users.delete_many({})
    assert auth_client.get("/api/auth/me").status_code == 401


def test_garbage_subject_rejected(client):
    assert _with_token(client, security.create_access_token("not-an-objectid")) == 401


def test_password_hash_verification_helpers():
    h = security.hash_password("a-long-password")
    assert security.verify_password(h, "a-long-password") and not security.verify_password(h, "nope")
    assert not security.verify_password("garbage", "x")
