import hashlib
import hmac
import json
import time
import uuid
from urllib.parse import quote

from rq.exceptions import NoSuchJobError
from rq.job import Job, JobStatus
from rq.serializers import JSONSerializer

from app.config import cfg, db, queue
from app.media import plan
from app.models import MediaError

ACTIVE = {JobStatus.QUEUED, JobStatus.STARTED}
RETENTION = cfg.file_ttl + 600


def fetch(job_id, owner=None):
    try:
        job = Job.fetch(job_id, connection=db, serializer=JSONSerializer)
    except NoSuchJobError:
        raise MediaError("job_not_found") from None
    if owner is not None and job.meta.get("owner") != owner:
        raise MediaError("job_not_found")
    return job


def create(owner, request):
    cached = db.get(f"outputs:3:{owner}:{request.extract_id}")
    if not cached:
        raise MediaError("extract_expired")
    spec = plan(json.loads(cached), request)
    digest = hashlib.sha256(json.dumps(spec, sort_keys=True).encode()).hexdigest()
    index = "active:" + owner
    # Serialize the short admission check. Never hold this lock while downloading.
    with db.lock("admission", timeout=8, blocking_timeout=3):
        count = 0
        for job_id in db.smembers(index):
            try:
                previous = fetch(job_id.decode(), owner)
            except MediaError:
                previous = None
            if (
                previous
                and previous.get_status(refresh=False) in ACTIVE
                and not db.exists("cancel:" + previous.id)
            ):
                if previous.meta["digest"] == digest:
                    return previous
                count += 1
            else:
                db.srem(index, job_id)
        if count >= cfg.job_max_per_user or queue.count >= cfg.queue_limit:
            raise MediaError("queue_full")
        with db.pipeline() as pipe:
            job = queue.enqueue_call(
                "app.worker.run",
                args=(spec,),
                job_id=uuid.uuid4().hex,
                pipeline=pipe,
                timeout=cfg.job_timeout,
                ttl=cfg.job_timeout,
                result_ttl=RETENTION,
                failure_ttl=RETENTION,
                description="media",
                meta={"owner": owner, "digest": digest},
            )
            pipe.sadd(index, job.id)
            pipe.expire(index, 2 * cfg.job_timeout + RETENTION)
            pipe.execute()
        return job


def cancel(job):
    status = job.get_status()
    if status in ACTIVE:
        db.set("cancel:" + job.id, 1, ex=2 * cfg.job_timeout + RETENTION)
        if status == JobStatus.QUEUED:
            job.cancel()
            db.expire(job.key, RETENTION)
    return state(job)


def signature(job_id, expires):
    message = f"file:{job_id}:{expires}".encode()
    return hmac.digest(cfg.api_key.get_secret_value().encode(), message, "sha256").hex()


def path_for(job_id, result):
    return cfg.downloads / (job_id + "." + result["ext"])


def state(job):
    value = {"job_id": job.id, "progress": 0}
    status = job.get_status(refresh=False)
    if status == JobStatus.CANCELED or db.exists("cancel:" + job.id):
        return {**value, "status": "cancelled"}
    if status == JobStatus.QUEUED:
        pos = job.get_position()
        return {**value, "status": "queued", "queue_position": pos + 1 if pos is not None else None}
    if status == JobStatus.STARTED:
        return {**value, **job.meta.get("event", {"status": "extracting"})}
    outcome = job.return_value() if status == JobStatus.FINISHED else None
    if not outcome:
        return {**value, "status": "failed", "error": "worker_failed"}
    if outcome["status"] != "completed":
        return {**value, **outcome}
    result = outcome["result"]
    if result.get("ext") not in ("mp4", "mp3", "gif"):
        return {**value, "status": "expired"}
    expires = result["expires_at"]
    remaining = expires - int(time.time())
    if remaining <= 0 or not path_for(job.id, result).is_file():
        return {**value, "status": "expired"}
    base = str(cfg.public_base_url).rstrip("/")
    name = quote(result["filename"], safe="")
    link = f"{base}/api/v1/files/{job.id}/{name}?expires={expires}&token={signature(job.id, expires)}"
    return {**value, **outcome, "result": {**result, "download_url": link, "expires_in": remaining}}
