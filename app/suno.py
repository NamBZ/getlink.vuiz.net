"""Suno public music. Network access runs only in the guarded extractor process."""

import base64
import hashlib
import json
import math
import re
import time
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import requests
from Cryptodome.Cipher import AES

from app import delivery, naming
from app.models import MediaError
from app.providers import SUNO, SUNO_ID, normalize, path_id

API = "https://studio-api.prod.suno.com/api"
CDN = "d2lwuy8qc234o3.cloudfront.net"
MAX_PAGES = 20


def check(response):
    if response.status_code == 429:
        raise MediaError("source_rate_limited")
    if response.status_code in (401, 403):
        raise MediaError("source_forbidden")
    if response.status_code >= 500:
        raise MediaError("source_unavailable")
    if response.status_code != 200:
        raise MediaError("unavailable")


def api(session, path, body=None):
    with session.request(
        "POST" if body else "GET",
        API + path,
        json=body,
        stream=True,
        allow_redirects=False,
        timeout=(4, 12),
    ) as response:
        check(response)
        raw = bytearray()
        for chunk in response.iter_content(65536):
            raw.extend(chunk)
            if len(raw) > 4 * 1024 * 1024:
                raise MediaError("output_limit")
    try:
        data = json.loads(raw)
    except ValueError:
        raise MediaError("extractor_error") from None
    if not isinstance(data, dict):
        raise MediaError("extractor_error")
    return data


def shared_link(session, link):
    with session.get(link, stream=True, allow_redirects=False, timeout=(4, 10)) as response:
        if not response.is_redirect:
            check(response)
            raise MediaError("unsupported_url")
        provider, target = normalize(urljoin(link, response.headers["Location"]))
        if provider is not SUNO or urlsplit(target).path.startswith("/s/"):
            raise MediaError("unsupported_url")
        return target


def public(item):
    return item.get("is_public") is True and not item.get("is_hidden") and not item.get("is_trashed")


def artwork(item):
    url = item.get("image_url")
    if delivery.https_url(url) and urlsplit(url).netloc in {
        "cdn1.suno.ai",
        "cdn2.suno.ai",
        "cdn.suno.ai",
    }:
        return url
    return None


def preview(item):
    # One bounded cover per result. Playlist rows never send the browser to Suno's CDN.
    image = delivery.read_art(item, SUNO.service, limit=128 * 1024)
    if not image:
        return None
    mime = "webp" if image.startswith(b"RIFF") else "png" if image.startswith(b"\x89PNG") else "jpeg"
    return f"data:image/{mime};base64," + base64.b64encode(image).decode("ascii")


def audio_url(clip):
    for item in clip.get("media_urls") or []:
        if not isinstance(item, dict) or item.get("delivery") != "progressive":
            continue
        url = item.get("url")
        if item.get("content_type") != "m4a-opus" or not delivery.https_url(url):
            continue
        parsed = urlsplit(url)
        if parsed.netloc == CDN and re.fullmatch(
            r"/[0-9]+/clip/" + re.escape(clip["id"]) + r"\.m4a", parsed.path
        ):
            return url
    raise MediaError("no_audio")


def track(clip, limits, album=None, number=None):
    cid = clip.get("id")
    if not isinstance(cid, str) or not re.fullmatch(SUNO_ID, cid, re.ASCII):
        raise MediaError("unavailable")
    # Link-only songs are accessible to guests with the song URL. Never enumerate them in playlists.
    if not public(clip) and (
        album is not None
        or clip.get("is_public") is not False
        or clip.get("is_hidden") is not False
        or clip.get("is_trashed") is not False
    ):
        raise MediaError("source_restricted")
    if clip.get("status") != "complete":
        raise MediaError("unavailable")
    metadata = clip.get("metadata") or {}
    duration = metadata.get("duration") if isinstance(metadata, dict) else None
    if not isinstance(duration, (float, int)) or not 0 < duration <= limits["duration"]:
        raise MediaError("unsupported_duration")
    audio_url(clip)
    link = "https://suno.com/song/" + cid
    tags = naming.tags_for(
        dict(
            id=cid,
            title=clip.get("title"),
            artist=clip.get("display_name") or clip.get("handle"),
            album=album,
            track_number=number,
            genre=metadata.get("tags"),
        ),
        link,
        SUNO.service,
    )
    name = naming.filename(tags, "192 kbps", "mp3")
    audio = dict(format_id="mp3-192", type="mp3", quality="192 kbps", filename=name, requires_job=True)
    plan = dict(output="mp3", filename=name, formats=[{"ext": "m4a", "kind": "audio"}], bitrate=192)
    return dict(
        id=cid,
        service=SUNO.service,
        type="song",
        link=link,
        title=tags["title"],
        artist=tags["artist"],
        duration=duration,
        thumbnail=None if album else artwork(clip),
        is_public=public(clip),
        download_links={"audio": [audio], "video": []},
        _private=dict(id=cid, link=link, duration=duration, tags=tags, plans={"mp3-192": plan}),
    )


