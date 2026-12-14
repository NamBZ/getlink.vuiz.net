import base64
import hashlib
import json
import os
import subprocess
from pathlib import Path

import pytest
import requests
from Cryptodome.Cipher import AES

from app import jobs, main, media, providers, suno
from app.config import cfg
from app.models import MediaError
from tests.test_getlink import API, OTHER, submit, work

ONE = "00000000-0000-4000-8000-100000000001"
TWO = "00000000-0000-4000-8000-100000000002"
PID = "00000000-0000-4000-8000-100000000003"
SONG = "https://suno.com/song/" + ONE
PLAYLIST = "https://suno.com/playlist/" + PID
LIMITS = {"duration": 1000, "bytes": 2000000}


def clip(cid):
    return dict(
        id=cid,
        is_public=True,
        status="complete",
        display_name="Artist",
        title="Test/.." + cid[-1],
        metadata={"duration": 1.0},
        audio_url="https://studio-api.prod.suno.com/api/forbidden",
        media_urls=[
            dict(
                delivery="progressive",
                content_type="m4a-opus",
                url=f"https://{suno.CDN}/2/clip/{cid}.m4a",
            )
        ],
    )


def pages(session, path, body=None):
    if path.startswith("/clip/"):
        return clip(path.split("/")[-1])
    assert path.startswith(f"/playlist/{PID}?page=")
    values = [(2, clip(TWO)), (3, clip(PID) | {"is_public": False})]
    if path.endswith("2"):
        values = [(1, clip(ONE)), (4, clip(TWO))]
    return dict(
        id=PID,
        name="Playlist",
        is_public=True,
        num_total_results=4,
        next_cursor="more" if path.endswith("1") else None,
        playlist_clips=[dict(clip=c, relative_index=p) for p, c in values],
    )


@pytest.mark.parametrize(
    "url",
    [
        SONG + "/extra",
        SONG.replace("suno.com", "suno.com.attacker.org"),
        SONG.replace("suno.com", "user@suno.com"),
        "https://suno.com/song/" + "-" * 36,
        "https://suno.com/s/../../",
        "https://suno.com/s/abcd%2f123",
    ],
)
def test_reject_urls(url):
    with pytest.raises(MediaError, match="unsupported_url"):
        providers.normalize(url)


def test_short_link_is_never_followed_off_suno(monkeypatch):
    short = "https://suno.com/s/abcDef0123"
    assert providers.normalize(SONG + "?tracking=1")[1] == SONG

    def redirect(self, url, **kwargs):
        assert url == short and not kwargs["allow_redirects"]
        return response(b"", 302, Location=self.target)

    monkeypatch.setattr(requests.Session, "get", redirect)
    with requests.Session() as session:
        session.target = SONG
        assert suno.shared_link(session, short) == SONG
        for dest in ["http://127.0.0.1/", short, "https://vimeo.com/123"]:
            session.target = dest
            with pytest.raises(MediaError):
                suno.shared_link(session, short)


def test_artwork_is_bounded_and_only_returned_inline(monkeypatch):
    item = clip(ONE) | {"image_url": "https://cdn2.suno.ai/cover.jpeg"}
    monkeypatch.setattr(suno, "api", lambda *args: item)

    def read_art(info, service, limit):
        assert info["thumbnail"] == item["image_url"] and service == "suno.com"
        assert limit <= 128 * 1024
        return b"\xff\xd8\xffthumbnail"

    monkeypatch.setattr(suno.delivery, "read_art", read_art)
    events = []
    suno.run(SONG, {"limits": LIMITS}, lambda **e: events.append(e))
    assert events[0]["data"]["thumbnail"].startswith("data:image/jpeg;base64,")
    assert "cdn2.suno.ai" not in json.dumps(events)
    assert suno.track(item, LIMITS, "Playlist")["thumbnail"] is None
    assert suno.artwork({"image_url": "https://cdn2.suno.ai.evil.example/image.jpg"}) is None


