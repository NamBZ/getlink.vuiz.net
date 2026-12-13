import time

from redis import Redis
from rq import Worker, get_current_job
from rq.serializers import JSONSerializer

from app.config import cfg
from app.media import process
from app.models import MediaError


def run(spec):
    job = get_current_job()
    flag = "cancel:" + job.id

    def update(event):
        job.meta["event"] = event
        job.save_meta()

    def cancelled():
        return bool(job.connection.exists(flag))

    for attempt in range(cfg.job_max_retries + 1):
        try:
            result = process(job.id, spec, update, cancelled)
            if cancelled():
                (cfg.downloads / (job.id + "." + result["ext"])).unlink(missing_ok=True)
                return {"status": "cancelled"}
            return {"status": "completed", "progress": 100, "result": result}
        except MediaError as exc:
            if str(exc) == "cancelled":
                return {"status": "cancelled"}
            if str(exc) != "source_unavailable" or attempt == cfg.job_max_retries:
                return {"status": "failed", "error": str(exc)}
            # Re-extract in a fresh temporary directory within the same RQ deadline.
            update({"status": "extracting", "progress": 0, "retry": attempt + 1})
            for _ in range(4 * 2**attempt):
                if cancelled():
                    return {"status": "cancelled"}
                time.sleep(0.25)


if __name__ == "__main__":
    # RQ needs a dedicated connection with a blocking dequeue timeout.
    Worker(
        ["media"],
        connection=Redis.from_url(cfg.redis_url),
        serializer=JSONSerializer,
        maintenance_interval=60,
        log_job_description=False,
    ).work()
