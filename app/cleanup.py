import logging
import re
import shutil
import time

from app.config import cfg


def cleanup():
    now = time.time()
    for directory in (cfg.downloads, cfg.temp):
        if not directory.exists():
            continue
        for path in directory.iterdir():
            try:
                if path.is_symlink():
                    continue
                age = now - path.stat().st_mtime
                if directory == cfg.downloads and re.fullmatch(
                    r"[0-9a-f]{32}\.(mp4|m4a|webm|mp3|gif)", path.name
                ):
                    if age >= cfg.file_ttl:
                        path.unlink(missing_ok=True)
                elif directory == cfg.temp and re.fullmatch(r"[0-9a-f]{32}-[a-z0-9_]+", path.name):
                    if age > cfg.job_timeout + 120 and path.is_dir():
                        shutil.rmtree(path)
            except FileNotFoundError:
                pass
            except OSError:
                logging.exception("Could not clean up media")


if __name__ == "__main__":
    while True:
        cleanup()
        time.sleep(cfg.cleanup_interval)