def test_reject_hidden_unavailable_and_mismatched_media():
    item = clip(ONE)
    for change in [
        {"is_public": False},
        {"is_hidden": True},
        {"is_trashed": True},
        {"status": "pending"},
        {"media_urls": []},
        {"metadata": {"duration": 2000}},
    ]:
        with pytest.raises(MediaError):
            suno.track(item | change, LIMITS)
    for change in [
        {"url": "https://127.0.0.1/" + ONE},
        {"url": clip(TWO)["media_urls"][0]["url"]},
        {"delivery": "hls"},
        {"content_type": "video/mp4"},
    ]:
        with pytest.raises(MediaError, match="no_audio"):
            suno.audio_url(item | {"media_urls": [item["media_urls"][0] | change]})


def response(content, status=200, **headers):
    r = requests.Response()
    r.status_code = status
    r._content = content
    r._content_consumed = True
    r.headers.update(headers)
    return r


@pytest.mark.parametrize(("code", "error"), [(403, "source_forbidden"), (429, "source_rate_limited")])
def test_refusal_stops_before_fetching_audio(monkeypatch, code, error):
    def deny(self, method, url, **kwargs):
        assert method == "POST" and url == suno.API + "/mango/rights"
        return response(b"private", code)

    monkeypatch.setattr(requests.Session, "request", deny)
    with pytest.raises(MediaError, match=error):
        suno.download(requests.Session(), clip(ONE), {"limits": LIMITS}, None)


def test_guest_rights_integrity_and_streaming(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    content = b"\0\0\0\x20ftyp" + os.urandom(140000)
    key, iv = os.urandom(16), os.urandom(16)
    guest = "synthetic-test"

    def wrap(value):
        nonce = os.urandom(12)
        cipher = AES.new(hashlib.sha256(guest.encode()).digest(), AES.MODE_GCM, nonce=nonce)
        cipher.update(ONE.encode())
        value, tag = cipher.encrypt_and_digest(value)
        return base64.b64encode(nonce + value + tag).decode()

    grant = {"key": wrap(key), "iv": wrap(iv), "glt": guest}
    encrypted = AES.new(key, AES.MODE_CTR, nonce=b"", initial_value=iv).encrypt(content)

    def request(self, method, url, **kwargs):
        assert not kwargs["allow_redirects"] and kwargs["stream"]
        if method == "POST":
            return response(json.dumps(grant).encode())
        assert url == suno.audio_url(clip(ONE))
        return response(encrypted, **{"Content-Length": str(len(content))})

    monkeypatch.setattr(requests.Session, "request", request)
    events = []
    with requests.Session() as session:
        suno.download(
            session, clip(ONE), {"limits": LIMITS, "output": "mp3"}, lambda **e: events.append(e)
        )
        assert Path("input0.m4a").read_bytes() == content and events[-1] == {"done": True}
        assert guest not in json.dumps(events)
        with pytest.raises(MediaError, match="file_too_large"):
            suno.download(session, clip(ONE), {"limits": {"bytes": 10}}, None)
        with pytest.raises(MediaError, match="source_restricted"):
            suno.playback_cipher(session, TWO)
        grant["iv"] = "invalid"
        with pytest.raises(MediaError, match="source_restricted"):
            suno.playback_cipher(session, ONE)


def mock_source(link, spec=None, directory=None, update=None, tick=None):
    if spec:
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "sine=duration=1",
                "-c:a",
                "libopus",
                "-f",
                "mp4",
                str(directory / "input0.m4a"),
            ],
            check=True,
        )
    elif link == SONG:
        return suno.track(clip(ONE), LIMITS)
    else:
        return suno.playlist(None, link, LIMITS)


@pytest.fixture()
def client(api_client, monkeypatch):
    monkeypatch.setattr(suno, "api", pages)
    monkeypatch.setattr(media, "source", mock_source)
    return api_client


def test_mixed_playlist_uses_each_tracks_conversion_flag(client):
    result = mock_source(PLAYLIST)
    result["tracks"][1]["_private"]["plans"] = {
        "mp3-original": {"output": "mp3", "bitrate": 0, "direct": True}
    }
    main.publish(result, "owner")
    assert result["requires_conversion"] is False
    assert [track["requires_conversion"] for track in result["tracks"]] == [True, False]


