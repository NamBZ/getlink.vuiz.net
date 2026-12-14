"""Parse supported media pages. Never dispatch to the generic URL extractor."""

import re
from dataclasses import dataclass
from urllib.parse import parse_qs, urlsplit

from app.models import MediaError


@dataclass(frozen=True)
class Provider:
    key: str
    service: str
    hosts: tuple[str, ...]
    path: str


YOUTUBE = Provider(
    "Youtube",
    "youtube.com",
    ("www.youtube.com", "youtube.com", "m.youtube.com", "youtu.be", "www.youtu.be"),
    r"/(?:watch|(?:shorts|embed|live)/[\w-]{11})",
)

# Native audio provider. Keep it outside the yt-dlp updater's extractor checks.
SUNO_ID = r"[\da-fA-F]{8}-(?:[\da-fA-F]{4}-){3}[\da-fA-F]{12}"
SUNO = Provider(
    "Suno",
    "suno.com",
    ("suno.com", "www.suno.com"),
    rf"/(?:(?:song|playlist)/{SUNO_ID}|s/[\w-]{{4,64}})",
)

PROVIDERS = (
    YOUTUBE,
    Provider(
        "TikTok", "tiktok.com", ("www.tiktok.com", "tiktok.com", "m.tiktok.com"), r"/@[\w.-]+/video/\d+"
    ),
    Provider(
        "TikTokVM", "tiktok.com", ("vm.tiktok.com", "vt.tiktok.com", "www.tiktok.com"), r"/(?:t/)?\w+"
    ),
    Provider(
        "Instagram",
        "instagram.com",
        ("instagram.com", "www.instagram.com"),
        r"/(?:[\w.]+/)?(?:reels?|p|tv)/[\w-]+",
    ),
    Provider(
        "Facebook",
        "facebook.com",
        ("facebook.com", "www.facebook.com", "m.facebook.com"),
        r"/(?:(?:[\w.-]+/)?videos/(?:[\w.-]+/)?\d+|reel/\d+|watch|video\.php)",
    ),
    Provider(
        "Twitter",
        "x.com",
        ("x.com", "www.x.com", "twitter.com", "www.twitter.com", "mobile.twitter.com"),
        r"/(?:i/web|[\w-]+)/status/\d+(?:/video/\d+)?",
    ),
    Provider(
        "Vimeo", "vimeo.com", ("vimeo.com", "www.vimeo.com", "player.vimeo.com"), r"/(?:video/)?\d+"
    ),
    Provider(
        "Dailymotion",
        "dailymotion.com",
        ("www.dailymotion.com", "dailymotion.com", "dai.ly"),
        r"/(?:video/)?[a-zA-Z0-9_-]+",
    ),
    Provider("Douyin", "douyin.com", ("www.douyin.com", "douyin.com"), r"/video/\d+"),
    Provider(
        "BiliBili",
        "bilibili.com",
        ("www.bilibili.com", "bilibili.com", "m.bilibili.com"),
        r"/video/(?:[Bb][Vv][a-zA-Z0-9]+|[Aa][Vv]\d+)",
    ),
    Provider(
        "Streamable",
        "streamable.com",
        ("streamable.com", "www.streamable.com"),
        r"/(?:[eo]/)?[a-zA-Z0-9]+",
    ),
    Provider("TwitchVod", "twitch.tv", ("twitch.tv", "www.twitch.tv", "m.twitch.tv"), r"/videos/\d+"),
    Provider("TwitchClips", "twitch.tv", ("clips.twitch.tv",), r"/[\w-]+"),
    Provider(
        "TwitchClips",
        "twitch.tv",
        ("twitch.tv", "www.twitch.tv", "m.twitch.tv"),
        r"/(?:[\w-]+/)?clip/[\w-]+",
    ),
    Provider(
        "KickVOD",
        "kick.com",
        ("kick.com", "www.kick.com"),
        r"/[\w-]+/videos/[\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12}",
    ),
    Provider("KickClip", "kick.com", ("kick.com", "www.kick.com"), r"/[\w-]+/clips/clip_[\w-]+"),
    Provider(
        "Pinterest", "pinterest.com", ("pinterest.com", "www.pinterest.com"), r"/pin/(?:[\w-]+--)?\d+"
    ),
    Provider(
        "LBRY",
        "odysee.com",
        ("odysee.com", "www.odysee.com"),
        r"/(?:@[\w.%-]+(?::[a-fA-F0-9]+)?/)?[\w.%-]+:[a-fA-F0-9]+",
    ),
    Provider("TedTalk", "ted.com", ("ted.com", "www.ted.com"), r"/talks/[\w-]+"),
    Provider("VK", "vk.com", ("vk.com", "m.vk.com", "vkvideo.ru", "vk.ru"), r"/(?:video|clip)-?\d+_\d+"),
    Provider("Weibo", "weibo.com", ("weibo.com", "www.weibo.com"), r"/\d+/[a-zA-Z0-9]+"),
    Provider("Weibo", "weibo.com", ("m.weibo.cn",), r"/(?:status|detail)/[a-zA-Z0-9]+"),
    Provider(
        "Niconico",
        "nicovideo.jp",
        ("nicovideo.jp", "www.nicovideo.jp", "sp.nicovideo.jp"),
        r"/(?:shorts|watch)/(?:[a-z]{2})?\d+",
    ),
    Provider("NineGag", "9gag.com", ("9gag.com", "www.9gag.com"), r"/gag/[\w-]+"),
    Provider("Loom", "loom.com", ("loom.com", "www.loom.com"), r"/(?:share|embed)/[\da-f]{32}"),
    Provider(
        "ArchiveOrg", "archive.org", ("archive.org", "www.archive.org"), r"/(?:details|embed)/[\w.-]+"
    ),
    Provider(
        "VideoPress",
        "videopress.com",
        ("videopress.com", "video.wordpress.com"),
        r"/embed/[a-zA-Z0-9]{8}",
    ),
    Provider(
        "BitChute", "bitchute.com", ("bitchute.com", "www.bitchute.com"), r"/(?:video|embed)/[\w-]+"
    ),
    Provider(
        "JWPlatform",
        "jwplayer.com",
        ("content.jwplatform.com", "cdn.jwplayer.com"),
        r"/(?:players|previews|v2/media)/[\w.-]+",
    ),
    Provider(
        "CNN",
        "cnn.com",
        ("www.cnn.com", "edition.cnn.com"),
        r"/(?:\d{4}/\d{2}/\d{2}/[\w-]+/video/[\w.-]+|videos/[\w-]+/\d{4}/\d{2}/\d{2}/[\w.-]+)",
    ),
    Provider("FoxNews", "foxnews.com", ("video.foxnews.com",), r"/v/\d+"),
    Provider(
        "DailyMail",
        "dailymail.co.uk",
        ("www.dailymail.co.uk",),
        r"/(?:video/[\w-]+/video-\d+(?:/[\w-]+\.html)?|embed/video/\d+)",
    ),
    Provider("StreamCZ", "stream.cz", ("www.stream.cz", "stream.cz"), r"/[\w-]+/[\w-]+-\d+"),
    Provider(
        "Weverse",
        "weverse.io",
        ("weverse.io", "www.weverse.io", "m.weverse.io"),
        r"/[\w-]+/live/\d+-\d+",
    ),
    Provider("Bluesky", "bsky.app", ("bsky.app",), r"/profile/[\w.:-]+/post/[a-z0-9]+"),
    Provider(
        "WeverseMedia",
        "weverse.io",
        ("weverse.io", "m.weverse.io", "www.weverse.io"),
        r"/[\w-]+/media/\d+-\d+",
    ),
)


