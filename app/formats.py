"""Expose only finished outputs. The input graph remains private to Redis and the worker."""

import math
import re
import time
from urllib.parse import urlsplit

from app import delivery
from app.models import MediaError
from app.naming import filename, tags_for

INPUTS = {"mp4", "webm", "m4a", "mp3", "mov", "ogg", "opus", "aac", "flac", "wav", "mkv", "m4v"}


def kind(fmt, limits):
    if (
        not delivery.https_url(fmt.get("url"))
        or fmt.get("ext") not in INPUTS
        or fmt.get("has_drm")
        or fmt.get("protocol") not in ("https", "m3u8_native", "http_dash_segments")
        or not fmt.get("format_id")
        or (fmt.get("height") or 0) > limits["height"]
        or (fmt.get("filesize") or 0) > limits["bytes"]
    ):
        return None
    video = fmt.get("vcodec") != "none" and fmt["ext"] not in {
        "mp3",
        "m4a",
        "flac",
        "aac",
        "ogg",
        "opus",
        "wav",
    }
    audio = fmt.get("acodec") != "none"
    if video:
        return "combined" if audio else "silent"
    return "audio" if audio else None


def validate_duration(raw, limits, *, allow_silent=False):
    if (
        raw.get("is_live")
        or raw.get("is_upcoming")
        or raw.get("live_status") in ("is_live", "is_upcoming")
    ):
        raise MediaError("unsupported_duration")
    sources = raw.get("formats") or []
    if not allow_silent and sources and all(f.get("acodec") == "none" for f in sources):
        raise MediaError("no_audio")
    duration = raw.get("duration")
    if duration is None:
        # Some social videos only publish the duration in their VOD playlist.
        manifest = next(
            (f for f in sources if f.get("protocol") == "m3u8_native" and not f.get("has_drm")),
            None,
        )
        if manifest:
            duration = delivery.hls_duration(manifest.get("url"))
    if duration is None:
        for fmt in reversed(sources):
            if (
                # On worker refresh yt-dlp may not have inferred ext/protocol yet (X GIFs).
                (
                    fmt.get("ext") == "mp4"
                    or (
                        not fmt.get("ext")
                        and delivery.https_url(fmt.get("url"))
                        and urlsplit(fmt["url"]).path.lower().endswith(".mp4")
                    )
                )
                and fmt.get("protocol") in (None, "https")
                and not fmt.get("has_drm")
            ):
                duration = delivery.mp4_duration(fmt.get("url"))
                break
    if not duration or duration <= 0 or not math.isfinite(duration) or duration > limits["duration"]:
        raise MediaError("unsupported_duration")
    raw["duration"] = duration


