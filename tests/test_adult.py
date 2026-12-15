"""Exercise real native extractor matching with synthetic, offline video IDs."""

import subprocess

import pytest
from yt_dlp import YoutubeDL
from yt_dlp.extractor import get_info_extractor
from yt_dlp.networking import Request

from app import adult, delivery, extractor, formats, main, media, providers
from app.models import MediaError
from tests.test_getlink import API, fake_info, submit, work

CASES = {
    "pornhub.com": "/view_video.php?viewkey=ph123abc",
    "thumbzilla.com": "/video/abc123/title",
    "xvideos.com": "/video.a12/title",
    "xnxx.com": "/video-abc12/title",
    "xhamster.com": "/videos/title-xh123",
    "redtube.com": "/12345",
    "youporn.com": "/watch/1234/title",
    "spankbang.com": "/ab1/video/title",
    "eporner.com": "/video-abc1/title",
    "beeg.com": "/video/-12345",
    "redgifs.com": "/watch/demo",
    "iwara.tv": "/video/abc123",
    "manyvids.com": "/Video/12345/title",
    "youjizz.com": "/videos/title-123.html",
    "alphaporno.com": "/videos/title",
    "drtuber.com": "/video/123/title",
    "eroprofile.com": "/m/videos/view/title",
    "4tube.com": "/videos/123/title",
    "fux.com": "/video/123/title",
    "porntube.com": "/videos/title_123",
    "pornerbros.com": "/embed/123",
    "hellporno.com": "/videos/title",
    "lovehomeporn.com": "/video/123/title",
    "murrtube.net": "/v/D123",
    "nonktube.com": "/video/123/title",
    "noodlemagazine.com": "/watch/-123_456",
    "nuvid.com": "/video/123",
    "peekvids.com": "/pc/title/test01",
    "playvids.com": "/v/ABC01234567",
    "pornflip.com": "/v/ABC01234567",
    "pornotube.com": "/test/watch/video/123",
    "rule34video.com": "/video/123/title",
    "slutload.com": "/watch/abc123",
    "sunporno.com": "/videos/123",
    "tnaflix.com": "/category/title/video123",
    "empflix.com": "/videos/title-123.html",
    "moviefap.com": "/videos/abc123/title.html",
    "porntop.com": "/video/123/title",
    "xxxymovies.com": "/videos/123/title",
    "zenporn.com": "/video/123/title",
    **{name + ".com": "/videos/123/title" for name in adult.TXXX},
}
LIMITS = dict(height=2160, bytes=10_000_000, duration=120, retries=0)


@pytest.mark.parametrize(("domain", "path"), CASES.items())
def test_native_single_video(domain, path):
    provider, link = providers.normalize("http://" + domain + path + "#tracking")
    assert isinstance(provider, adult.AdultSite)
    assert provider.service == domain
    assert link.startswith("https://") and "#" not in link
    assert providers.normalize(link) == (provider, link)
    ie = get_info_extractor(provider.key)
    assert ie.working() and ie.suitable(link) and ie.ie_key() != "Generic"


@pytest.mark.parametrize(
    ("url", "target"),
    [
        (
            "vi.pornhub.com/view_video.php?ref=x&viewkey=abc123&x=1",
            "www.pornhub.com/view_video.php?viewkey=abc123",
        ),
        ("pornhub.org/embed/abc123", "www.pornhub.com/view_video.php?viewkey=abc123"),
        ("xnxx.com/video-abc123/", "www.xnxx.com/video-abc123/"),
        ("vi.xhamster.com/xembed.php?video=123", "vi.xhamster.com/movies/123/_.html"),
        ("xvideos.com/profiles/demo#quickies/a/12345", "xvideos.com/video12345/_"),
        ("static-hw.xvideos.com/swf/xv-player.swf?id_video=123", "www.xvideos.com/embedframe/123"),
        ("embed.redtube.com/?id=123&tracking=x", "www.redtube.com/123"),
        ("thumbs2.redgifs.com/Demo-mobile.mp4", "www.redgifs.com/watch/demo"),
        ("nonktube.com/media/nuevo/embed.php?id=123", "nonktube.com/embed/123"),
        ("peekvids.com/embed?v=demo_1", "peekvids.com/embed?v=demo_1"),
        ("player.tnaflix.com/video/123", "www.tnaflix.com/category/clip/video123"),
        ("txxx.tube/video-123/", "txxx.tube/video-123"),
        ("www.eporner.com/hd-porn/abc123/title/?ref=1", "www.eporner.com/hd-porn/abc123/title"),
        ("m.spankbang.com/2dd/play/demo+title/1234/", "m.spankbang.com/2dd/play/demo+title/1234"),
    ],
)
def test_aliases(url, target):
    provider, canonical = providers.normalize("https://" + url)
    assert canonical == "https://" + target
    assert get_info_extractor(provider.key).suitable(canonical)
    assert providers.normalize(canonical) == (provider, canonical)


