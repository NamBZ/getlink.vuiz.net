import json
import subprocess

import pytest
import requests
from yt_dlp.extractor import get_info_extractor

from app import delivery, formats, media, providers, social
from app.models import MediaError
from tests.test_getlink import API, submit, work

LIMITS = dict(height=2160, bytes=10_000_000, duration=120)
X = "https://x.com/name/status/123"
THREADS = "https://www.threads.com/@demo/post/ABC_123"


@pytest.mark.parametrize(
    ("path", "key"),
    [
        ("www.snapchat.com/@demo/spotlight/ABC_XYZ", "SnapchatSpotlight"),
        ("snapchat.com/spotlight/ABC_XYZ", "SnapchatSpotlight"),
        ("www.linkedin.com/posts/name_subject-activity-123456-ABcd/", "LinkedIn"),
        ("linkedin.com/feed/update/urn%3Ali%3Aactivity%3A123/", "LinkedIn"),
        ("www.linkedin.com/feed/update/urn:li:ugcPost:123/", "LinkedInShare"),
        ("www.tumblr.com/demo/12345/title", "TumblrPost"),
        ("www.tumblr.com/blog/view/demo/12345", "TumblrPost"),
        ("demo.tumblr.com/post/12345/title", "TumblrPost"),
        ("www.threads.net/@demo/post/ABC_123/", "Threads"),
        ("threads.com/t/ABC_123", "Threads"),
        ("facebook.com/stories/112233/456/", "FacebookStory"),
        ("www.instagram.com/stories/demo/12345/", "InstagramStory"),
        ("instagram.com/stories/highlights/12345/", "InstagramStory"),
        ("instagram.com/tv/ABCDE/", "Instagram"),
        ("twitter.com/demo/status/123/photo/1", "Twitter"),
        ("vn.pinterest.com/pin/12345/sent/", "Pinterest"),
    ],
)
def test_social_urls(path, key):
    provider, url = providers.normalize("https://" + path + "?tracking=bogus")
    assert provider.key == key and "tracking" not in url
    assert providers.normalize(url) == (provider, url)
    if provider in providers.PROVIDERS:
        assert get_info_extractor(key).suitable(url)


@pytest.mark.parametrize(
    "path",
    [
        "www.tumblr.com.evil.example/name/123",
        "one.two.tumblr.com/post/123",
        "www.tumblr.com/name/no-id",
        "www.linkedin.com/feed/",
        "pin.it/../foo",
        "www.snapchat.com/add/demo",
        "threads.net/@foo",
        "www.threads.com/@a/post/../b",
        "instagram.com/stories/../123",
        "www.facebook.com/stories/../12",
    ],
)
def test_invalid_pages(path):
    with pytest.raises(MediaError):
        providers.normalize("https://" + path)


def redirect(url):
    res = requests.Response()
    res.status_code = 302
    res.headers["Location"] = url
    res._content_consumed = True
    return res


@pytest.mark.parametrize(
    ("short", "steps", "key"),
    [
        (
            "pin.it/abcd",
            ["api.pinterest.com/url_shortener/abcd/redirect/", "www.pinterest.com/pin/1234/sent/?abc=1"],
            "Pinterest",
        ),
        ("lnkd.in/abc", ["www.linkedin.com/feed/update/urn:li:activity:1234/"], "LinkedIn"),
        ("www.threads.com/share/ABC", ["www.threads.com/@demo/post/abcd"], "Threads"),
        ("www.facebook.com/share/v/ABC", ["www.facebook.com/reel/123"], "Facebook"),
        ("v.douyin.com/ABC", ["www.iesdouyin.com/share/video/123/"], "Douyin"),
    ],
)
def test_short_links(monkeypatch, short, steps, key):
    hops = iter(steps)

    def get(self, url, **kwargs):
        assert not kwargs["allow_redirects"] and not self.trust_env
        return redirect("https://" + next(hops))

    monkeypatch.setattr(requests.Session, "get", get)
    item, link = social.expand(*providers.normalize("https://" + short))
    assert item.key == key and providers.normalize(link) == (item, link)


@pytest.mark.parametrize(
    "url",
    [
        "https://127.0.0.1/",
        "https://www.threads.net/@demo/post/abc",
        "https://www.pinterest.com/demo/board/",
        "http://www.pinterest.com/pin/123/",
    ],
)
def test_short_links_never_follow_other_destinations(monkeypatch, url):
    def get(self, link, **kwargs):
        assert link == "https://pin.it/code"
        return redirect(url)

    monkeypatch.setattr(requests.Session, "get", get)
    with pytest.raises(MediaError, match="unsupported_url"):
        social.expand(*providers.normalize("https://pin.it/code"))


