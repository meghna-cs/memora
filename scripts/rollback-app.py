"""Hosted maintenance entry point packaged only with the d2d8a9c rollback image."""

import os
import re

from fastapi.responses import JSONResponse

if (os.environ.get("MEMORA_PROFILE") != "service"
        or os.environ.get("MEMORA_LOAD_DOTENV") != "0"
        or not os.environ.get("MEMORA_WEB_DIST")
        or not os.environ.get("DATABASE_URL")):
    raise RuntimeError("The rollback build requires an explicit hosted service configuration.")

# The old release can resolve manually registered credentials. Leave the
# encrypted store untouched so the universal release can resume using it.
os.environ["MEMORA_WORKSPACE_MEMORY_STORE"] = "render-env"

from .main import app  # noqa: E402


AUTH_WRITES = {"/api/auth/login", "/api/auth/logout"}
MEMORY_WRITES = re.compile(r"/api/workspaces/[^/]+/projects/[^/]+/(memories|search)")


@app.middleware("http")
async def rollback_maintenance(request, call_next):
    path = request.url.path.rstrip("/")
    if path.startswith("/api/") and request.method not in {"GET", "HEAD", "OPTIONS"}:
        if request.method != "POST" or (path not in AUTH_WRITES and not MEMORY_WRITES.fullmatch(path)):
            return JSONResponse(
                {"detail": "This operation is paused while MEMORA is in rollback maintenance."},
                status_code=503,
                headers={"Cache-Control": "no-store"},
            )
    return await call_next(request)
