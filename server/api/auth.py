from fastapi import APIRouter, HTTPException, Request, Response

from server.api.deps import CurrentAuth, Db
from server.auth import (
    SESSION_COOKIE,
    SESSION_COOKIE_MAX_AGE_S,
    USER_COLUMNS,
    hash_password,
    hash_secret,
    new_secret,
    verify_password,
)
from server.schemas import CamelModel, Email, Name, NewPassword, user_response

router = APIRouter(prefix="/auth", tags=["auth"])
USER_AGENT_MAX_LENGTH = 200


class AdminSignUp(CamelModel):
    email: Email
    password: NewPassword
    name: Name = ""


class Login(CamelModel):
    email: Email
    password: str


class ChangePassword(CamelModel):
    password: str
    new_password: NewPassword


@router.post("/admin-sign-up", status_code=201)
async def admin_sign_up(body: AdminSignUp, db: Db) -> dict:
    async with db.acquire() as conn, conn.transaction():
        await conn.execute("LOCK TABLE users IN SHARE ROW EXCLUSIVE MODE")
        if await conn.fetchval("SELECT EXISTS (SELECT 1 FROM users WHERE is_admin)"):
            raise HTTPException(status_code=400, detail="The server already has an admin")
        row = await conn.fetchrow(
            f"INSERT INTO users AS u (email, name, password_hash, is_admin) VALUES ($1, $2, $3, true) RETURNING {USER_COLUMNS}",
            body.email, body.name, hash_password(body.password),
        )
    return user_response(row)


@router.post("/login")
async def login(body: Login, request: Request, response: Response, db: Db) -> dict:
    row = await db.fetchrow(
        f"SELECT {USER_COLUMNS}, u.password_hash FROM users u WHERE lower(u.email) = lower($1) AND u.deleted_at IS NULL",
        body.email,
    )
    if not verify_password(row["password_hash"] if row else None, body.password):
        raise HTTPException(status_code=401, detail="Incorrect email or password")
    token = new_secret()
    await db.execute(
        "INSERT INTO sessions (user_id, token_hash, device_type) VALUES ($1, $2, $3)",
        row["id"], hash_secret(token), request.headers.get("user-agent", "")[:USER_AGENT_MAX_LENGTH],
    )
    response.set_cookie(
        SESSION_COOKIE, token, max_age=SESSION_COOKIE_MAX_AGE_S, httponly=True, samesite="lax",
        secure=request.url.scheme == "https", path="/",
    )
    return {"accessToken": token, "user": user_response(row)}


@router.post("/logout")
async def logout(auth: CurrentAuth, response: Response, db: Db) -> dict:
    if auth.session_id:
        await db.execute("DELETE FROM sessions WHERE id = $1", auth.session_id)
    response.delete_cookie(SESSION_COOKIE, path="/")
    return {"successful": True}


@router.post("/change-password")
async def change_password(body: ChangePassword, auth: CurrentAuth, db: Db) -> dict:
    current_hash = await db.fetchval("SELECT password_hash FROM users WHERE id = $1", auth.user_id)
    if not verify_password(current_hash, body.password):
        raise HTTPException(status_code=400, detail="Wrong password")
    async with db.acquire() as conn, conn.transaction():
        row = await conn.fetchrow(
            f"UPDATE users AS u SET password_hash = $2, should_change_password = false, updated_at = now() "
            f"WHERE u.id = $1 RETURNING {USER_COLUMNS}",
            auth.user_id, hash_password(body.new_password),
        )
        await conn.execute(
            "DELETE FROM sessions WHERE user_id = $1 AND id IS DISTINCT FROM $2", auth.user_id, auth.session_id
        )
    return user_response(row)
