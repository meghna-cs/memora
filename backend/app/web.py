from pathlib import Path

from starlette.exceptions import HTTPException
from starlette.staticfiles import StaticFiles


class WebBuild(StaticFiles):
    def __init__(self, directory):
        if not (directory / "index.html").is_file():
            raise RuntimeError("The hosted service requires a built frontend index.html.")
        super().__init__(directory=directory, html=True)

    async def get_response(self, path, scope):
        route = Path(path)
        parts = route.parts
        if parts and parts[0] == "api":
            raise HTTPException(404)
        try:
            response = await super().get_response(path, scope)
        except HTTPException as error:
            headers = dict(scope["headers"])
            if (error.status_code != 404 or scope["method"] not in {"GET", "HEAD"}
                    or not parts or parts[0] not in {"app", "login", "signup", "invitations"}
                    or route.suffix or b"text/html" not in headers.get(b"accept", b"")):
                raise
            response = await super().get_response("index.html", scope)
        response.headers["Cache-Control"] = "no-cache"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        return response
