from uuid import UUID

import asyncpg
from fastapi import APIRouter, HTTPException
from pydantic import Field

from server.api.deps import AdminAuth, CurrentAuth, Db, Jobs
from server.auth import USER_COLUMNS, hash_password
from server.schemas import CamelModel, Email, Name, NewPassword, user_response

router = APIRouter(tags=["users"])


class UpdateMe(CamelModel):
    name: Name


class CreateUser(CamelModel):
    email: Email
    password: NewPassword
    name: Name = ""
    is_admin: bool = False
    should_change_password: bool = True
    quota_size_in_bytes: int | None = Field(default=None, ge=0)


class AdminUpdateUser(CamelModel):
    email: Email | None = None
    name: Name | None = None
    password: NewPassword | None = None
    is_admin: bool | None = None
    should_change_password: bool | None = None
    quota_size_in_bytes: int | None = Field(default=None, ge=0)
    storage_label: Name | None = None


def _public_user(row: asyncpg.Record) -> dict:
    return {"id": str(row["id"]), "name": row["name"], "email": row["email"]}


@router.get("/users/me")
async def get_me(auth: CurrentAuth) -> dict:
    return user_response(auth.user)


@router.put("/users/me")
async def update_me(body: UpdateMe, auth: CurrentAuth, db: Db) -> dict:
    row = await db.fetchrow(
        f"UPDATE users AS u SET name = $2, updated_at = now() WHERE u.id = $1 RETURNING {USER_COLUMNS}",
        auth.user_id, body.name,
    )
    return user_response(row)


@router.get("/users")
async def list_users_for_sharing(auth: CurrentAuth, db: Db) -> list[dict]:
    rows = await db.fetch(
        "SELECT id, name, email FROM users WHERE deleted_at IS NULL AND id <> $1 ORDER BY name, email", auth.user_id
    )
    return [_public_user(row) for row in rows]


@router.get("/admin/users")
async def list_users(auth: AdminAuth, db: Db) -> list[dict]:
    rows = await db.fetch(f"SELECT {USER_COLUMNS} FROM users u WHERE u.deleted_at IS NULL ORDER BY u.created_at")
    return [user_response(row) for row in rows]


@router.post("/admin/users", status_code=201)
async def create_user(body: CreateUser, auth: AdminAuth, db: Db) -> dict:
    try:
        row = await db.fetchrow(
            f"INSERT INTO users AS u (email, name, password_hash, is_admin, should_change_password, quota_size_bytes) "
            f"VALUES ($1, $2, $3, $4, $5, $6) RETURNING {USER_COLUMNS}",
            body.email, body.name, hash_password(body.password), body.is_admin, body.should_change_password,
            body.quota_size_in_bytes,
        )
    except asyncpg.UniqueViolationError as error:
        raise HTTPException(status_code=400, detail="A user with that email already exists") from error
    return user_response(row)


@router.put("/admin/users/{user_id}")
async def update_user(user_id: UUID, body: AdminUpdateUser, auth: AdminAuth, db: Db) -> dict:
    if user_id == auth.user_id and body.is_admin is False:
        raise HTTPException(status_code=400, detail="You cannot remove your own admin rights")
    changes = body.model_fields_set
    assignments, values = [], [user_id]
    for field, column in [("email", "email"), ("name", "name"), ("is_admin", "is_admin"),
                          ("should_change_password", "should_change_password")]:
        if field in changes and getattr(body, field) is not None:
            values.append(getattr(body, field))
            assignments.append(f"{column} = ${len(values)}")
    if "storage_label" in changes:
        values.append(body.storage_label or None)
        assignments.append(f"storage_label = ${len(values)}")
    if "quota_size_in_bytes" in changes:
        values.append(body.quota_size_in_bytes)
        assignments.append(f"quota_size_bytes = ${len(values)}")
    if body.password:
        values.append(hash_password(body.password))
        assignments.append(f"password_hash = ${len(values)}")
    try:
        row = await db.fetchrow(
            f"UPDATE users AS u SET {', '.join(assignments + ['updated_at = now()'])} "
            f"WHERE u.id = $1 AND u.deleted_at IS NULL RETURNING {USER_COLUMNS}",
            *values,
        )
    except asyncpg.UniqueViolationError as error:
        raise HTTPException(status_code=400, detail="That email or storage label is already in use") from error
    if row is None:
        raise HTTPException(status_code=404, detail="User not found")
    if body.password:
        await db.execute("DELETE FROM sessions WHERE user_id = $1", user_id)
    return user_response(row)


@router.delete("/admin/users/{user_id}", status_code=204)
async def delete_user(user_id: UUID, auth: AdminAuth, db: Db, jobs: Jobs) -> None:
    if user_id == auth.user_id:
        raise HTTPException(status_code=400, detail="You cannot delete yourself")
    async with db.acquire() as conn, conn.transaction():
        status = await conn.execute(
            "UPDATE users SET deleted_at = now(), updated_at = now() WHERE id = $1 AND deleted_at IS NULL", user_id
        )
        if status == "UPDATE 0":
            raise HTTPException(status_code=404, detail="User not found")
        await conn.execute("DELETE FROM sessions WHERE user_id = $1", user_id)
        await conn.execute("DELETE FROM api_keys WHERE user_id = $1", user_id)
    await jobs.enqueue_job("delete_user", str(user_id))
