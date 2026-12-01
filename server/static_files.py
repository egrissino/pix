from pathlib import PurePosixPath

from starlette.exceptions import HTTPException
from starlette.responses import Response
from starlette.staticfiles import StaticFiles
from starlette.types import Scope

APP_SHELL = "index.html"


class AppStaticFiles(StaticFiles):
    async def get_response(self, path: str, scope: Scope) -> Response:
        try:
            response = await super().get_response(path, scope)
        except HTTPException as error:
            if error.status_code != 404 or "." in PurePosixPath(path).name:
                raise
            response = await super().get_response(APP_SHELL, scope)
        response.headers["Cache-Control"] = "no-cache"
        return response