def metadata(raw, limits, provider, link):
    service = provider.service
    # X stores animated GIFs as silent MP4s in its dedicated tweet_video collection.
    gifs = [
        f
        for f in raw.get("formats") or []
        if service == "x.com"
        and (f.get("url") or "").startswith(
            ("https://video.twimg.com/tweet_video/", "https://pbs.twimg.com/tweet_video/")
        )
        and f.get("ext") == "mp4"
        and kind(f, limits) in ("combined", "silent")
    ]
    # RedGIFs publishes short MP4 clips that sometimes have no audio track.
    allow_silent = provider.key == "RedGifs"
    validate_duration(raw, limits, allow_silent=bool(gifs) or allow_silent)
    if gifs and raw["duration"] > 60:
        raise MediaError("unsupported_duration")
    video, audio, combined = {}, [], []
    for fmt in raw.get("formats", []):
        group = kind(fmt, limits)
        if group == "audio":
            audio.append(fmt)
        if group == "combined":
            combined.append(fmt)
        if group in ("combined", "silent"):
            watermark = None
            if service in ("tiktok.com", "douyin.com"):
                watermark = "watermarked" in (fmt.get("format_note") or "").lower()
            video.setdefault((fmt.get("height") or 0, watermark), []).append(fmt)

    tags = tags_for(raw, link, service)
    plans = {}
    links = {"video": [], "audio": []}
    thumb = delivery.thumbnails(raw, service)
    deadline = time.monotonic() + 8
    verified_silent = set()

    def add(ext, quality, inputs, bitrate=0, direct=False, watermark=None):
        size = sum(f.get("filesize") or 0 for f in inputs)
        if size > limits["bytes"]:
            return
        src = inputs[0]
        height = src.get("height") or 0
        fid = {"mp4": f"mp4-{height}", "mp3": f"mp3-{bitrate or 'original'}", "gif": "gif"}[ext]
        label = quality
        if watermark is not None:
            fid += "-wm" if watermark else ""
            label += " Watermark" if watermark else " No Watermark"
        name = filename(tags, label, ext, raw.get("title") if ext != "mp3" else None)
        public = {
            "format_id": fid,
            "quality": quality,
            "qualityLabel": quality,
            "type": ext,
            "mimeType": {"mp4": "video/mp4", "mp3": "audio/mpeg", "gif": "image/gif"}[ext],
            "filename": name,
            "has_audio": ext != "gif",
            "has_video": ext != "mp3",
            "requires_job": not direct,
            "bitrate": bitrate * 1000
            if bitrate
            else round((src.get("tbr") or src.get("abr") or 0) * 1000),
            "contentLength": src.get("filesize") if direct else None,
        }
        if ext == "mp4":
            public.update(height=height, width=src.get("width"))
            if allow_silent and (kind(src, limits) == "silent" or src["format_id"] in verified_silent):
                public["has_audio"] = len(inputs) > 1
        if watermark is not None:
            public["watermark"] = watermark
        if direct:
            public["url"] = src["url"]
        links["audio" if ext == "mp3" else "video"].append(public)
        plans[fid] = {
            "formats": [
                {"id": f["format_id"], "ext": f["ext"], "kind": kind(f, limits)} for f in inputs
            ],
            "filename": name,
            "output": ext,
            "bitrate": bitrate,
            "direct": direct,
        }
        if allow_silent:
            plans[fid]["allow_silent"] = True

    def direct_ok(fmt, ext):
        if fmt["ext"] != ext or time.monotonic() > deadline:
            return False
        if ext == "mp3" and fmt.get("acodec") not in (None, "mp3"):
            return False
        if not delivery.candidate(fmt, raw):
            return False
        result = delivery.inspect_media(fmt)
        if result == "silent":
            verified_silent.add(fmt["format_id"])
        return result == "direct"

    def bitrate(f):
        return f.get("abr") or f.get("tbr") or 0

    audio.sort(
        key=lambda f: ((f.get("audio_channels") or 2) <= 2, "drc" not in f["format_id"], bitrate(f)),
        reverse=True,
    )

    def aac(f):
        return (f.get("acodec") or "").lower().startswith(("aac", "mp4a.40"))

    # Preserve the audio ranking for MP3. Prefer a matching AAC stream for MP4.
    mux_audio = sorted(
        audio,
        key=lambda f: (aac(f), (f.get("audio_channels") or 2) <= 2, f["ext"] == "m4a"),
        reverse=True,
    )
    if gifs:
        add("gif", "15 fps", [max(gifs, key=lambda f: f.get("height") or 0)])
        video.clear()
    for (height, watermark), choices in sorted(video.items(), reverse=True):

        def score(f):
            codec = (f.get("vcodec") or "").lower()
            return (
                codec.startswith(("avc1", "h264")),
                codec.startswith(("av01", "av1", "vp09", "vp9", "hvc1", "hev1", "hevc")),
                f["ext"] == "mp4",
                aac(f),
                kind(f, limits) == "combined",
                f["protocol"] == "https",
                bitrate(f),
            )

        choices.sort(key=score, reverse=True)
        direct = next(
            (f for f in choices if kind(f, limits) == "combined" and direct_ok(f, "mp4")), None
        )
        quality = f"{height}p" if height else "MP4"
        if direct:
            add("mp4", quality, [direct], direct=True, watermark=watermark)
            continue
        for f in choices:
            parts = [f]
            if kind(f, limits) == "silent" or f["format_id"] in verified_silent:
                audio_track = next(
                    (
                        a
                        for a in mux_audio
                        if (a.get("filesize") or 0) + (f.get("filesize") or 0) <= limits["bytes"]
                    ),
                    None,
                )
                if audio_track is None:
                    if not allow_silent:
                        continue
                else:
                    parts.append(audio_track)
            add("mp4", quality, parts, watermark=watermark)
            break

    # Never offer MP3 conversion from a video that the probe found to be silent.
    combined = [f for f in combined if f["format_id"] not in verified_silent]
    if not (audio or combined or gifs or allow_silent):
        raise MediaError("no_audio")
    if not links["video"]:
        raise MediaError("no_video")
    if service == "youtube.com":
        native = next((a for a in audio if direct_ok(a, "mp3")), None)
        if native:
            quality = f"{round(bitrate(native))} kbps" if bitrate(native) else "MP3"
            add("mp3", quality, [native], direct=True)
        else:
            best = (
                audio[0]
                if audio
                else min(combined, key=lambda f: (f.get("filesize") or math.inf, f.get("height") or 0))
            )
            for rate in (320, 256, 192, 128):
                add("mp3", f"{rate} kbps", [best], bitrate=rate)

    published = raw.get("upload_date") or ""
    return {
        "id": raw["id"],
        "link": link,
        "service": service,
        "type": "video",
        "title": raw.get("title") or tags["title"],
        "duration": raw["duration"],
        "uploader": raw.get("uploader") or raw.get("channel") or tags["artist"],
        "artist": tags["artist"],
        "view_count": raw.get("view_count"),
        "description": (raw.get("description") or "")[:5000],
        "upload_date": f"{published[:4]}-{published[4:6]}-{published[6:]}"
        if re.fullmatch(r"\d{8}", published)
        else None,
        "thumbnail": thumb[0] if thumb else None,
        "download_links": links,
        "_private": {
            "plans": plans,
            "tags": tags,
            "id": raw["id"],
            "link": link,
            "duration": raw["duration"],
        },
    }