@pytest.mark.parametrize(
    "url",
    [
        "evil.spankbang.com/abc/video/test",
        "www.pornhub.com.evil.test/embed/abc",
        "www.xvideos.com:443/video123/test",
        "user@redtube.com/123",
        "redtube.com/?id=1",
        "www.pornhub.com/view_video.php?viewkey=abc&viewkey=def",
        "pornhub.com/view_video.php?viewkey=abc%26bad",
        "pornhub.com/users/sample",
        "xvideos.com/profiles/sample",
        "xvideos.com/videos/",
        "xnxx.com/videos/",
        "xnxx.com/videos/latest",
        "youporn.com/watch/123/%2Fother",
        "youporn.com/watch/123/..",
        "spankbang.com/abc/playlist/demo",
        "redgifs.com/users/demo",
        "redgifs.com/watch/demo/other",
        "www.youporn.com/playlist/123",
        "www.xnxx.com/video-123/%252f",
        "www.xhamster.com/users/test",
        "www.pornhubpremium.com/view_video.php?viewkey=abc",
        "www.eporner.com/search/demo",
        "www.privatetest.example/videos/123",
        "txxx.com/videos/123/https:%2f%2foffsite.test",
        "manyvids.com/Profile/123",
        "murrtube.net/v/12",
        "iwara.tv/playlist/123",
    ],
)
def test_reject_nonvideo_and_ambiguous_urls(url):
    with pytest.raises(MediaError, match="unsupported_url"):
        providers.normalize("https://" + url)


def test_catalog_and_no_shared_cache(api_client, monkeypatch):
    assert set(adult.manifest()) == set(CASES)
    assert len(adult.HOSTS) == sum(len(s.hosts) for s in adult.SITES)
    catalog = {r["service"]: r for r in api_client.get(API + "/providers").json()["data"]}
    for domain, site in adult.manifest().items():
        assert catalog[domain]["hosts"] == sorted(site["hosts"])
    monkeypatch.setattr(delivery, "inspect_media", lambda _: "job")
    monkeypatch.setattr(media, "source", fake_info)
    for owner in ("one", "two"):
        response = api_client.post(
            API + "/extract",
            json={"url": "https://www.youporn.com/watch/123/"},
            headers={"X-Getlink-Owner": owner},
        ).json()
        assert not response["cached"]
        data = response["data"]
        assert data["service"] == "youporn.com" and data["download_links"]["audio"] == []
        assert data["download_links"]["video"][0]["requires_job"]
    assert not main.db.keys("outputs:3:social-*")
    assert (
        submit(api_client, data["extract_id"], action="download", format_id="mp4-360").status_code == 410
    )


@pytest.mark.parametrize(
    "raw,code",
    [
        ({"id": "123", "availability": "premium_only"}, "source_restricted"),
        ({"id": "123", "availability": "needs_auth"}, "source_restricted"),
        ({"id": "123", "is_private": True}, "source_restricted"),
        ({"id": "123", "_type": "url", "url": "https://other.test/video"}, "unavailable"),
        ({"id": "123", "_type": "playlist", "entries": []}, "unavailable"),
    ],
)
def test_fail_closed_before_processing(monkeypatch, raw, code):
    def extract(self, url, *, ie_key, process, download):
        assert ie_key == "YouPorn" and not process and not download
        return raw

    monkeypatch.setattr(YoutubeDL, "extract_info", extract)
    with pytest.raises(MediaError, match=code):
        extractor.run({"limits": LIMITS, "link": "https://youporn.com/watch/123"})


def test_legacy_requests_only_upgrade_scheme():
    request = Request("http://www.eporner.com/xhr/video/123", headers={"Accept": "application/json"})
    assert extractor.https_request(request).url == "https://www.eporner.com/xhr/video/123"
    assert request.headers["Accept"] == "application/json"
    assert extractor.https_request("http://example.test/foo") == "https://example.test/foo"


def test_silent_clip_is_scoped_to_redgifs(api_client, monkeypatch):
    def source(link):
        return formats.metadata(
            {
                "title": "Example",
                "id": "demo",
                "duration": 1,
                "formats": [
                    {
                        "format_id": "hd",
                        "ext": "mp4",
                        "protocol": "https",
                        "height": 360,
                        "url": "https://media.test/a.mp4",
                        "acodec": "none",
                        "vcodec": "h264",
                    }
                ],
            },
            LIMITS,
            *providers.normalize(link),
        )

    monkeypatch.setattr(media, "source", source)
    with pytest.raises(MediaError, match="no_audio"):
        source("https://www.youporn.com/watch/123")
    data = api_client.post(API + "/extract", json={"url": "https://www.redgifs.com/watch/demo"}).json()[
        "data"
    ]
    row = data["download_links"]["video"][0]
    assert row["has_audio"] is False and row["requires_job"]
    job = submit(api_client, data["extract_id"], action="download", format_id=row["format_id"]).json()[
        "data"
    ]

    def download(link, spec, directory, update, tick):
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "color=size=64x64:duration=1",
                "-an",
                str(directory / "input0.mp4"),
            ],
            check=True,
            timeout=15,
        )

    monkeypatch.setattr(media, "source", download)
    work()
    state = api_client.get(API + "/jobs/" + job["job_id"]).json()["data"]
    assert state["status"] == "completed" and state["result"]["audio_codec"] is None