def test_handles_are_private_and_scoped(client):
    result = client.post(API + "/extract", json={"url": PLAYLIST}).json()["data"]
    assert result["requires_conversion"] is True
    assert result["skipped_tracks"] == 2
    assert [t["id"] for t in result["tracks"]] == [ONE, TWO]
    assert "_private" not in json.dumps(result) and suno.CDN not in json.dumps(result)
    assert client.get("/info", params={"url": SONG}).status_code == 422
    cached = client.post(API + "/extract", json={"url": PLAYLIST}, headers=OTHER).json()
    assert cached["cached"]
    assert cached["data"]["requires_conversion"] is True
    for old, new in zip(result["tracks"], cached["data"]["tracks"], strict=True):
        assert old["requires_conversion"] is new["requires_conversion"] is True
        assert old["extract_id"] != new["extract_id"]
        assert (
            submit(client, new["extract_id"], action="download", format_id="mp3-192").status_code == 410
        )
    assert "extract_id" not in result
    key = result["tracks"][0]["extract_id"]
    assert submit(client, key, action="download", format_id="mp3-192").status_code == 202


@pytest.mark.parametrize("fmt", ["zip-mp3", "zip-m4a", "m4a-original", "mp4-720", "mp3-320"])
def test_mp3_only(client, fmt):
    info = client.post(API + "/extract", json={"url": SONG}).json()["data"]
    assert [f["format_id"] for f in info["download_links"]["audio"]] == ["mp3-192"]
    assert submit(client, info["extract_id"], action="download", format_id=fmt).status_code == 422
    assert jobs.queue.count == 0


def test_signed_mp3(client):
    info = client.post(API + "/extract", json={"url": SONG}).json()["data"]
    job = submit(client, info["extract_id"], action="download", format_id="mp3-192").json()["data"]
    work()
    status = client.get(API + "/jobs/" + job["job_id"]).json()["data"]
    assert status["status"] == "completed", status
    result = status["result"]
    link = result["download_url"]
    assert client.get(link, headers={"Range": "bytes=0-11"}).status_code == 206
    invalid = link[:-1] + ("0" if link[-1] != "0" else "1")
    assert client.get(invalid).status_code == 403
    assert media.probe(jobs.path_for(job["job_id"], result))["audio"] == "mp3"
    assert not list(cfg.temp.iterdir())


def test_shared_unlisted_song_variants_are_equivalent_and_not_in_public_cache(api_client, monkeypatch):
    short = "https://suno.com/s/abcDefTest001234"
    item = clip(ONE) | {"is_public": False, "is_hidden": False, "is_trashed": False}

    def redirect(self, url, **kwargs):
        assert url == short and not kwargs["allow_redirects"]
        return response(b"", 307, Location=f"/song/{ONE}?sh=abcDefTest001234")

    def extract_suno(link):
        events = []
        suno.run(link, {"limits": LIMITS}, lambda **e: events.append(e))
        return events[0]["data"]

    monkeypatch.setattr(requests.Session, "get", redirect)
    monkeypatch.setattr(suno, "api", lambda *args: item)
    monkeypatch.setattr(media, "source", extract_suno)
    for url in [
        SONG,
        SONG + "?sh=abcDefTest001234",
        short,
        short + "?ref=foo",
        SONG.replace("://", "://www."),
    ]:
        response_data = api_client.post(API + "/extract", json={"url": url}).json()
        assert response_data["cached"] is False
        data = response_data["data"]
        assert data["requires_conversion"] is True
        assert data["is_public"] is False
        assert data["link"] == SONG and data["id"] == ONE
        assert "abcDefTest" not in json.dumps(data)
        assert data["download_links"]["audio"][0]["format_id"] == "mp3-192"
    assert not main.db.keys("outputs:3:suno-*")
    with pytest.raises(MediaError):
        suno.track(item, LIMITS, "Playlist")
