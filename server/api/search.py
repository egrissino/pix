import asyncio
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import Field, StringConstraints

from server.api.deps import CurrentAuth, Db
from server.db import Params
from server.ml.clip import to_pgvector
from server.schemas import ASSET_COLUMNS, CamelModel, Visibility, asset_response

router = APIRouter(prefix="/search", tags=["search"])

SearchText = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]


class SearchFilters(CamelModel):
    make: SearchText | None = None
    model: SearchText | None = None
    lens_model: SearchText | None = None
    type: Literal["IMAGE", "VIDEO"] | None = None
    is_favorite: bool | None = None
    visibility: Visibility | None = "timeline"
    taken_after: datetime | None = None
    taken_before: datetime | None = None
    page: int = Field(default=1, ge=1)
    size: int = Field(default=250, ge=1, le=1000)


class MetadataSearch(SearchFilters):
    query: SearchText | None = None
    original_file_name: SearchText | None = None


class SmartSearch(SearchFilters):
    query: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
    size: int = Field(default=100, ge=1, le=500)


def _escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _filter_clauses(body: SearchFilters, auth: CurrentAuth, params: Params) -> list[str]:
    clauses = [f"a.owner_id = {params.add(auth.user_id)}", "a.deleted_at IS NULL"]
    if body.visibility:
        clauses.append(f"a.visibility = {params.add(body.visibility)}")
    for field, column in [("make", "e.make"), ("model", "e.model"), ("lens_model", "e.lens_model")]:
        if value := getattr(body, field):
            clauses.append(f"{column} = {params.add(value)}")
    if body.type:
        clauses.append(f"a.type = {params.add(body.type)}")
    if body.is_favorite is not None:
        clauses.append(f"a.is_favorite = {params.add(body.is_favorite)}")
    if body.taken_after:
        clauses.append(f"a.taken_at >= {params.add(body.taken_after)}")
    if body.taken_before:
        clauses.append(f"a.taken_at < {params.add(body.taken_before)}")
    return clauses


def _page_response(rows: list, body: SearchFilters) -> dict:
    has_more = len(rows) > body.size
    return {
        "assets": {
            "items": [asset_response(row) for row in rows[: body.size]],
            "count": min(len(rows), body.size),
            "nextPage": str(body.page + 1) if has_more else None,
        }
    }


def _paging(body: SearchFilters, params: Params) -> str:
    return f"LIMIT {params.add(body.size + 1)} OFFSET {params.add((body.page - 1) * body.size)}"


@router.post("/metadata")
async def search_metadata(body: MetadataSearch, auth: CurrentAuth, db: Db) -> dict:
    params = Params()
    clauses = _filter_clauses(body, auth, params)
    if body.query:
        pattern = params.add(f"%{_escape_like(body.query)}%")
        clauses.append(
            f"(a.original_file_name ILIKE {pattern} OR e.description ILIKE {pattern} "
            f"OR e.make ILIKE {pattern} OR e.model ILIKE {pattern} OR e.lens_model ILIKE {pattern})"
        )
    if body.original_file_name:
        clauses.append(f"a.original_file_name ILIKE {params.add(f'%{_escape_like(body.original_file_name)}%')}")
    rows = await db.fetch(
        f"SELECT {ASSET_COLUMNS} FROM assets a LEFT JOIN asset_exif e ON e.asset_id = a.id "
        f"WHERE {' AND '.join(clauses)} ORDER BY a.local_date_time DESC, a.id {_paging(body, params)}",
        *params.values,
    )
    return _page_response(rows, body)


@router.post("/smart")
async def search_smart(body: SmartSearch, request: Request, auth: CurrentAuth, db: Db) -> dict:
    clip = request.app.state.clip
    if not clip.available:
        raise HTTPException(status_code=400, detail="Smart search is not available on this server")
    embedding = await asyncio.to_thread(clip.encode_text, body.query)
    params = Params()
    clauses = _filter_clauses(body, auth, params)
    vector = params.add(to_pgvector(embedding))
    async with db.acquire() as conn, conn.transaction():
        await conn.execute("SET LOCAL hnsw.ef_search = 200")
        await conn.execute("SET LOCAL hnsw.iterative_scan = strict_order")
        rows = await conn.fetch(
            f"SELECT {ASSET_COLUMNS} FROM assets a JOIN smart_search s ON s.asset_id = a.id "
            f"LEFT JOIN asset_exif e ON e.asset_id = a.id WHERE {' AND '.join(clauses)} "
            f"ORDER BY s.embedding <=> {vector}::vector {_paging(body, params)}",
            *params.values,
        )
    return _page_response(rows, body)


@router.get("/suggestions")
async def suggestions(
    auth: CurrentAuth,
    db: Db,
    type: Annotated[Literal["camera-make", "camera-model", "camera-lens-model"], Query()],
    make: str | None = None,
) -> list[str]:
    column = {"camera-make": "e.make", "camera-model": "e.model", "camera-lens-model": "e.lens_model"}[type]
    params = Params(auth.user_id)
    extra = f" AND e.make = {params.add(make)}" if make and type != "camera-make" else ""
    rows = await db.fetch(
        f"SELECT DISTINCT {column} AS value FROM asset_exif e JOIN assets a ON a.id = e.asset_id "
        f"WHERE a.owner_id = $1 AND a.deleted_at IS NULL AND {column} IS NOT NULL{extra} ORDER BY 1 LIMIT 200",
        *params.values,
    )
    return [row["value"] for row in rows]
