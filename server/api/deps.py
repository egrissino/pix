import hashlib
import hmac
from typing import Annotated

import asyncpg
from arq import ArqRedis
from fastapi import Depends, HTTPException, Request
from starlette.requests import HTTPConnection

from server.access import Requester, ShareAccess
from server.auth import API_KEY_HEADER, SESSION_COOKIE, Auth, auth_from_api_key, auth_from_session_token
from server.security import origin_matches_host
from server.storage import Storage

UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
SHARE_KEY_HEADER = "x-pix-share-key"
SHARE_KEY_QUERY = "key"
SHARE_COOKIE_PREFIX = "pix_share_"


def get_db(request: Request) -> asyncpg.Pool:
    return request.app.state.db


def get_jobs(request: Request) -> ArqRedis:
    return request.app.state.redis


def get_storage(request: Request) -> Storage:
    return request.app.state.storage


def share_password_token(link_key: str, password_hash: str) -> str:
    return hmac.new(password_hash.encode(), link_key.encode(), hashlib.sha256).hexdigest()


def share_cookie_name(link_id: object) -> str:
    return f"{SHARE_COOKIE_PREFIX}{str(link_id).replace('-', '')}"


async def authenticate(connection: HTTPConnection) -> Auth | None:
    pool = connection.app.state.db
    if api_key := connection.headers.get(API_KEY_HEADER):
        return await auth_from_api_key(pool, api_key)
    authorization = connection.headers.get("authorization", "")
    if authorization.lower().startswith("bearer "):
        return await auth_from_session_token(pool, authorization[7:].strip())
    if token := connection.cookies.get(SESSION_COOKIE):
        auth = await auth_from_session_token(pool, token)
        if auth:
            auth.via_cookie = True
        return auth
    return None


def share_key_from(request: Request) -> str | None:
    return request.headers.get(SHARE_KEY_HEADER) or request.query_params.get(SHARE_KEY_QUERY)


async def load_shared_link(request: Request, key: str) -> asyncpg.Record:
    link = await request.app.state.db.fetchrow(
        "SELECT * FROM shared_links WHERE key = $1 AND (expires_at IS NULL OR expires_at > now())", key
    )
    if link is None:
        raise HTTPException(status_code=401, detail="Invalid or expired share link")
    return link


def share_password_satisfied(request: Request, link: asyncpg.Record) -> bool:
    if link["password_hash"] is None:
        return True
    presented = request.cookies.get(share_cookie_name(link["id"]), "")
    return hmac.compare_digest(presented, share_password_token(link["key"], link["password_hash"]))


async def require_auth(request: Request) -> Auth:
    auth = await authenticate(request)
    if auth is None:
        raise HTTPException(status_code=401, detail="Authentication required")
    if auth.via_cookie and request.method in UNSAFE_METHODS and not origin_matches_host(request.headers, origin_required=False):
        raise HTTPException(status_code=403, detail="Cross-origin request blocked")
    return auth


async def require_admin(auth: Annotated[Auth, Depends(require_auth)]) -> Auth:
    if not auth.is_admin:
        raise HTTPException(status_code=403, detail="Admin access required")
    return auth


async def require_requester(request: Request) -> Requester:
    if key := share_key_from(request):
        link = await load_shared_link(request, key)
        if not share_password_satisfied(request, link):
            raise HTTPException(status_code=401, detail="Password required")
        return Requester(
            share=ShareAccess(
                link_id=link["id"],
                owner_id=link["owner_id"],
                album_id=link["album_id"],
                allow_download=link["allow_download"],
                show_metadata=link["show_metadata"],
            )
        )
    return Requester(auth=await require_auth(request))


Db = Annotated[asyncpg.Pool, Depends(get_db)]
Jobs = Annotated[ArqRedis, Depends(get_jobs)]
StorageDep = Annotated[Storage, Depends(get_storage)]
CurrentAuth = Annotated[Auth, Depends(require_auth)]
AdminAuth = Annotated[Auth, Depends(require_admin)]
CurrentRequester = Annotated[Requester, Depends(require_requester)]