def test_threads_selects_only_linked_post():
    other = {"code": "OTHER", "video_versions": [{"url": "https://v.cdninstagram.com/wrong.mp4"}]}
    url = "https://v.cdninstagram.com/clip.mp4"
    post = {"code": "ABC_123", "carousel_media": [{}, {"video_versions": [{"url": url}]}]}

    def read(data):
        html = '<script type="application/json">' + json.dumps(data) + "</script>"
        return social.parse_page(*providers.normalize(THREADS), html)

    assert read([other, post])["formats"][0]["url"] == url
    info = read([other, post]) | {"duration": 10}
    output = formats.metadata(info, LIMITS, *providers.normalize(THREADS))
    assert output["download_links"]["video"][0]["requires_job"]
    assert url not in json.dumps(output)
    with pytest.raises(MediaError):
        read([other])
    with pytest.raises(MediaError, match="source_restricted"):
        read([post | {"user": {"is_private": True}}])


def test_public_metadata_limits_hosts_and_handles_story_attachments():
    blog = providers.normalize("https://demo.tumblr.com/post/123")
    html = '<meta property="og:video" content="https://va.media.tumblr.com/post.mp4?a=1&amp;b=2">'
    assert social.parse_page(*blog, html)["formats"][0]["url"].endswith("?a=1&b=2")
    with pytest.raises(MediaError):
        social.parse_page(*blog, html.replace("tumblr.com", "tumblr.com.evil.example"))
    link = providers.normalize("https://facebook.com/stories/123/456/")
    obj = {
        "id": "456",
        "attachments": [{"media": {"browser_native_hd_url": "https://v.fbcdn.net/demo.mp4"}}],
    }
    html = '<script type="application/json">' + json.dumps(obj) + "</script>"
    assert social.parse_page(*link, html)["formats"][0]["url"] == "https://v.fbcdn.net/demo.mp4"


def sample(fid, url, **kwargs):
    return (
        dict(
            format_id=fid, url=url, ext="mp4", height=720, protocol="https", vcodec="h264", acodec="aac"
        )
        | kwargs
    )


def test_same_height_watermark_variants_have_distinct_download_plans(monkeypatch):
    monkeypatch.setattr(delivery, "inspect_media", lambda fmt: "job")
    raw = {
        "id": "123",
        "duration": 10,
        "formats": [
            sample("play", "https://cdn.test/play.mp4"),
            sample("download", "https://cdn.test/wm.mp4", format_note="watermarked"),
        ],
    }
    data = formats.metadata(raw, LIMITS, *providers.normalize("https://www.tiktok.com/@user/video/123"))
    assert {f["format_id"]: f["watermark"] for f in data["download_links"]["video"]} == {
        "mp4-720": False,
        "mp4-720-wm": True,
    }
    assert data["_private"]["plans"]["mp4-720-wm"]["formats"][0]["id"] == "download"


def test_worker_refresh_can_probe_an_unlabeled_tweet_video(monkeypatch):
    url = "https://video.twimg.com/tweet_video/demo.mp4?tag=1"
    monkeypatch.setattr(delivery, "mp4_duration", lambda link: 0.95 if link == url else None)
    raw = {"formats": [{"url": url}]}
    formats.validate_duration(raw, LIMITS, allow_silent=True)
    assert raw["duration"] == 0.95


def test_animated_post_renders_an_actual_signed_gif(api_client, monkeypatch):
    def source(link, spec=None, directory=None, update=None, tick=None):
        if not spec:
            fmt = sample("anim", "https://video.twimg.com/tweet_video/demo.mp4", acodec="none")
            return formats.metadata(
                dict(id="123", duration=1, formats=[fmt]), LIMITS, *providers.normalize(link)
            )
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "testsrc2=size=96x64:duration=1",
                "-an",
                str(directory / "input0.mp4"),
            ],
            check=True,
            timeout=15,
        )

    monkeypatch.setattr(media, "source", source)
    data = api_client.post(API + "/extract", json={"url": X}).json()["data"]
    assert data["requires_conversion"] is True
    assert data["download_links"]["video"][0]["mimeType"] == "image/gif"
    assert (
        submit(api_client, data["extract_id"], action="download", format_id="mp4-720").status_code == 422
    )
    job = submit(api_client, data["extract_id"], action="download", format_id="gif").json()["data"]
    work()
    result = api_client.get(API + "/jobs/" + job["job_id"]).json()["data"]
    assert result["status"] == "completed", result
    file = api_client.get(result["result"]["download_url"])
    assert file.headers["content-type"] == "image/gif" and file.content.startswith(b"GIF89a")
