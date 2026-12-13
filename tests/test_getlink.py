import os
import subprocess
import time
from urllib.parse import quote, urlsplit

import fakeredis
import pytest
from fastapi.testclient import TestClient
from mutagen.id3 import ID3
from rq import Queue, SimpleWorker
from rq.serializers import JSONSerializer
from rq.timeouts import TimerDeathPenalty
from yt_dlp.extractor import get_info_extractor

from app import cleanup, delivery, extractor, formats, jobs, main, media, naming, providers
from app.config import cfg
from app.models import MediaError

ID = "YE7VzlLtp-4"
URL = "https://youtu.be/" + ID
API = "/api/v1"
HEADERS = {"Authorization": "Bearer " + cfg.api_key.get_secret_value(), "X-Getlink-Owner": "one"}
OTHER = {"X-Getlink-Owner": "two"}


def fake_info(link):
    def fmt(fid, ext, video, audio):
        return {
            "format_id": fid,
            "url": "https://test.googlevideo.com/videoplayback",
            "ext": ext,
            "protocol": "https",
            "vcodec": video,
            "acodec": audio,
            "height": 360 if video else None,
            "abr": 128,
            "filesize": 4096,
        }

    raw = {
        "id": ID,
        "artist": "Mỹ Tâm",
        "album": "Album thử",
        "release_year": 2024,
        "track_number": 2,
        "genre": "Pop",
        "title": "Video thử",
        "duration": 1,
        "formats": [
            fmt("18", "mp4", "h264", "aac"),
            fmt("137", "mp4", "h264", "none"),
            fmt("140", "m4a", None, "aac"),
        ],
    }
    raw["formats"][1]["height"] = 1080
    return formats.metadata(
        raw, dict(height=2160, bytes=1048576, duration=7200), *providers.normalize(link)
    )


@pytest.fixture()
def client(tmp_path, monkeypatch):
    db = fakeredis.FakeRedis()
    queue = Queue("media", connection=db, serializer=JSONSerializer)
    for module in (main, jobs):
        monkeypatch.setattr(module, "db", db)
        monkeypatch.setattr(module, "queue", queue)
    monkeypatch.setattr(cfg, "data_dir", tmp_path)
    monkeypatch.setattr(media, "source", fake_info)
    with TestClient(main.app, headers=HEADERS) as client:
        yield client


def extract(client):
    return client.post(API + "/extract", json={"url": URL}).json()["data"]["extract_id"]


def submit(client, key, **options):
    return client.post(API + "/jobs", json={"extract_id": key, **options})


def work():
    worker = SimpleWorker([jobs.queue], connection=jobs.db, serializer=JSONSerializer)
    worker.death_penalty_class = TimerDeathPenalty
    worker.work(burst=True, logging_level="WARNING")


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost",
        "https://music.youtube.com/watch?v=" + ID,
        "https://soundcloud.com/artist/track",
        "https://www.mixcloud.com/user/show/",
        "https://artist.bandcamp.com/track/song",
        "https://www.twitch.tv/videos",
        "https://www.reddit.com/r/videos/",
        "https://www.loom.com/share/folder/997db4db046f43e5912f10dc5f817b5c",
        "https://www.linkedin.com.evil.example/feed/update/urn:li:activity:123",
        "https://youtube.com.invalid/watch?v=" + ID,
        "file:///etc/hosts",
        "http://youtube.com@127.0.0.1/watch?v=" + ID,
        URL + "/more",
        "https://youtu.be:8080/" + ID,
        "https://youtube.com/watch?v=" + ID + "&v=" + ID,
        "https://youtube.com/playlist?list=foo",
    ],
)
def test_rejects_bad_sources(url):
    with pytest.raises(MediaError):
        providers.normalize(url)


def test_normalization():
    assert providers.normalize("https://youtube.com/watch?v=" + ID + "&list=extra")[1].endswith(
        "v=" + ID
    )
    assert providers.normalize("https://youtube.com/shorts/" + ID + "?si=abc")[1].endswith("v=" + ID)
    assert providers.normalize(URL)[1].endswith("v=" + ID)
    for ip in ("127.0.0.1", "169.254.169.254", "::1", "::ffff:192.168.0.1"):
        with pytest.raises(PermissionError):
            extractor.network_guard("socket.connect", (None, (ip, 443)))