def catalog():
    hosts = {}
    for provider in (*PROVIDERS, SUNO):
        hosts.setdefault(provider.service, set()).update(provider.hosts)
    return [
        {"name": domain.split(".")[0], "service": domain, "hosts": sorted(values)}
        for domain, values in hosts.items()
    ]


def normalize(url):
    try:
        parts = urlsplit(url)
        host = parts.netloc.lower()
        if parts.scheme not in ("http", "https") or re.search(r"[\s\\\x00-\x1f]", url):
            raise ValueError
        path = parts.path.rstrip("/")
        if host in ("youtu.be", "www.youtu.be"):
            path = "/embed" + path
        if host in ("kick.com", "www.kick.com") and re.fullmatch(r"/[\w-]+", path, re.ASCII):
            (clip,) = parse_qs(parts.query, max_num_fields=64).get("clip", [])
            path += "/clips/" + clip
        for item in (*PROVIDERS, SUNO):
            if host not in item.hosts:
                continue
            if not re.fullmatch(item.path, path, re.ASCII):
                continue
            suffix = ""
            if item is SUNO:
                host = "suno.com"
                if not path.startswith("/s/"):
                    path = path.lower()
            elif item is YOUTUBE:
                if path == "/watch":
                    (key,) = parse_qs(parts.query, max_num_fields=64).get("v", [])
                else:
                    key = path.rsplit("/", 1)[1]
                if host.endswith("youtu.be") and not re.fullmatch(r"/[a-zA-Z0-9_-]{11}/?", parts.path):
                    raise ValueError
                if not re.fullmatch(r"[a-zA-Z0-9_-]{11}", key):
                    raise ValueError
                host = "www.youtube.com"
                path = "/watch"
                suffix = "?v=" + key
            elif item.key == "Facebook":
                host = "www.facebook.com"
                if path in ("/watch", "/video.php"):
                    (key,) = parse_qs(parts.query, max_num_fields=64).get("v", [])
                    if not re.fullmatch(r"[0-9]+", key):
                        raise ValueError
                    suffix = "?v=" + key
                elif path.startswith("/reel/"):
                    path = "/watch"
                    suffix = "?v=" + path_id(parts.path)
            elif item.key == "BiliBili":
                host = "www.bilibili.com"
                part = parse_qs(parts.query, max_num_fields=64).get("p", [""])[0]
                if re.fullmatch(r"[0-9]{1,4}", part):
                    suffix = "?p=" + part
            elif item.key == "TikTok":
                host = "www.tiktok.com"
            elif item.key == "TikTokVM":
                if path.startswith("/t/") != (host == "www.tiktok.com"):
                    raise ValueError
            elif item.key == "Dailymotion":
                if path.startswith("/video/") == (host == "dai.ly"):
                    raise ValueError
                host, path = "www.dailymotion.com", "/video/" + path_id(path)
            elif item.key == "TedTalk":
                host = "www.ted.com"
            elif item.key == "Vimeo":
                host, path = "vimeo.com", "/" + path_id(path)
            elif item.key == "Streamable":
                host, path = "streamable.com", "/" + path_id(path)
            return item, "https://" + host + path + suffix
    except ValueError:
        pass
    raise MediaError("unsupported_url")


def path_id(path):
    return path.rstrip("/").rsplit("/", 1)[-1]
