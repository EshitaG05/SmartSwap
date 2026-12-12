"""Central configuration, read from environment variables (and an optional .env file)."""
import os
from dataclasses import dataclass
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"

try:  # python-dotenv is optional; real environment variables always win
    from dotenv import load_dotenv
    load_dotenv(BASE_DIR / ".env")
except ImportError:  # pragma: no cover
    pass


@dataclass(frozen=True)
class Settings:
    env: str
    mongodb_uri: str
    mongodb_db: str
    jwt_secret: str
    jwt_expire_minutes: int
    cookie_secure: bool
    allowed_origins: tuple
    max_failed_logins: int
    lockout_minutes: int

    @property
    def is_production(self) -> bool:
        return self.env == "production"


def load_settings() -> Settings:
    env = os.getenv("APP_ENV", "development").lower()
    secret = os.getenv("JWT_SECRET", "")
    if len(secret) < 32:
        raise RuntimeError(
            "JWT_SECRET must be set to a random string of at least 32 characters. "
            'Generate one with: python -c "import secrets; print(secrets.token_urlsafe(48))"'
        )
    origins = tuple(o.strip() for o in os.getenv("ALLOWED_ORIGINS", "").split(",") if o.strip())
    secure_default = "true" if env == "production" else "false"
    return Settings(
        env=env,
        mongodb_uri=os.getenv("MONGODB_URI", "mongodb://localhost:27017"),
        mongodb_db=os.getenv("MONGODB_DB", "smartswap"),
        jwt_secret=secret,
        jwt_expire_minutes=int(os.getenv("JWT_EXPIRE_MINUTES", "480")),
        cookie_secure=os.getenv("COOKIE_SECURE", secure_default).lower() == "true",
        allowed_origins=origins,
        max_failed_logins=int(os.getenv("MAX_FAILED_LOGINS", "5")),
        lockout_minutes=int(os.getenv("LOCKOUT_MINUTES", "15")),
    )


settings = load_settings()
