"""Isolated network process for yt-dlp, anonymous checks and artwork retrieval."""

import ipaddress
import json
import sys
import time
from pathlib import Path

from app import delivery, formats
from app.models import MediaError
from app.providers import SUNO, normalize


def network_guard(event, args):
    # Only active in the isolated yt-dlp process, never in the API or Redis client.
    if event == "socket.connect":
        dest = args[1]
        if not isinstance(dest, tuple) or dest[1] != 443:
            raise PermissionError("blocked destination")
        ip = ipaddress.ip_address(dest[0])
        ip = getattr(ip, "ipv4_mapped", None) or ip
        if not ip.is_global or ip.is_multicast:
            raise PermissionError("blocked destination")


def emit(**event):
    print(json.dumps(event, allow_nan=False), flush=True)


def source_error(exc):
    # Upstream messages sometimes contain a full signed URL. Keep only the category.
    message = str(exc).lower()
    if "429" in message or "too many requests" in message:
        return "source_rate_limited"
    if any(
        pattern in message
        for pattern in (
            "sign in",
            "account authentication is required",
            "logged-in",
            "client challenge",
            "impersonation",
            "private video",
            "members-only",
            "age-restricted",
        )
    ):
        return "source_restricted"
    if "video is unavailable" in message or "video unavailable" in message:
        return "unavailable"
    if "http error 403" in message:
        return "source_forbidden"
    return "source_unavailable"


def run(spec):
    limits = spec["limits"]
    wanted = spec.get("formats", [])
    provider, link = normalize(spec["link"])
    if provider is SUNO:
        from app import suno

        suno.run(link, spec, emit)
        return

    from yt_dlp import YoutubeDL

    last = 0
    completed = 0
    size = 0

    def progress(data):
        nonlocal last, completed, size
        current = data.get("downloaded_bytes") or 0
        total = data.get("total_bytes") or data.get("total_bytes_estimate")
        if size + current > limits["bytes"]:
            raise MediaError("file_too_large")
        if data["status"] == "finished":
            completed += 1
            size += current
        elif data["status"] == "downloading" and time.monotonic() - last > 0.6:
            last = time.monotonic()
            fraction = min(1, current / total) if total else 0
            emit(
                status="downloading",
                progress=round(80 * (completed + fraction) / len(wanted), 1),
                downloaded_bytes=size + current,
                total_bytes=total if len(wanted) == 1 else None,
                speed=data.get("speed"),
                eta=data.get("eta"),
            )

    def select(ctx):
        total = 0
        for index, expected in enumerate(wanted):
            for fmt in ctx["formats"]:
                if (
                    fmt["format_id"] == expected["id"]
                    and fmt["ext"] == expected["ext"]
                    and formats.kind(fmt, limits) == expected["kind"]
                ):
                    total += fmt.get("filesize") or 0
                    if total > limits["bytes"]:
                        raise MediaError("file_too_large")
                    # Never use a provider's identifier as a local path.
                    yield {**fmt, "format_id": f"input{index}"}
                    break
            else:
                raise MediaError("format_unavailable")

    options = {
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "noplaylist": True,
        "cachedir": False,
        "proxy": "",
        "socket_timeout": 12,
        "retries": limits["retries"],
        "extractor_retries": limits["retries"],
        "fragment_retries": limits["retries"],
        "skip_unavailable_fragments": False,
        "max_filesize": limits["bytes"],
        "fixup": "never",
        "hls_prefer_native": True,
        "ffmpeg_location": "/nonexistent",
        "overwrites": True,
        "outtmpl": "%(format_id)s.%(ext)s",
        "js_runtimes": {"deno": {}},
    }
    if wanted:
        options.update(format=select, progress_hooks=[progress])
    from yt_dlp.extractor import get_info_extractor

    with YoutubeDL(options) as ydl:
        if not get_info_extractor(provider.key).suitable(link):
            raise MediaError("unsupported_url")
        raw = ydl.extract_info(link, download=False, process=False, ie_key=provider.key)
        if provider.key == "TikTokVM" and raw.get("_type") == "url":
            target, redirect = normalize(raw["url"])
            if target.key != "TikTok":
                raise MediaError("unsupported_url")
            raw = ydl.extract_info(redirect, download=False, process=False, ie_key=target.key)
        if (
            not raw.get("id")
            or raw.get("_type", "video") != "video"
            or spec.get("id")
            and raw["id"] != spec["id"]
        ):
            raise MediaError("unavailable")
        if not wanted:
            info = ydl.process_ie_result(raw, download=False)
            emit(data=formats.metadata(info, limits, provider, link))
            return
        formats.validate_duration(raw, limits)
        ydl.process_ie_result(raw, download=True)
        if spec["output"] == "mp3":
            delivery.save_art(raw, provider.service, Path("artwork"))
        emit(done=True)


if __name__ == "__main__":
    from yt_dlp.utils import DownloadError

    sys.addaudithook(network_guard)
    try:
        run(json.load(sys.stdin))
    except MediaError as exc:
        emit(error=str(exc))
    except DownloadError as exc:
        emit(error=source_error(exc))
    except Exception:
        emit(error="extractor_error")