def test_auth_cache_and_legacy(client):
    assert client.get(API + "/health").is_success
    assert client.get("/", follow_redirects=False).is_redirect
    assert client.get("/", params={"url": URL}, headers={"Authorization": ""}).status_code == 401
    assert client.get(API + "/stats", headers={"Authorization": ""}).status_code == 401
    result = client.post(API + "/extract", json={"url": URL}).json()
    assert not result["cached"]
    legacy = client.get("/info", params={"url": URL}).json()
    assert legacy["cached"] and legacy["info"]["durationSeconds"] == 1
    assert legacy["downloads"]["audio"][0]["bitrate"] == 320000
    assert "_private" not in result["data"]
    assert list(legacy["downloads"]) == ["video", "audio"]
    for group in legacy["downloads"].values():
        for fmt in group:
            assert fmt["type"] in ("mp4", "mp3") and fmt["has_audio"]
            assert "url" not in fmt and fmt["requires_job"]
            assert fmt["filename"].endswith("." + fmt["type"])
    assert "googlevideo" not in str(legacy)
    assert legacy["extract_id"] != result["data"]["extract_id"]
    assert client.get("/", params={"url": URL}).json()["downloads"] == legacy["downloads"]
    invalid = client.post(API + "/extract", json={"url": URL, "proxy": "bad"})
    assert invalid.status_code == 422


def test_change_extractor_refreshes_cache_without_invalidating_tickets(client, monkeypatch):
    first = extract(client)
    assert client.post(API + "/extract", json={"url": URL}).json()["cached"]
    monkeypatch.setattr(main.ytdlp_update, "active_version", lambda: "2099.1.10")
    assert client.get(API + "/stats").json()["data"]["yt_dlp_version"] == "2099.1.10"
    assert not client.post(API + "/extract", json={"url": URL}).json()["cached"]
    assert submit(client, first, action="download", format_id="mp4-1080").status_code == 202


def test_job_security_and_cancel(client, monkeypatch):
    key = extract(client)
    assert submit(client, key, action="download", format_id="../foo").status_code == 422
    assert submit(client, key, action="download", format_id="2").status_code == 422
    assert (
        submit(client, key, action="merge", video_format_id="140", audio_format_id="137").status_code
        == 422
    )
    assert submit(client, key, action="convert", output="m4a").status_code == 422
    assert submit(client, key, action="download", format_id="140").status_code == 422
    opts = {"action": "download", "format_id": "mp4-360"}
    assert client.post(API + "/jobs", json={"extract_id": key, **opts}, headers=OTHER).status_code == 410
    monkeypatch.setattr(cfg, "job_max_per_user", 1)
    response = submit(client, key, **opts)
    assert response.status_code == 202
    job = response.json()["data"]
    path = API + "/jobs/" + job["job_id"]
    assert job["status"] == "queued" and job["queue_position"] == 1
    assert submit(client, key, **opts).json()["data"]["job_id"] == job["job_id"]
    assert submit(client, key, action="convert", output="mp3").status_code == 429
    assert client.get(path, headers=OTHER).status_code == 404
    assert client.delete(path, headers=OTHER).status_code == 404
    assert client.delete(path).json()["data"]["status"] == "cancelled"
    assert jobs.queue.count == 0
    assert client.get(path).json()["data"]["status"] == "cancelled"
    assert submit(client, key, **opts).status_code == 202


@pytest.mark.parametrize("x_accel", [False, True])
@pytest.mark.parametrize(
    ("destination", "site"),
    [("audio", "cross-site"), ("video", "same-site"), ("audio", None), ("object", "cross-site")],
)
def test_signed_file_rejects_foreign_embeds(client, monkeypatch, x_accel, destination, site):
    monkeypatch.setattr(cfg, "x_accel", x_accel)
    job_id = "a" * 32
    expires = int(time.time()) + 60
    link = f"{API}/files/{job_id}?expires={expires}&token={jobs.signature(job_id, expires)}"
    headers = {"Sec-Fetch-Dest": destination, "Range": "bytes=0-3"}
    if site:
        headers["Sec-Fetch-Site"] = site
    for method in ("GET", "HEAD"):
        response = client.request(method, link, headers=headers)
        assert response.status_code == 403
        assert "x-accel-redirect" not in response.headers
        if method == "GET":
            assert response.json()["error"] == "embedding_forbidden"


