"""Application entry point: API, security headers and the web app."""
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse

from . import __version__, api, auth, db, drive, mail, notify, pipeline, problems, storage
from .config import config


@asynccontextmanager
async def lifespan(_: FastAPI):
    db.init()
    worker = pipeline.start()
    storage.start()
    yield
    storage.stop()
    pipeline.stop()
    worker.join(timeout=2)


app = FastAPI(title="Showhow", version=__version__, lifespan=lifespan, docs_url=None, redoc_url=None,
              openapi_url="/api/openapi.json")
app.include_router(auth.router)
app.include_router(api.router)
app.include_router(notify.router)
app.include_router(mail.router)
app.include_router(storage.router)
app.include_router(problems.router)


@app.exception_handler(Exception)
def unexpected(request: Request, exc: Exception):
    route = getattr(request.scope.get("route"), "path", "a page")  # the pattern, so no ids end up in a report
    problems.server_error(f"{request.method} {route} failed", exc)
    return JSONResponse({"detail": "Something went wrong on the server. Try again."}, 500)


@app.exception_handler(drive.DriveError)
def drive_trouble(_: Request, exc: drive.DriveError):
    return JSONResponse({"detail": str(exc)}, 502)


CSP = ("default-src 'self'; img-src 'self' blob: data:; media-src 'self' blob:; style-src 'self' 'unsafe-inline'; "
       "script-src 'self'; connect-src 'self'; font-src 'self'; object-src 'none'; base-uri 'none'; "
       "frame-ancestors 'none'; form-action 'self'")


@app.middleware("http")
async def guard(request: Request, call_next):
    # Browsers always send Origin on cross-site writes. Bearer tokens can't be sent by another site's form.
    if request.method not in ("GET", "HEAD", "OPTIONS") and "authorization" not in request.headers:
        origin = request.headers.get("origin")
        if origin and urlsplit(origin).netloc != request.headers.get("host"):
            return JSONResponse({"detail": "Cross-site request blocked."}, 403)
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "same-origin"
    response.headers["Content-Security-Policy"] = CSP
    response.headers["Permissions-Policy"] = "display-capture=(self), microphone=(self), camera=(), geolocation=()"
    if request.url.scheme == "https":
        response.headers["Strict-Transport-Security"] = "max-age=31536000"
    if request.url.path.startswith("/api/") and "cache-control" not in response.headers:
        response.headers["Cache-Control"] = "no-store"
    return response


@app.api_route("/api/{rest:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"], include_in_schema=False)
def unknown_api(rest: str):
    raise HTTPException(404, "No such endpoint.")


@app.api_route("/{path:path}", methods=["GET", "HEAD"], include_in_schema=False)
def web(path: str):
    root = config.web_dir.resolve()
    target = (root / path).resolve()
    if path and target.is_file() and target.is_relative_to(root):
        cache = "public, max-age=31536000, immutable" if path.startswith("assets/") else "no-cache"
        kind = "application/manifest+json" if path.endswith(".webmanifest") else None
        return FileResponse(target, media_type=kind, headers={"Cache-Control": cache})
    if path.startswith("assets/") or not (root / "index.html").exists():
        raise HTTPException(404, "Not found.")
    return FileResponse(root / "index.html", headers={"Cache-Control": "no-cache"})
