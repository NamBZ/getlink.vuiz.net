"""Exercise the running Compose stack using Blender Foundation's open movie Big Buck Bunny."""

import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import unquote, urlsplit

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[1] / ".env")
origin = "http://127.0.0.1:" + os.getenv("PORT", "8080")
headers = {"Authorization": "Bearer " + os.environ["API_KEY"], "X-Getlink-Owner": "smoke-test"}


def api(path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        origin + "/api/v1/" + path, data=data, headers={**headers, "Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(req, timeout=65) as response:
            return json.load(response)["data"]
    except urllib.error.HTTPError as error:
        raise RuntimeError(error.code, error.read()[:128]) from None


def main():
    print(api("stats"), flush=True)
    data = api("extract", {"url": "https://www.youtube.com/watch?v=YE7VzlLtp-4"})
    groups = data["download_links"]
    print("formats", {k: len(v) for k, v in groups.items()}, flush=True)
    assert set(groups) == {"video", "audio"}
    for group in groups.values():
        assert all(f["type"] in {"mp4", "mp3"} and f["has_audio"] for f in group)
    video = min(groups["video"], key=lambda f: f["height"])
    audio = next(f for f in groups["audio"] if f["format_id"] == "mp3-192")
    for entry in (video, audio):
        if not entry["requires_job"]:
            assert entry["url"].startswith("https://")
            continue
        options = {"action": "download", "format_id": entry["format_id"]}
        started = time.monotonic()
        job = api("jobs", {"extract_id": data["extract_id"], **options})
        for _ in range(90):
            print(
                entry["format_id"],
                job["status"],
                job.get("progress"),
                job.get("processing_mode", ""),
                flush=True,
            )
            if job["status"] == "completed":
                break
            if job["status"] in {"failed", "expired", "cancelled"}:
                raise RuntimeError(job.get("error", job["status"]))
            time.sleep(2)
            job = api("jobs/" + job["job_id"])
        else:
            raise TimeoutError()
        result = job["result"]
        assert result["filename"] == entry["filename"]
        print(
            result["filename"],
            result["processing_mode"],
            result.get("video_codec", ""),
            result["audio_codec"],
            f"processing={result['processing_seconds']}s",
            f"total~{time.monotonic() - started:.1f}s",
            flush=True,
        )
        url = urlsplit(result["download_url"])
        assert unquote(url.path.rsplit("/", 1)[-1]) == result["filename"]
        req = urllib.request.Request(
            origin + url.path + "?" + url.query, headers={"Range": "bytes=0-127"}
        )
        with urllib.request.urlopen(req, timeout=10) as response:
            assert response.status == 206 and len(response.read()) == 128
            disposition = response.headers["Content-Disposition"]
            assert disposition.startswith('attachment; filename="')
            assert unquote(disposition.split("filename*=UTF-8''", 1)[1]) == result["filename"]
            assert response.headers["Cross-Origin-Resource-Policy"] == "same-origin"
            print("Range OK", result["ext"], result["filesize"], flush=True)


if __name__ == "__main__":
    main()
