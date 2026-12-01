import hashlib
import secrets
from dataclasses import dataclass
from functools import cache
from uuid import UUID

import asyncpg
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

SESSION_COOKIE = "pix_access_token"
API_KEY_HEADER = "x-api-key"
SESSION_COOKIE_MAX_AGE_S = 400 * 24 * 60 * 60

USER_COLUMNS = (
    "u.id, u.email, u.name, u.is_admin, u.should_change_password, u.storage_label, "
    "u.quota_size_bytes, u.quota_usage_bytes, u.created_at, u.updated_at"
)

_hasher = PasswordHasher()


@cache
def _decoy_hash() -> str:
    return _hasher.hash(secrets.token_hex(16))


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str | None, password: str) -> bool:
    try:
        return _hasher.verify(password_hash or _decoy_hash(), password) and password_hash is not None
    except (VerificationError, InvalidHashError):
        return False


def new_secret() -> str:
    return secrets.token_urlsafe(32)


def hash_secret(secret: str) -> bytes:
    return hashlib.sha256(secret.encode()).digest()


@dataclass
class Auth:
    user: asyncpg.Record
    session_id: UUID | None = None
    api_key_id: UUID | None = None
    via_cookie: bool = False

    @property
    def user_id(self) -> UUID:
        return self.user["id"]

    @property
    def is_admin(self) -> bool:
        return self.user["is_admin"]


async def auth_from_session_token(pool: asyncpg.Pool, token: str) -> Auth | None:
    row = await pool.fetchrow(
        f"SELECT {USER_COLUMNS}, s.id AS session_id FROM sessions s JOIN users u ON u.id = s.user_id "
        "WHERE s.token_hash = $1 AND u.deleted_at IS NULL AND (s.expires_at IS NULL OR s.expires_at > now())",
        hash_secret(token),
    )
    return Auth(user=row, session_id=row["session_id"]) if row else None


async def auth_from_api_key(pool: asyncpg.Pool, key: str) -> Auth | None:
    row = await pool.fetchrow(
        f"SELECT {USER_COLUMNS}, k.id AS api_key_id FROM api_keys k JOIN users u ON u.id = k.user_id "
        "WHERE k.key_hash = $1 AND u.deleted_at IS NULL",
        hash_secret(key),
    )
    return Auth(user=row, api_key_id=row["api_key_id"]) if row else None
