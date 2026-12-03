from fastapi import APIRouter, Request

from server import __version__
from server.api.deps import Db

router = APIRouter(prefix="/server", tags=["server"])


@router.get("/ping")
async def ping() -> dict[str, str]:
    return {"res": "pong"}


@router.get("/version")
async def version() -> dict[str, str]:
    return {"version": __version__}


@router.get("/config")
async def config(db: Db) -> dict[str, bool]:
    return {"isInitialized": await db.fetchval("SELECT EXISTS (SELECT 1 FROM users WHERE is_admin)")}


@router.get("/features")
async def features(request: Request) -> dict[str, bool]:
    return {"smartSearch": request.app.state.clip.available, "photoc": request.app.state.photoc.available()}
