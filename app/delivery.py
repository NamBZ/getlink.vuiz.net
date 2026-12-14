"""Only call network functions inside the restricted extractor child."""

import json
import re
import subprocess
import time
from typing import Literal
from urllib.parse import parse_qs, unquote, urlsplit

import requests
from urllib3.exceptions import HTTPError

MAX_ART = 6 * 1024 * 1024
ProbeResult = Literal["direct", "job", "silent"]


def https_url(url):
    if not isinstance(url, str) or re.search(r"[\s\\\x00-\x1f]", url):
        return False
    try:
        parsed = urlsplit(url)
        return parsed.scheme == "https" and bool(
            re.fullmatch(r"(?:[\w-]+\.)+[a-zA-Z]{2,}", parsed.netloc, re.ASCII)
        )
    except ValueError:
        return False


def candidate(fmt, info):
    url = fmt.get("url")
    if (
        fmt.get("protocol") != "https"
        or not https_url(url)
        or fmt.get("fragments")
        or fmt.get("manifest_url")
    ):
        return False
    if (
        fmt.get("has_drm")
        or info.get("is_live")
        or info.get("availability") not in (None, "public", "unlisted")
    ):
        return False
    parsed = urlsplit(url)
    params = parse_qs(parsed.query)
    canned = parsed.netloc.endswith(".streamable.com") and set(params) == {
        "Expires",
        "Signature",
        "Key-Pair-Id",
    }
    for obj in (fmt, info):
        # yt-dlp can attach optional site cookies to Streamable CDN entries.
        # Still require an independent, successful anonymous range request.
        if (obj.get("cookies") and not canned) or obj.get("cookie") or obj.get("is_ip_bound"):
            return False
        for key, value in (obj.get("http_headers") or {}).items():
            if value and key.lower() in {
                "cookie",
                "authorization",
                "referer",
                "origin",
                "x-forwarded-for",
                "x-api-key",
            }:
                return False
    if parsed.netloc.lower().endswith((".googlevideo.com", ".tiktokcdn.com")):
        return False
    decoded = unquote(parsed.path + "?" + parsed.query).lower()
    if re.search(
        r"(?:^|[?&;,/~])(?:ip|ipbits|ipv4|ipv6|clientip|client_ip|ip_address|iprange|cookie|policy|auth|hdnea|hdntl)[=/,]",
        decoded,
    ):
        return False
    # CloudFront canned signatures on Streamable have an expiry, no custom IP policy.
    if canned:
        return params["Expires"][0].isdigit() and int(params["Expires"][0]) > time.time() + 60
    # Opaque access policies cannot be validated for a different IP from this process.
    return not re.search(
        r"[?&](?:token|signature|sig|key-pair-id|x-amz-signature|jwt|auth_key)=", decoded
    )


def mp4_metadata(sample):
    if sample[4:8] != b"ftyp":
        return {}
    # An extractor can omit the audio codec. Inspect the MP4 header without
    # opening a network URL in FFprobe. A trailing moov atom may be out of range.
    result = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-protocol_whitelist",
            "pipe",
            "-f",
            "mov",
            "-i",
            "pipe:0",
            "-show_entries",
            "stream=codec_name,codec_type:stream_disposition=attached_pic:format=duration",
            "-of",
            "json",
        ],
        input=sample,
        capture_output=True,
        timeout=4,
        check=False,
    )
    return json.loads(result.stdout) if result.returncode == 0 else {}


def mp4_tracks(sample, fmt) -> ProbeResult:
    if sample[4:8] != b"ftyp":
        return "job"
    streams = mp4_metadata(sample).get("streams", [])
    if streams:
        codecs = {
            s["codec_type"]: s.get("codec_name")
            for s in streams
            if not s.get("disposition", {}).get("attached_pic")
        }
        if "video" in codecs and "audio" not in codecs:
            return "silent"
        if codecs.get("video") in {"h264", "av1", "vp9"} and codecs.get("audio") in {
            "aac",
            "mp3",
            "opus",
        }:
            return "direct"
        return "job"
    if (fmt.get("vcodec") or "").startswith(("avc1", "h264")) and (fmt.get("acodec") or "").startswith(
        ("mp4a", "aac")
    ):
        return "direct"
    return "job"


