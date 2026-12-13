import hashlib
import hmac
import json
import threading
import time
import uuid
from typing import Annotated

from fastapi import Depends, FastAPI, Header, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from redis.exceptions import RedisError
from rq import Worker

from app import delivery, jobs, media, naming, ytdlp_update
from app import providers as sources
from app.config import cfg, db, queue
from app.models import Extract, Identifier, JobRequest, MediaError

app = FastAPI(
    title="Vuiz Getlink",
    version="1.2.0",
    docs_url="/docs" if cfg.docs_enabled else None,
    redoc_url=None,
    openapi_url="/openapi.json" if cfg.docs_enabled else None,
)
slots = threading.BoundedSemaphore(cfg.extract_concurrency)
bearer = HTTPBearer(auto_error=False)


Credentials = Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]
OwnerHeader = Annotated[str, Header(max_length=128, min_length=1)]


def authenticate(credentials: Credentials):
    if not credentials or not hmac.compare_digest(
        credentials.credentials.encode(), cfg.api_key.get_secret_value().encode()
    ):
        raise MediaError("unauthorized")


def owner_id(credentials: Credentials, x_getlink_owner: OwnerHeader = "default"):
    authenticate(credentials)
    return hashlib.sha256(x_getlink_owner.encode()).hexdigest()


Owner = Annotated[str, Depends(owner_id)]
errors = {
    "unauthorized": 401,
    "invalid_token": 403,
    "embedding_forbidden": 403,
    "job_not_found": 404,
    "extract_expired": 410,
    "expired": 410,
    "file_too_large": 413,
    "queue_full": 429,
    "busy": 429,
    "timeout": 504,
    "source_unavailable": 502,
    "source_rate_limited": 503,
    "source_forbidden": 502,
    "extractor_error": 502,
    "process_failed": 502,
    "service_unavailable": 503,
}


@app.exception_handler(MediaError)
def failure(_, exc):
    return JSONResponse(
        status_code=errors.get(str(exc), 422), content={"success": False, "error": str(exc)}
    )


@app.exception_handler(RequestValidationError)
def invalid(request, _):
    return failure(request, MediaError("invalid_request"))


@app.exception_handler(RedisError)
def unavailable(request, _):
    return failure(request, MediaError("service_unavailable"))


@app.get("/api/v1/health")
def health():
    return {"success": bool(db.ping())}


@app.get("/api/v1/providers", dependencies=[Depends(authenticate)])
def providers():
    return {"success": True, "data": sources.catalog()}


@app.get("/api/v1/stats", dependencies=[Depends(authenticate)])
def stats():
    return {
        "success": True,
        "data": {
            "queued": queue.count,
            "running": queue.started_job_registry.count,
            "workers": Worker.count(connection=db),
            "yt_dlp_version": ytdlp_update.active_version(),
        },
    }


def resolve(url, owner):
    _, key = sources.normalize(url)
    extractor = ytdlp_update.active_version()
    cache = f"outputs:3:{extractor}:" + hashlib.sha256(key.encode()).hexdigest()
    cached = db.get(cache)
    if cached:
        data = json.loads(cached)
    else:
        if not slots.acquire(blocking=False):
            raise MediaError("busy")
        try:
            data = media.source(key)
            ttl = delivery.cache_lifetime(data, cfg.extract_cache_ttl)
            if ttl and data["_private"].get("extractor_version", extractor) == extractor:
                db.set(cache, json.dumps(data), ex=ttl)
        finally:
            slots.release()
    handle = uuid.uuid4().hex
    snapshot = data.pop("_private")
    db.set(f"outputs:3:{owner}:{handle}", json.dumps(snapshot), ex=cfg.extract_ttl)
    return {
        "success": True,
        "data": {**data, "extract_id": handle, "expires_in": cfg.extract_ttl},
        "cached": bool(cached),
    }


@app.post("/api/v1/extract")
def extract(request: Extract, owner: Owner):
    return resolve(request.url, owner)


@app.get("/", include_in_schema=False)
def index(
    credentials: Credentials,
    x_getlink_owner: OwnerHeader = "default",
    url: Annotated[str | None, Query(max_length=4096)] = None,
):
    if url is None:
        return RedirectResponse("/docs" if cfg.docs_enabled else "/api/v1/health")
    return legacy(url, owner_id(credentials, x_getlink_owner))


@app.get("/info")
def legacy(url: Annotated[str, Query(max_length=4096)], owner: Owner):
    response = resolve(url, owner)
    data = response["data"]
    return {
        "success": True,
        "cached": response["cached"],
        "extract_id": data["extract_id"],
        "info": {
            "id": data["id"],
            "title": data["title"],
            "durationSeconds": data["duration"],
            "channelTitle": data["uploader"],
            "artist": data["artist"],
            "thumbnail": data["thumbnail"],
            "service": data["service"],
            "type": data["type"],
            "uploadDate": data["upload_date"],
            "viewCount": data["view_count"],
            "description": data["description"],
        },
        "downloads": data["download_links"],
    }


@app.post("/api/v1/jobs", status_code=202)
def create_job(body: JobRequest, owner: Owner):
    return {"success": True, "data": jobs.state(jobs.create(owner, body))}


@app.get("/api/v1/jobs/{job_id}")
def check_job(job_id: Identifier, owner: Owner):
    return {"success": True, "data": jobs.state(jobs.fetch(job_id, owner))}


@app.delete("/api/v1/jobs/{job_id}")
def cancel_job(job_id: Identifier, owner: Owner):
    return {"success": True, "data": jobs.cancel(jobs.fetch(job_id, owner))}


# Keep existing signed links valid until they expire.
@app.api_route("/api/v1/files/{job_id}", methods=["GET", "HEAD"], include_in_schema=False)
@app.head("/api/v1/files/{job_id}/{filename}", include_in_schema=False)
@app.get(
    "/api/v1/files/{job_id}/{filename}",
    response_class=FileResponse,
    description="Use the signed download_url returned by a completed job. Supports byte ranges.",
)
def download(
    request: Request,
    job_id: Identifier,
    expires: int,
    token: Annotated[str, Query(pattern=r"^[a-f0-9]{64}$")],
    filename: str | None = None,
):
    if not hmac.compare_digest(token, jobs.signature(job_id, expires)):
        raise MediaError("invalid_token")
    if expires <= int(time.time()):
        raise MediaError("expired")
    # Vuiz downloads use a cross-origin link with no Referer. Only restrict embedded resources.
    destination = request.headers.get("sec-fetch-dest")
    if destination in {"audio", "video", "embed", "object", "iframe", "frame"} and (
        request.headers.get("sec-fetch-site") != "same-origin"
    ):
        raise MediaError("embedding_forbidden")
    result = jobs.state(jobs.fetch(job_id)).get("result")
    if not result or result["expires_at"] != expires:
        raise MediaError("expired")
    if filename is not None and filename != result["filename"]:
        raise MediaError("invalid_token")
    path = jobs.path_for(job_id, result)
    disposition = naming.content_disposition(result["filename"])
    if cfg.x_accel:
        return Response(
            headers={"X-Accel-Redirect": "/_media/" + path.name, "Content-Disposition": disposition}
        )
    return FileResponse(
        path,
        headers={
            "Content-Disposition": disposition,
            "Cache-Control": "private, no-store",
            "Cross-Origin-Resource-Policy": "same-origin",
        },
    )
