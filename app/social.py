"""Anonymous social video pages, called only in the isolated HTTPS extractor."""

import json
import re
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

import requests

from app.delivery import https_url
from app.models import MediaError
from app.providers import SHORT, normalize, path_id

CDNS = {
    "facebook.com": ("fbcdn.net", "facebook.com"),
    "threads.com": ("cdninstagram.com", "fbcdn.net", "threads.com"),
    "tumblr.com": ("tumblr.com",),
    "linkedin.com": ("licdn.com",),
    "snapchat.com": ("sc-cdn.net", "snapchat.com", "snap.com"),
}
MAX_PAGE = 6 * 1024 * 1024
PAGE_HEADERS = {
    "User-Agent": "VuizBot/1.0 (+https://vuiz.net/getlink/video)",
    "Accept": "text/html",
    "Accept-Language": "en-US,en;q=0.8",
}


def allowed(url, domains):
    return https_url(url) and any(
        urlsplit(url).hostname == d or urlsplit(url).hostname.endswith("." + d) for d in domains
    )


def get_page(url, domains):
    with requests.Session() as session:
        session.trust_env = False
        for _ in range(5):
            if not https_url(url) or urlsplit(url).hostname not in domains:
                raise MediaError("unsupported_url")
            with session.get(
                url, headers=PAGE_HEADERS, stream=True, allow_redirects=False, timeout=8
            ) as response:
                if response.is_redirect:
                    url = urljoin(url, response.headers["Location"])
                    continue
                if response.status_code in (401, 403):
                    raise MediaError("source_restricted")
                if response.status_code == 429:
                    raise MediaError("source_rate_limited")
                if response.status_code != 200:
                    raise MediaError("unavailable")
                if any(
                    segment in urlsplit(url).path.split("/")
                    for segment in ("login", "login_required", "authwall", "checkpoint")
                ):
                    raise MediaError("source_restricted")
                body = bytearray()
                for chunk in response.iter_content(65536):
                    if len(body) + len(chunk) > MAX_PAGE:
                        raise MediaError("output_limit")
                    body.extend(chunk)
                return body.decode("utf-8", "replace")
    raise MediaError("unavailable")


def expand(provider, url):
    with requests.Session() as session:
        session.trust_env = False
        for _ in range(5):
            with session.get(
                url, headers=PAGE_HEADERS, allow_redirects=False, timeout=8, stream=True
            ) as response:
                if not response.is_redirect:
                    raise MediaError("unavailable")
                url = urljoin(url, response.headers["Location"])
            if not https_url(url):
                raise MediaError("unsupported_url")
            parts = urlsplit(url)
            if (
                parts.hostname == "api.pinterest.com"
                and provider.key == "PinShare"
                and parts.path.startswith("/url_shortener/")
            ):
                continue
            if provider.key == "DouyinShort" and parts.hostname in (
                "www.iesdouyin.com",
                "www.douyin.com",
            ):
                video = re.fullmatch(r"/share/video/(\d+)/?", parts.path)
                if video:
                    url = "https://www.douyin.com/video/" + video[1]
            target, canonical = normalize(url)
            if target.service != provider.service:
                raise MediaError("unsupported_url")
            if target not in SHORT:
                return target, canonical
    raise MediaError("unavailable")


class PublicPage(HTMLParser):
    def __init__(self):
        super().__init__()
        self.meta = {}
        self.sources = []
        self.documents = []
        self.structured = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "meta" and attrs.get("content"):
            name = attrs.get("property") or attrs.get("name")
            self.meta.setdefault(name, attrs["content"])
            if name in ("og:video", "og:video:url", "og:video:secure_url", "twitter:player:stream"):
                self.sources.append(attrs["content"])
        if tag in ("video", "source") and attrs.get("src"):
            self.sources.append(attrs["src"])
        if tag == "script":
            self.structured = attrs.get("type") in ("application/json", "application/ld+json")

    def handle_endtag(self, tag):
        if tag == "script":
            self.structured = False

    def handle_data(self, data):
        if self.structured:
            try:
                self.documents.append(json.loads(data))
            except (ValueError, RecursionError):
                pass


def objects(root):
    stack = [root]
    while stack:
        value = stack.pop()
        if isinstance(value, dict):
            yield value
            stack.extend(reversed(value.values()))
        elif isinstance(value, list):
            stack.extend(reversed(value))


def thread_video(post):
    # Related posts and replies are also present in the page, but are not part of this post.
    info = post.get("text_post_app_info")
    inline = info.get("linked_inline_media") if isinstance(info, dict) else None
    parts = [post, *(post.get("carousel_media") or []), inline]
    for part in parts:
        if not isinstance(part, dict):
            continue
        user = part.get("user")
        if part.get("is_private") or isinstance(user, dict) and user.get("is_private"):
            raise MediaError("source_restricted")
        versions = [
            v
            for v in part.get("video_versions") or []
            if isinstance(v, dict) and allowed(v.get("url"), CDNS["threads.com"])
        ]
        if versions:
            return max(versions, key=lambda v: v.get("height") or 0)["url"]
    return None


def parse_page(provider, link, html):
    page = PublicPage()
    page.feed(html)
    page.close()
    service = provider.service
    item_id = path_id(urlsplit(link).path)
    urls = []
    thumbnail = page.meta.get("og:image")
    title = page.meta.get("og:title")
    for obj in objects(page.documents):
        if obj.get("@type") == "VideoObject" and service != "threads.com":
            urls.append(obj.get("contentUrl"))
            title = title or obj.get("name")
        if service == "threads.com" and obj.get("code") == item_id:
            urls.append(thread_video(obj))
        if service == "facebook.com" and item_id in (str(obj.get("id")), str(obj.get("story_id"))):
            for media in (obj, *objects([obj.get("attachments"), obj.get("media")])):
                urls.extend(
                    media.get(k)
                    for k in (
                        "browser_native_hd_url",
                        "playable_url_quality_hd",
                        "browser_native_sd_url",
                        "playable_url",
                    )
                )
    for candidate in urls + page.sources:
        if not allowed(candidate, CDNS[service]):
            continue
        if service == "tumblr.com" and not urlsplit(candidate).path.endswith(".mp4"):
            continue
        return {
            "id": item_id,
            "title": title or f"{provider.key} {item_id}",
            "description": page.meta.get("og:description"),
            "thumbnail": thumbnail if allowed(thumbnail, CDNS[service]) else None,
            # Page-bound CDN links can work on the extractor but fail on a different client.
            # Supply the original page when fetching in the worker and omit the URL from results.
            "formats": [
                {
                    "format_id": "public",
                    "url": candidate,
                    "ext": "mp4",
                    "protocol": "https",
                    "http_headers": {"Referer": link},
                }
            ],
        }
    raise MediaError("unavailable")


def public_video(provider, link):
    hosts = set(provider.hosts)
    url = link
    if provider.service == "tumblr.com":
        _, blog, post = urlsplit(link).path.split("/")
        hosts.add(blog + ".tumblr.com")
        url = f"https://{blog}.tumblr.com/post/{post}"
    html = get_page(url, hosts)
    return parse_page(provider, link, html)