def read_sample(url, limit):
    """Never send cookies, follow redirects, or save a media file during extraction."""
    if not https_url(url):
        return "", b""
    try:
        with requests.Session() as session:
            session.trust_env = False
            with session.get(
                url,
                headers={"Range": f"bytes=0-{limit - 1}", "Accept-Encoding": "identity"},
                stream=True,
                timeout=(2, 3),
                allow_redirects=False,
            ) as response:
                if response.status_code not in (200, 206) or response.headers.get("Set-Cookie"):
                    return "", b""
                mime = response.headers.get("Content-Type", "").split(";")[0].lower()
                return mime, response.raw.read(limit)
    except (OSError, ValueError, HTTPError, requests.RequestException):
        return "", b""


def inspect_media(fmt) -> ProbeResult:
    limit = 256 * 1024 if fmt["ext"] == "mp4" else 4096
    mime, sample = read_sample(fmt["url"], limit)
    if fmt["ext"] == "mp4":
        try:
            return mp4_tracks(sample, fmt) if mime == "video/mp4" else "job"
        except (OSError, ValueError, subprocess.TimeoutExpired):
            return "job"
    if mime in ("audio/mpeg", "audio/mp3") and (
        sample.startswith(b"ID3") or (len(sample) > 2 and sample[0] == 255 and sample[1] & 0xE0 == 0xE0)
    ):
        return "direct"
    return "job"


def mp4_duration(url):
    """Some providers omit the duration, even for on-demand MP4 files."""
    mime, sample = read_sample(url, 256 * 1024)
    if mime == "video/mp4":
        try:
            return float(mp4_metadata(sample)["format"]["duration"])
        except (KeyError, OSError, TypeError, ValueError, subprocess.TimeoutExpired):
            pass
    return None


def hls_duration(url):
    """Sum a complete VOD media playlist. Do not follow its segment links here."""
    limit = 256 * 1024
    _, body = read_sample(url, limit + 1)
    if len(body) > limit or not body.startswith(b"#EXTM3U"):
        return None
    lines = body.splitlines()
    if b"#EXT-X-ENDLIST" not in lines:
        return None
    seconds = 0.0
    for line in lines:
        if line.startswith(b"#EXTINF:"):
            match = re.fullmatch(rb"#EXTINF:(\d+(?:\.\d+)?),.*", line)
            if not match:
                return None
            seconds += float(match[1])
    return seconds or None


def thumbnails(info, service):
    urls = [info.get("thumbnail")]
    if service == "youtube.com":
        urls += [
            f"https://i.ytimg.com/vi/{info['id']}/{name}.jpg" for name in ("maxresdefault", "hqdefault")
        ]
    urls += [item.get("url") for item in reversed(info.get("thumbnails") or [])]
    return list(dict.fromkeys(url for url in urls if https_url(url)))


def read_art(info, service, limit=MAX_ART):
    for url in thumbnails(info, service)[:5]:
        try:
            with requests.Session() as session:
                session.trust_env = False
                with session.get(
                    url,
                    stream=True,
                    allow_redirects=False,
                    timeout=(3, 5),
                    headers={"Accept-Encoding": "identity"},
                ) as response:
                    if response.status_code != 200:
                        continue
                    data = response.raw.read(limit + 1)
                    if len(data) > limit:
                        continue
                    if data.startswith((b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n")) or (
                        data.startswith(b"RIFF") and data[8:12] == b"WEBP"
                    ):
                        return data
        except (OSError, ValueError, HTTPError, requests.RequestException):
            continue
    return None


def save_art(info, service, dest):
    data = read_art(info, service)
    if not data:
        return False
    dest.write_bytes(data)
    return True


def cache_lifetime(data, ttl):
    for group in data["download_links"].values():
        for fmt in group:
            query = {k.lower(): v for k, v in parse_qs(urlsplit(fmt.get("url", "")).query).items()}
            for key in ("expire", "expires", "exp"):
                if key in query:
                    try:
                        ttl = min(ttl, int(query[key][0]) - int(time.time()) - 60)
                    except ValueError:
                        return 0
    return max(0, ttl)
