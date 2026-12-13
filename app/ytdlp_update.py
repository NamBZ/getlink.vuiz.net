"""Publish tested yt-dlp releases to a volume read only by API and worker containers."""

import argparse
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import time
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory

import requests

ROOT = Path("/opt/yt-dlp")
BUNDLED = version("yt-dlp")
STABLE = re.compile(r"[0-9]{4}\.[0-9]{1,2}\.[0-9]{1,2}(?:\.[0-9]+)?")
TEST_URL = "https://www.youtube.com/watch?v=YE7VzlLtp-4"


def release(value):
    if isinstance(value, str) and STABLE.fullmatch(value):
        return tuple(map(int, value.split(".")))
    return ()


def installed(value):
    return (
        release(value) > release(BUNDLED)
        and (ROOT / value / "yt_dlp/__init__.py").is_file()
        and (ROOT / value / "yt_dlp_ejs/__init__.py").is_file()
    )


def state():
    try:
        data = json.loads((ROOT / "state.json").read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return {}
        return data
    except (OSError, ValueError):
        return {}


def active_version():
    current = state().get("active")
    return current if installed(current) else BUNDLED


def for_job(original):
    # Existing jobs keep the extractor that selected their format IDs, unless rolled back.
    current = active_version()
    if original == BUNDLED or (installed(original) and release(original) <= release(current)):
        return original
    return current


def publish(active, previous, blocked=None):
    # Readers see either complete state. Never replace files inside a running extractor's path.
    tmp = ROOT / ".state.tmp"
    tmp.write_text(json.dumps(dict(active=active, previous=previous, blocked=blocked)), encoding="utf-8")
    if installed(previous):
        os.utime(ROOT / previous)
    tmp.replace(ROOT / "state.json")


def latest():
    response = requests.get("https://pypi.org/pypi/yt-dlp/json", timeout=(5, 20))
    response.raise_for_status()
    info = response.json()["info"]
    if info["yanked"] or not release(info["version"]):
        raise ValueError("Expected a stable, non-yanked yt-dlp release")
    return info["version"]


def install(path, candidate):
    # Resolve EJS from the release's own default extras. Never modify the base Python environment.
    subprocess.run(
        [
            sys.executable,
            "-m",
            "pip",
            "--isolated",
            "--disable-pip-version-check",
            "--no-input",
            "--no-cache-dir",
            "install",
            "--quiet",
            "--no-compile",
            "--only-binary=:all:",
            "--index-url",
            "https://pypi.org/simple/",
            "--target",
            str(path),
            f"yt-dlp[default]=={candidate}",
        ],
        check=True,
        timeout=300,
    )


def verify_imports():
    # Only executed in a fresh Python process with the candidate on PYTHONPATH.
    import yt_dlp
    import yt_dlp_ejs
    from yt_dlp.extractor import get_info_extractor

    from app.providers import PROVIDERS

    for module in (yt_dlp, yt_dlp_ejs):
        if not Path(module.__file__).is_relative_to(os.environ["PYTHONPATH"]):
            raise RuntimeError("Candidate is missing yt-dlp or EJS")
    for provider in PROVIDERS:
        get_info_extractor(provider.key)
    print(json.dumps([version("yt-dlp"), version("yt-dlp-ejs")]))


def verify(path, candidate):
    env = {**os.environ, "PYTHONPATH": str(path)}
    versions = subprocess.check_output(
        [sys.executable, "-c", "from app.ytdlp_update import verify_imports; verify_imports()"],
        env=env,
        timeout=45,
    )
    actual, ejs = json.loads(versions)
    if release(actual) != release(candidate):
        raise RuntimeError("Unexpected yt-dlp version")
    payload = {
        "link": TEST_URL,
        "limits": {"duration": 7200, "height": 2160, "bytes": 2**30, "retries": 1},
    }
    result = subprocess.check_output(
        [sys.executable, "-m", "app.extractor"],
        input=json.dumps(payload).encode(),
        env=env,
        timeout=90,
    )
    event = json.loads(result)
    if "error" in event:
        raise RuntimeError(f"YouTube check failed: {event['error']}")
    links = event["data"]["download_links"]
    if not any(f["has_audio"] and f["type"] == "mp4" for f in links["video"]):
        raise RuntimeError("YouTube check did not return MP4 with audio")
    return ejs


def prune():
    # Keep the rollback target and allow old jobs to finish lazy imports.
    data = state()
    for path in ROOT.iterdir():
        if path.name in (data.get("active"), data.get("previous")):
            continue
        if not (release(path.name) or path.name.startswith(".pending-")):
            continue
        if path.is_dir() and not path.is_symlink() and time.time() - path.stat().st_mtime > 172800:
            shutil.rmtree(path)


def update():
    current = active_version()
    candidate = latest()
    if release(candidate) <= max(release(current), release(state().get("blocked"))):
        logging.info("Keeping yt-dlp %s (PyPI %s)", current, candidate)
        return
    logging.info("Checking yt-dlp %s before switching from %s", candidate, current)
    target = ROOT / candidate
    if target.exists():
        # A previous process might have stopped between the directory and state renames.
        ejs = verify(target, candidate)
    else:
        with TemporaryDirectory(dir=ROOT, prefix=".pending-") as tmp:
            path = Path(tmp)
            install(path, candidate)
            ejs = verify(path, candidate)
            path.rename(target)
    publish(candidate, current)
    logging.info("Activated yt-dlp %s with EJS %s", candidate, ejs)


def rollback():
    current = active_version()
    if current == BUNDLED:
        raise RuntimeError("Already using the bundled release")
    previous = state().get("previous")
    target = previous if installed(previous) else BUNDLED
    publish(target, BUNDLED, blocked=current)
    logging.info("Restored %s and blocked %s", target, current)


def run(action):
    import fcntl

    with (ROOT / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if action == "rollback":
            rollback()
        else:
            update()
            prune()


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "action", choices=["serve", "once", "rollback", "status"], nargs="?", default="serve"
    )
    action = parser.parse_args().action
    if action == "status":
        print(json.dumps({**state(), "active": active_version(), "bundled": BUNDLED}))
    elif action != "serve":
        run(action)
    else:
        enabled = os.getenv("YTDLP_AUTO_UPDATE", "true").lower() in ("1", "true", "yes", "on")
        interval = max(3600, int(os.getenv("YTDLP_UPDATE_INTERVAL", "86400")))
        logging.info("Automatic updates enabled=%s interval=%ss", enabled, interval)
        while True:
            try:
                if enabled:
                    run("once")
                time.sleep(interval)
            except Exception:
                logging.exception(
                    "Update failed; active yt-dlp is %s. Retrying in 1 hour", active_version()
                )
                time.sleep(3600)


if __name__ == "__main__":
    main()