def playlist(session, link, limits):
    pid = path_id(link)
    entries = {}
    total = 0
    for page in range(1, MAX_PAGES + 1):
        data = api(session, f"/playlist/{pid}?page={page}")
        if not public(data) or data.get("id") != pid:
            raise MediaError("source_restricted")
        if page == 1:
            title = naming.text(data.get("name")) or pid
            artist = naming.text(data.get("user_display_name") or data.get("user_handle")) or "Suno"
            thumbnail = artwork(data)
            total = data.get("num_total_results") or 0
        batch = data.get("playlist_clips")
        if not isinstance(batch, list) or len(batch) > 100 or not isinstance(total, int):
            raise MediaError("extractor_error")
        previous = len(entries)
        for row in batch:
            clip = row.get("clip") if isinstance(row, dict) else None
            if not isinstance(clip, dict) or not isinstance(clip.get("id"), str):
                continue
            pos = row.get("relative_index")
            if not isinstance(pos, (int, float)) or not math.isfinite(pos):
                pos = len(entries) + 1
            entries.setdefault(clip["id"], (pos, clip))
        if not batch or len(entries) == previous or len(entries) >= (total or float("inf")):
            break
        if not data.get("next_cursor") and ("next_cursor" in data or not total):
            break
    else:
        raise MediaError("output_limit")

    tracks = []
    for _, clip in sorted(entries.values(), key=lambda row: row[0]):
        try:
            tracks.append(track(clip, limits, title, len(tracks) + 1))
        except MediaError:
            continue
    if not tracks:
        raise MediaError("no_audio")
    return dict(
        id=pid,
        service=SUNO.service,
        type="playlist",
        link=link,
        title=title,
        artist=artist,
        thumbnail=thumbnail,
        tracks=tracks,
        total_tracks=len(tracks),
        skipped_tracks=max(total, len(entries)) - len(tracks),
        is_public=True,
        download_links={"audio": [], "video": []},
        _private={},
    )


def playback_cipher(session, cid):
    # Per-clip guest grants stay in this process, including on failures.
    grant = api(
        session, "/mango/rights", {"content_params": {"content_id": cid, "content_type": "clip"}}
    )
    try:
        guest = hashlib.sha256(grant["glt"].encode()).digest()

        def unwrap(field):
            wrapped = base64.b64decode(grant[field], validate=True)
            if len(wrapped) != 12 + 16 + 16:
                raise ValueError
            cipher = AES.new(guest, AES.MODE_GCM, nonce=wrapped[:12])
            cipher.update(cid.encode())
            return cipher.decrypt_and_verify(wrapped[12:-16], wrapped[-16:])

        return AES.new(unwrap("key"), AES.MODE_CTR, nonce=b"", initial_value=unwrap("iv"))
    except (AttributeError, KeyError, TypeError, ValueError):
        raise MediaError("source_restricted") from None


def download(session, clip, spec, emit):
    cipher = playback_cipher(session, clip["id"])
    limit = spec["limits"]["bytes"]
    with session.get(audio_url(clip), stream=True, allow_redirects=False, timeout=(4, 20)) as response:
        check(response)
        size = int(response.headers.get("Content-Length") or 0)
        if size > limit:
            raise MediaError("file_too_large")
        written, last = 0, 0
        with Path("input0.m4a").open("xb") as dest:
            for chunk in response.iter_content(65536):
                written += len(chunk)
                if written > limit or (size and written > size):
                    raise MediaError("file_too_large")
                dest.write(cipher.decrypt(chunk))
                if time.monotonic() - last > 0.6:
                    last = time.monotonic()
                    emit(
                        status="downloading",
                        progress=round(80 * written / size, 1) if size else 0,
                        downloaded_bytes=written,
                        total_bytes=size or None,
                    )
        if not written or (size and written != size):
            raise MediaError("incomplete_download")
    with Path("input0.m4a").open("rb") as file:
        if file.read(8)[4:] != b"ftyp":
            raise MediaError("invalid_media")
    delivery.save_art({"thumbnail": artwork(clip)}, SUNO.service, Path("artwork"))
    emit(done=True)


def run(link, spec, emit):
    try:
        with requests.Session() as session:
            session.trust_env = False
            session.headers.update(
                {
                    "Origin": "https://suno.com",
                    "Referer": "https://suno.com/",
                    "Accept-Encoding": "identity",
                }
            )
            if urlsplit(link).path.startswith("/s/"):
                link = shared_link(session, link)
            session.headers["Referer"] = link
            if urlsplit(link).path.startswith("/playlist/"):
                data = playlist(session, link, spec["limits"])
            else:
                cid = path_id(link)
                clip = api(session, "/clip/" + cid)
                if clip.get("id") != cid or spec.get("id", cid) != cid:
                    raise MediaError("unavailable")
                data = track(clip, spec["limits"])
                if spec.get("formats"):
                    download(session, clip, spec, emit)
                    return
            data["thumbnail"] = preview(data)
            emit(data=data)
    except requests.RequestException:
        raise MediaError("source_unavailable") from None