@pytest.mark.parametrize(
    ("options", "ext"),
    [
        ({"action": "download", "format_id": "mp4-1080"}, "mp4"),
        ({"action": "download", "format_id": "mp4-360"}, "mp4"),
        ({"action": "convert", "output": "mp3", "bitrate": 128}, "mp3"),
        ({"action": "download", "format_id": "mp3-320"}, "mp3"),
    ],
)
def test_real_media_job(client, monkeypatch, options, ext):
    def mock_download(link, spec, directory, update, tick):
        for index, fmt in enumerate(spec["formats"]):
            tick()
            args = ["ffmpeg", "-v", "error"]
            if fmt["kind"] != "audio":
                args.extend(["-f", "lavfi", "-i", "color=size=64x64:duration=1"])
            if fmt["kind"] != "silent":
                args.extend(["-f", "lavfi", "-i", "sine=frequency=600:duration=1"])
            subprocess.run(
                [*args, str(directory / f"input{index}.{fmt['ext']}")], check=True, timeout=15
            )
            update({"status": "downloading", "progress": 60})
        if options.get("action") == "convert":
            subprocess.run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=c=red:s=128x128",
                    "-frames:v",
                    "1",
                    "-f",
                    "image2",
                    "-c:v",
                    "mjpeg",
                    str(directory / "artwork"),
                ],
                check=True,
                timeout=15,
            )

    job = submit(client, extract(client), **options).json()["data"]
    monkeypatch.setattr(media, "source", mock_download)
    work()
    path = API + "/jobs/" + job["job_id"]
    result = client.get(path).json()["data"]
    assert result["status"] == "completed" and result["progress"] == 100
    assert result["result"]["processing_seconds"] > 0
    assert result["result"]["processing_mode"] == ("mp3" if ext == "mp3" else "remux")
    link = result["result"]["download_url"]
    name = result["result"]["filename"]
    assert name.endswith("." + ext)
    encoded = quote(name, safe="")
    parsed = urlsplit(link)
    assert parsed.path == f"{API}/files/{job['job_id']}/{encoded}"
    legacy = parsed._replace(path=f"{API}/files/{job['job_id']}").geturl()
    fallback = name.replace("Mỹ Tâm - Video thử", "My Tam - Video thu")
    disposition = f"attachment; filename=\"{fallback}\"; filename*=UTF-8''{encoded}"
    navigation = {
        "Sec-Fetch-Site": "same-site",
        "Sec-Fetch-Dest": "document",
        "Sec-Fetch-Mode": "navigate",
    }
    for response, expected in [
        (client.get(link, headers=navigation), 200),
        (client.get(legacy), 200),
        (client.head(link), 200),
        (client.get(link, headers={"Range": "bytes=0-3"}), 206),
    ]:
        assert response.status_code == expected
        assert response.headers["cross-origin-resource-policy"] == "same-origin"
        assert response.headers["content-disposition"] == disposition
    assert client.get(link.replace(encoded, "wrong.mp3")).status_code == 403
    with monkeypatch.context() as patch:
        patch.setattr(cfg, "x_accel", True)
        accelerated = client.head(link)
        assert accelerated.headers["content-disposition"] == disposition
        assert accelerated.headers["x-accel-redirect"] == f"/_media/{job['job_id']}.{ext}"
    playback = {"Sec-Fetch-Site": "same-origin", "Sec-Fetch-Dest": "audio" if ext == "mp3" else "video"}
    assert client.get(link, headers=playback).status_code == 200
    assert client.get(link, headers={**playback, "Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert client.get(link[:-1] + ("1" if link[-1] != "1" else "0")).status_code == 403
    file = next(cfg.downloads.iterdir())
    assert result["result"]["filename"].startswith("[vuiz.net] Mỹ Tâm - Video thử [")
    tracks = media.probe(file)
    if ext == "mp3":
        tags = ID3(file)
        assert tags.version[1] == 3
        assert str(tags["TIT2"]) == "Video thử" and str(tags["TPE1"]) == "Mỹ Tâm"
        assert str(tags["TALB"]) == "Album thử" and str(tags["TDRC"]) == "2024"
        assert str(tags["TCON"]) == "Pop" and str(tags["TRCK"]) == "2"
        assert tags.getall("APIC")[0].data.startswith(bytes.fromhex("ffd8"))
        assert tags.getall("APIC")[0].type == 3 and tracks["audio"] == "mp3"
    else:
        assert tracks["audio"] == "aac" and tracks["video"] == "h264"
    past = time.time() - cfg.file_ttl - 10
    os.utime(file, (past, past))
    cleanup.cleanup()
    assert not file.exists()
    assert client.get(path).json()["data"]["status"] == "expired"
    assert client.get(link).status_code == 410


def test_safe_failure(client, monkeypatch):
    attempts = []

    def fail(*args):
        attempts.append(True)
        raise MediaError("source_unavailable")

    monkeypatch.setattr(cfg, "job_max_retries", 1)
    job = submit(client, extract(client), action="convert", output="mp3").json()["data"]
    monkeypatch.setattr(media, "source", fail)
    work()
    status = client.get(API + "/jobs/" + job["job_id"]).json()["data"]
    assert status["status"] == "failed" and status["error"] == "source_unavailable"
    assert len(attempts) == 2
    assert not list(cfg.temp.iterdir())


def test_source_error_redaction():
    assert (
        extractor.source_error("HTTP Error 403: https://example.org/?key=secret") == "source_forbidden"
    )
    assert extractor.source_error("Sign in to continue") == "source_restricted"
    assert extractor.source_error("HTTP Error 429") == "source_rate_limited"
    assert extractor.source_error("Timed out") == "source_unavailable"


def test_expiration_and_storage_limit(client, monkeypatch):
    key = extract(client)
    monkeypatch.setattr(cfg, "min_free_space_mb", 10**12)
    job = submit(client, key, action="download", format_id="mp3-192").json()["data"]
    work()
    status = client.get(API + "/jobs/" + job["job_id"]).json()["data"]
    assert status["error"] == "insufficient_storage"
    expires = int(time.time()) - 1
    path = API + "/files/" + job["job_id"]
    token = jobs.signature(job["job_id"], expires)
    assert client.get(path, params={"token": token, "expires": expires}).status_code == 410


def test_running_cancel_stops_processing(client, monkeypatch):
    job = submit(client, extract(client), action="download", format_id="mp3-192").json()["data"]
    job_id = job["job_id"]

    def interrupted(key, formats, directory, update, tick):
        update({"status": "downloading", "progress": 25})
        assert jobs.state(jobs.fetch(job_id))["progress"] == 25
        (directory / "140.m4a.part").write_bytes(b"partial")
        jobs.cancel(jobs.fetch(job_id))
        tick()
        pytest.fail("Worker continued after cancellation")

    monkeypatch.setattr(media, "source", interrupted)
    work()
    assert jobs.fetch(job_id).return_value() == {"status": "cancelled"}
    assert not list(cfg.temp.iterdir())
    assert not list(cfg.downloads.iterdir())


def test_expiring_media_cache_and_untrusted_formats():
    data = fake_info(URL)
    fmt = data["download_links"]["audio"][0]
    fmt["url"] = "https://cdn.example.com/audio.mp3?expire=" + str(int(time.time()) + 65)
    assert 0 < delivery.cache_lifetime(data, 300) <= 5
    assert not delivery.https_url("https://video.googlevideo.com@localhost/path")
    assert not delivery.https_url("https://127.0.0.1/v")
    with pytest.raises(MediaError, match="unsupported_duration"):
        formats.validate_duration({"duration": 7201}, {"duration": 7200})


@pytest.mark.parametrize(
    ("url", "key"),
    [
        ("https://vm.tiktok.com/abc123/", "TikTokVM"),
        ("https://www.tiktok.com/@example/video/1234567890123456789", "TikTok"),
        ("https://www.instagram.com/reel/example/", "Instagram"),
        ("https://facebook.com/reel/123456789/", "Facebook"),
        ("https://x.com/user/status/1234", "Twitter"),
        ("https://vimeo.com/12345", "Vimeo"),
        ("https://dai.ly/x12345", "Dailymotion"),
        ("https://www.douyin.com/video/123456", "Douyin"),
        ("https://www.bilibili.com/video/BV1xx411c7mD/?p=2", "BiliBili"),
        ("https://streamable.com/a12bc3", "Streamable"),
        ("https://www.twitch.tv/videos/6528877", "TwitchVod"),
        ("https://clips.twitch.tv/FaintLightGullWholeWheat", "TwitchClips"),
        ("https://www.twitch.tv/riotgames/clip/FaintLightGullWholeWheat", "TwitchClips"),
        ("https://kick.com/xqc/videos/01a0251f-ef48-702d-9289-d66922da0e84", "KickVOD"),
        ("https://kick.com/mxddy/clips/clip_01GYXVB5Y8PWAPWCWMSBCFB05X", "KickClip"),
        ("https://www.pinterest.com/pin/664281013778109217/", "Pinterest"),
        ("https://odysee.com/@gardeningincanada:b/plants-i-will-never-grow-again.-the:e", "LBRY"),
        (
            "https://www.ted.com/talks/candace_parker_how_to_break_down_barriers_and_not_accept_limits",
            "TedTalk",
        ),
        ("https://vk.com/video-77521_162222515", "VK"),
        ("https://weibo.com/7827771738/N4xlMvjhI", "Weibo"),
        ("https://m.weibo.cn/status/123456789", "Weibo"),
        ("https://www.nicovideo.jp/watch/sm9", "Niconico"),
        ("https://9gag.com/gag/ae5Ag7B", "NineGag"),
        ("https://www.loom.com/share/43d05f362f734614a2e81b4694a3a523", "Loom"),
        ("https://archive.org/details/Cops1922", "ArchiveOrg"),
        ("https://videopress.com/embed/kUJmAcSf", "VideoPress"),
        ("https://www.bitchute.com/video/UGlrF9o9b-Q/", "BitChute"),
        ("https://content.jwplatform.com/players/nPripu9l-ALJ3XQCI.js", "JWPlatform"),
        (
            "https://www.cnn.com/2024/05/31/sport/video/jadon-sancho-borussia-dortmund-champions-league-exclusive-spt-intl",
            "CNN",
        ),
        ("https://video.foxnews.com/v/6320653836112", "FoxNews"),
        (
            "https://www.dailymail.co.uk/video/tvshowbiz/video-1295863/The-Mountain-appears-sparkling-water-ad-Heavy-Bubbles.html",
            "DailyMail",
        ),
        (
            "https://www.stream.cz/tajemno/znicehonic-jim-skrz-strechu-prolitnul-zahadny-predmet-badatele-vse-objasnili-64147267",
            "StreamCZ",
        ),
        ("https://weverse.io/billlie/live/0-107323480", "Weverse"),
        ("https://bsky.app/profile/bsky.app/post/3l3vgf77uco2g", "Bluesky"),
        ("https://weverse.io/billlie/media/4-116372884", "WeverseMedia"),
        ("https://kick.com/mxddy?clip=clip_01GYXVB5Y8PWAPWCWMSBCFB05X", "KickClip"),
    ],
)
def test_extractors(url, key):
    provider, canonical = providers.normalize(url)
    assert provider.key == key
    assert get_info_extractor(key).suitable(canonical)
    assert providers.normalize(canonical) == (provider, canonical)


@pytest.mark.parametrize(
    "change",
    [
        {"url": "https://cdn.example.org/song.mp3?ip=192.0.2.1"},
        {"url": "https://cdn.example.org/song.mp3?token=secret"},
        {"url": "https://foo.googlevideo.com/song.mp3"},
        {"http_headers": {"Cookie": "secret"}},
        {"http_headers": {"Referer": "https://example.org"}},
        {"is_ip_bound": True},
        {"protocol": "m3u8_native"},
        {"cookies": "secret"},
    ],
)
def test_restricted_files_are_never_direct(change):
    assert not delivery.candidate(
        {"protocol": "https", "url": "https://cdn.example.org/song.mp3", **change}, {}
    )


def test_direct_getlink(client, monkeypatch):
    info = {
        "id": "example",
        "title": "Song",
        "artist": "An",
        "duration": 1,
        "formats": [
            {
                "format_id": "m",
                "vcodec": "none",
                "acodec": "mp3",
                "ext": "mp3",
                "abr": 128,
                "protocol": "https",
                "url": "https://cdn.example.org/file.mp3",
            },
            {
                "format_id": "v",
                "vcodec": "avc1",
                "acodec": "mp4a",
                "ext": "mp4",
                "height": 360,
                "protocol": "https",
                "url": "https://cdn.example.org/file.mp4",
            },
        ],
    }
    monkeypatch.setattr(delivery, "inspect_media", lambda fmt: "direct")
    monkeypatch.setattr(
        media,
        "source",
        lambda url: formats.metadata(
            info, dict(duration=10, height=900, bytes=10000), *providers.normalize(url)
        ),
    )
    out = client.post(API + "/extract", json={"url": URL}).json()["data"]
    assert jobs.queue.count == 0
    links = out["download_links"]
    for group, ext in (("video", "mp4"), ("audio", "mp3")):
        (entry,) = links[group]
        assert entry["url"].endswith("." + ext) and not entry["requires_job"]
        assert entry["filename"].startswith("[vuiz.net] ")
    other = client.post(API + "/extract", json={"url": "https://vimeo.com/12345"}).json()["data"]
    assert not other["download_links"]["audio"]
    assert other["download_links"]["video"][0]["requires_job"] is False
    assert submit(client, other["extract_id"], action="convert", output="mp3").status_code == 422
    assert submit(client, other["extract_id"], action="download", format_id="mp3-192").status_code == 422
    assert jobs.queue.count == 0
    monkeypatch.setattr(delivery, "inspect_media", lambda fmt: "job")
    restricted = client.post(API + "/extract", json={"url": "https://youtu.be/dQw4w9WgXcQ"}).json()[
        "data"
    ]
    assert all(
        f["requires_job"] and not f.get("url") for g in restricted["download_links"].values() for f in g
    )


def test_no_silent_video():
    raw = {
        "id": "1",
        "title": "bad",
        "duration": 5,
        "formats": [
            {
                "format_id": "2",
                "height": 720,
                "vcodec": "avc1",
                "acodec": "none",
                "ext": "mp4",
                "protocol": "https",
                "url": "https://cdn.example.org/a.mp4",
            }
        ],
    }
    with pytest.raises(MediaError, match="no_audio"):
        formats.metadata(raw, dict(duration=10, height=1000, bytes=10000), *providers.normalize(URL))


def test_download_disposition_preserves_unicode_and_uses_safe_ascii_fallback():
    name = naming.filename({"artist": "Đen", "title": "Đi về nhà; 100%20 #1"}, "320 kbps", "mp3")
    header = naming.content_disposition(name)
    assert header.isascii()
    assert header.startswith('attachment; filename="[vuiz.net] Den - Di ve nha')
    assert header.endswith("filename*=UTF-8''" + quote(name, safe=""))
    assert "%20" not in header.split("filename*=")[0]
    assert header.count(";") == 2


def test_safe_name():
    name = naming.filename({"artist": "Lan / Anh", "title": "Mùa: hè? " + "ê" * 200}, "320 kbps", "mp3")
    assert len(name.encode()) < 240 and not any(c in name for c in "/:?")
    assert name.endswith(" [320 kbps].mp3")


def test_cdn_cookies_are_never_forwarded(monkeypatch):
    observed = {}

    class Response:
        status_code = 206
        headers = {"Content-Type": "audio/mpeg"}

        def __enter__(self):
            self.raw = self
            return self

        def __exit__(self, *args):
            pass

        def read(self, size):
            assert size == 4096
            return b"ID3" + bytes(4093)

    def get(session, url, **options):
        observed.update(options)
        assert not session.cookies and not session.trust_env
        return Response()

    monkeypatch.setattr(delivery.requests.Session, "get", get)
    sample = {"url": "https://cdn.example.org/song.mp3", "ext": "mp3"}
    assert delivery.inspect_media(sample) == "direct"
    assert observed["allow_redirects"] is False and observed["stream"]
    assert set(observed["headers"]) == {"Range", "Accept-Encoding"}
    Response.status_code = 403
    assert delivery.inspect_media(sample) == "job"


def test_streamable_canned_link_and_mp4_header(tmp_path):
    url = f"https://cdn-cf-west.streamable.com/a.mp4?Expires={int(time.time()) + 900}&Signature=a&Key-Pair-Id=b"
    fmt = {"url": url, "protocol": "https", "ext": "mp4", "cookies": "optional", "vcodec": "h264"}
    assert delivery.candidate(fmt, {})
    assert not delivery.candidate({**fmt, "url": url + "&Policy=unknown"}, {})
    for audio in (False, True):
        file = tmp_path / f"test{audio}.mp4"
        cmd = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=s=64x64:d=1"]
        if audio:
            cmd.extend(["-f", "lavfi", "-i", "sine=duration=1"])
        subprocess.run([*cmd, "-movflags", "+faststart", str(file)], check=True, timeout=10)
        assert delivery.mp4_tracks(file.read_bytes(), fmt) == ("direct" if audio else "silent")
        assert float(delivery.mp4_metadata(file.read_bytes())["format"]["duration"]) == pytest.approx(
            1, abs=0.1
        )


def test_duration_probe_respects_limits(monkeypatch):
    url = "https://cdn.example.org/clip.mp4"
    calls = []

    def duration(value):
        calls.append(value)
        return 15.0

    monkeypatch.setattr(delivery, "mp4_duration", duration)
    clip = {"formats": [{"url": url, "ext": "mp4", "protocol": "https"}]}
    with pytest.raises(MediaError, match="unsupported_duration"):
        formats.validate_duration({**clip, "is_live": True}, {"duration": 20})
    with pytest.raises(MediaError, match="no_audio"):
        formats.validate_duration({"formats": [{"acodec": "none", "ext": "mp4"}]}, {"duration": 20})
    assert not calls
    with pytest.raises(MediaError, match="unsupported_duration"):
        formats.validate_duration(clip, {"duration": 10})
    formats.validate_duration(clip, {"duration": 20})
    assert clip["duration"] == 15.0 and calls == [url, url]


def test_unlabeled_silent_source_needs_separate_audio(monkeypatch):
    video = {
        "format_id": "v",
        "ext": "mp4",
        "height": 720,
        "protocol": "https",
        "url": "https://cdn.example.org/video.mp4",
    }
    raw = {"id": "1", "title": "Clip", "duration": 5, "formats": [video]}
    limits = dict(duration=10, height=1000, bytes=10000)
    monkeypatch.setattr(delivery, "inspect_media", lambda f: "silent")
    with pytest.raises(MediaError, match="no_audio"):
        formats.metadata(raw, limits, *providers.normalize(URL))
    raw["formats"].append(
        {
            "format_id": "a",
            "ext": "m4a",
            "protocol": "https",
            "url": "https://cdn.example.org/sound.m4a",
        }
    )
    result = formats.metadata(raw, limits, *providers.normalize(URL))
    (choice,) = result["download_links"]["video"]
    assert choice["requires_job"] and "url" not in choice
    plans = result["_private"]["plans"]
    assert [f["id"] for f in plans["mp4-720"]["formats"]] == ["v", "a"]
    assert [f["id"] for f in plans["mp3-192"]["formats"]] == ["a"]


def test_catalog_video_only(client):
    catalog = client.get(API + "/providers").json()["data"]
    assert len(catalog) == 30
    assert not {p["service"] for p in catalog} & {"soundcloud.com", "mixcloud.com", "bandcamp.com"}
    assert all("music.youtube.com" not in p["hosts"] for p in catalog)
    other = client.post(API + "/extract", json={"url": "https://streamable.com/a12bc3"}).json()["data"]
    assert other["download_links"]["video"] and not other["download_links"]["audio"]
    assert submit(client, other["extract_id"], action="download", format_id="mp4-360").status_code == 202
    assert submit(client, other["extract_id"], action="convert", output="mp3").status_code == 422


def test_hls_missing_duration_requires_complete_playlist(monkeypatch):
    playlist = b"#EXTM3U\n#EXTINF:5.3,\na.ts\n#EXTINF:4.7,\nb.ts\n"
    info = {"formats": [{"url": "https://cdn.example.org/v.m3u8", "protocol": "m3u8_native"}]}
    monkeypatch.setattr(delivery, "read_sample", lambda url, limit: ("", playlist))
    with pytest.raises(MediaError, match="unsupported_duration"):
        formats.validate_duration(info, {"duration": 10})
    playlist += b"#EXT-X-ENDLIST\n"
    with pytest.raises(MediaError, match="unsupported_duration"):
        formats.validate_duration(info, {"duration": 9})
    formats.validate_duration(info, {"duration": 10})
    assert info["duration"] == 10
    playlist = playlist.replace(b"5.3", b"invalid")
    assert delivery.hls_duration("https://cdn.example.org/v.m3u8") is None


def test_prefer_copyable_sources_for_video_without_changing_mp3():
    template = {"url": "https://cdn.example.com/media", "protocol": "http_dash_segments"}
    video = {**template, "ext": "mp4", "height": 2160, "acodec": "none"}
    audio = {**template, "ext": "webm", "vcodec": "none"}
    raw = {
        "id": "1",
        "title": "Clip",
        "duration": 6,
        "formats": [
            {**video, "format_id": "old", "vcodec": "vp8", "tbr": 10000},
            {**video, "format_id": "av1", "vcodec": "av01.0.12M.08", "tbr": 9000},
            {**audio, "format_id": "opus", "acodec": "opus", "abr": 160},
            {**audio, "format_id": "aac", "acodec": "mp4a.40.2", "abr": 128, "ext": "mp4"},
        ],
    }
    data = formats.metadata(raw, dict(height=2160, bytes=10000, duration=100), *providers.normalize(URL))
    plans = data["_private"]["plans"]
    assert [f["id"] for f in plans["mp4-2160"]["formats"]] == ["av1", "aac"]
    assert plans["mp3-192"]["formats"][0]["id"] == "opus"


@pytest.mark.parametrize(
    "encoder, audio, policy, expected, mode",
    [
        ("libaom-av1", "aac", "auto", "av1", "remux"),
        ("libvpx-vp9", "aac", "auto", "vp9", "remux"),
        ("libx265", "aac", "auto", "hevc", "remux"),
        ("libvpx-vp9", "libopus", "auto", "vp9", "encode_audio"),
        ("libvpx-vp9", "aac", "h264", "h264", "encode_video"),
        ("mpeg4", "aac", "auto", "h264", "encode_video"),
    ],
)
def test_mp4_render_preserves_compatible_streams(
    tmp_path, monkeypatch, encoder, audio, policy, expected, mode
):
    monkeypatch.setattr(cfg, "mp4_video_mode", policy)
    ext = "webm" if encoder == "libvpx-vp9" else "mp4"
    audio_ext = "webm" if audio == "libopus" else "m4a"
    args = ["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i"]
    video_args = ["-x265-params", "pools=1:log-level=error"] if encoder == "libx265" else []
    subprocess.run(
        [
            *args,
            "testsrc2=s=96x64:r=6:d=1",
            "-c:v",
            encoder,
            "-threads",
            "1",
            *video_args,
            str(tmp_path / ("input0." + ext)),
        ],
        check=True,
        timeout=20,
    )
    subprocess.run(
        [*args, "sine=duration=1", "-c:a", audio, str(tmp_path / ("input1." + audio_ext))],
        check=True,
        timeout=10,
    )
    spec = {"formats": [{"ext": ext}, {"ext": audio_ext}], "duration": 1, "output": "mp4"}
    events = []
    output, details = media.render(spec, tmp_path, events.append, lambda: None)
    assert details == {"video_codec": expected, "audio_codec": "aac", "processing_mode": mode}
    assert {e["processing_mode"] for e in events} == {mode}
    assert media.probe(output)["video"] == expected
    subprocess.run(
        ["ffmpeg", "-v", "error", "-xerror", "-i", str(output), "-f", "null", "-"],
        check=True,
        timeout=10,
    )


@pytest.mark.parametrize("error", ["process_failed", "cancelled", "file_too_large", "timeout"])
def test_only_failed_mux_retries_as_h264(tmp_path, monkeypatch, error):
    source = {"video": "av1", "audio": "aac", "container": "mp4"}
    monkeypatch.setattr(cfg, "mp4_video_mode", "auto")
    monkeypatch.setattr(
        media, "probe", lambda path: {**source, "video": "h264"} if path.stem == "result" else source
    )
    attempts = []

    def execute(command, *_):
        attempts.append(command[command.index("-c:v") + 1])
        if len(attempts) == 1:
            raise MediaError(error)

    monkeypatch.setattr(media, "execute", execute)
    spec = {"formats": [{"ext": "mp4"}], "duration": 1, "output": "mp4"}
    if error == "process_failed":
        _, details = media.render(spec, tmp_path, lambda e: None, lambda: None)
        assert attempts == ["copy", "libx264"]
        assert details["processing_mode"] == "encode_video"
    else:
        with pytest.raises(MediaError, match=error):
            media.render(spec, tmp_path, lambda e: None, lambda: None)
        assert attempts == ["copy"]
