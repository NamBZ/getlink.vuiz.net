"""Single public videos only. Keep host aliases explicit and never select Generic."""

import json
import re
from dataclasses import dataclass
from urllib.parse import parse_qs

from app.models import Provider


@dataclass(frozen=True)
class AdultSite(Provider):
    label: str


def site(key, domain, path, *, label=None, aliases=(), extra=()):
    hosts = tuple(h for base in (domain, *aliases) for h in (base, "www." + base))
    return AdultSite(key, domain, (*hosts, *extra), path, label or key)


# Allow slugs with UTF-8 escapes, but not encoded separators or nested escapes.
SLUG = r"(?:[\w.+-]|%(?:20|[89a-fA-F][\da-fA-F]))+"
TITLE = rf"(?:/{SLUG})?"
LOCALES = ("m", "vi", "en", "de", "es", "fr", "it", "pt", "nl", "ru", "ja", "jp", "zh", "cn", "pl")
TXXX = {
    "hclips": "HClips",
    "hdzog": "HDZog",
    "hotmovs": "HotMovs",
    "inporn": "InPorn",
    "privatehomeclips": "PrivateHomeClips",
    "tubepornclassic": "TubePornClassic",
    "txxx": "TXXX",
    "upornia": "Upornia",
    "vjav": "VJAV",
    "vxxx": "VXXX",
    "voyeurhit": "VoyeurHit",
}
TUBE_ALIASES = {"hdzog", "hotmovs", "txxx", "upornia", "vjav", "voyeurhit"}


def localized(domain):
    return tuple(f"{lang}.{domain}" for lang in LOCALES)


SITES = (
    site(
        "PornHub",
        "pornhub.com",
        r"/(?:view_video\.php|video/show|embed/[\da-z]+)",
        label="Pornhub",
        aliases=("pornhub.net", "pornhub.org"),
        extra=localized("pornhub.com"),
    ),
    site("PornHub", "thumbzilla.com", rf"/video/[a-z0-9]+{TITLE}", label="Thumbzilla"),
    site(
        "XVideos",
        "xvideos.com",
        rf"/(?:video(?:\d+|\.[0-9a-z]+){TITLE}|embedframe/[0-9a-z]+)",
        label="XVideos",
        aliases=("xvideos2.com", "xvideos.es"),
        extra=(*localized("xvideos.com"), "flashservice.xvideos.com", "static-hw.xvideos.com"),
    ),
    site(
        "XNXX",
        "xnxx.com",
        rf"/video(?!s(?:/|$))-?[a-z0-9]+{TITLE}",
        aliases=("xnxx3.com",),
        extra=("video.xnxx.com",),
    ),
    site(
        "XHamster",
        "xhamster.com",
        rf"/(?:videos/{SLUG}-[a-zA-Z0-9]+|movies/[a-zA-Z0-9]+/{SLUG}\.html|xembed\.php)",
        label="xHamster",
        aliases=(
            "xhamster.one",
            "xhamster.desi",
            "xhms.pro",
            "xhday.com",
            "xhvid.com",
            "xhamster2.com",
            "xhamster11.com",
            "xhamster26.com",
            "xhamster20.desi",
        ),
        extra=localized("xhamster.com"),
    ),
    site(
        "RedTube",
        "redtube.com",
        r"(?:/\d+)?",
        aliases=("redtube.com.br",),
        extra=(*localized("redtube.com"), "embed.redtube.com"),
    ),
    site("YouPorn", "youporn.com", rf"/(?:watch|embed)/\d+{TITLE}"),
    site(
        "SpankBang",
        "spankbang.com",
        rf"/[a-z0-9]+/(?:video|play|embed){TITLE}{TITLE}",
        extra=localized("spankbang.com"),
    ),
    site("Eporner", "eporner.com", rf"/(?:(?:hd-porn|embed)/|video-)\w+{TITLE}"),
    site("Beeg", "beeg.com", r"/(?:video/)?-?\d+"),
    site(
        "RedGifs",
        "redgifs.com",
        r"/(?:watch|ifr)/[a-zA-Z0-9]+(?:-[\w-]+)?",
        label="RedGIFs",
        extra=("thumbs2.redgifs.com",),
    ),
    site("Iwara", "iwara.tv", rf"/videos?/[a-zA-Z0-9]+{TITLE}", extra=("ecchi.iwara.tv",)),
    site("ManyVids", "manyvids.com", rf"/[Vv]ideo/\d+{TITLE}"),
    site("YouJizz", "youjizz.com", rf"/videos/(?:(?:{SLUG})?-\d+\.html|embed/\d+)"),
    site("AlphaPorno", "alphaporno.com", rf"/videos/{SLUG}"),
    site("DrTuber", "drtuber.com", rf"/(?:video|embed)/\d+{TITLE}", extra=("m.drtuber.com",)),
    site("EroProfile", "eroprofile.com", rf"/m/videos/view/{SLUG}"),
    site(
        "FourTube", "4tube.com", rf"/(?:videos|embed)/\d+{TITLE}", label="4Tube", extra=("m.4tube.com",)
    ),
    site("Fux", "fux.com", rf"/(?:video|embed)/\d+{TITLE}", extra=("m.fux.com",)),
    site("PornTube", "porntube.com", rf"/(?:videos/{SLUG}_|embed/)\d+", extra=("m.porntube.com",)),
    site("PornerBros", "pornerbros.com", rf"/(?:videos/{SLUG}_|embed/)\d+", extra=("m.pornerbros.com",)),
    site("HellPorno", "hellporno.com", rf"/(?:videos|v)/{SLUG}", aliases=("hellporno.net",)),
    site("LoveHomePorn", "lovehomeporn.com", rf"/video/\d+{TITLE}"),
    site(
        "Murrtube",
        "murrtube.net",
        r"/(?:v/[A-Z0-9]{4}|videos/[a-z0-9-]+-[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12})",
    ),
    site("NonkTube", "nonktube.com", rf"/(?:(?:video|embed)/\d+{TITLE}|media/nuevo/embed\.php)"),
    site(
        "NoodleMagazine",
        "noodlemagazine.com",
        r"/watch/-?\d+(?:[_-]\d+)?",
        extra=("adult.noodlemagazine.com",),
    ),
    site("Nuvid", "nuvid.com", rf"/video/\d+{TITLE}", extra=("m.nuvid.com",)),
    site("PeekVids", "peekvids.com", rf"/(?:{SLUG}/{SLUG}/[\w-]+|embed)"),
    site("PlayVids", "playvids.com", rf"/(?:embed/|v/|[a-z]{{2}}/)?[\w-]{{11}}(?:/(?:pc/|sv/)?{SLUG})?"),
    site("PornFlip", "pornflip.com", rf"/(?:(?:embed|sv|v)/)?[\w-]{{11}}(?:/(?:sv/)?{SLUG})?"),
    site("Pornotube", "pornotube.com", rf"/(?:{SLUG}/){{1,3}}video/\d+(?:/{SLUG}){{0,2}}"),
    site("Rule34Video", "rule34video.com", rf"/videos?/\d+{TITLE}"),
    site(
        "Slutload",
        "slutload.com",
        rf"/(?:video/{SLUG}|embed_player|watch)/[\w-]+{TITLE}",
        extra=("mobile.slutload.com",),
    ),
    site("SunPorno", "sunporno.com", rf"/(?:videos|embed)/\d+{TITLE}", extra=("embeds.sunporno.com",)),
    site(
        "TNAFlix", "tnaflix.com", rf"/(?:{SLUG}/{SLUG}/video|video/)\d+", extra=("player.tnaflix.com",)
    ),
    site(
        "EMPFlix",
        "empflix.com",
        rf"/(?:videos/(?:\[[\w-]+\])*{SLUG}-|{SLUG}/{SLUG}/video|video/)\d+(?:\.html)?",
        extra=("player.empflix.com",),
    ),
    site("MovieFap", "moviefap.com", rf"/videos/[0-9a-f]+/{SLUG}\.html"),
    site("PornTop", "porntop.com", rf"/video/\d+{TITLE}"),
    site("XXXYMovies", "xxxymovies.com", rf"/videos/\d+/{SLUG}"),
    site("ZenPorn", "zenporn.com", rf"/video/\d+{TITLE}"),
    *(
        site(
            "Txxx",
            name + ".com",
            rf"/(?:videos?[/-]|embed/)\d+{TITLE}",
            label=label,
            aliases=(name + ".tube",) if name in TUBE_ALIASES else (),
        )
        for name, label in TXXX.items()
    ),
)
HOSTS = {host: entry for entry in SITES for host in entry.hosts}


def normalize(host, path, query, fragment):
    entry = HOSTS[host]
    key = entry.key

    def param(name, pattern=r"\d+"):
        (value,) = parse_qs(query, keep_blank_values=True, max_num_fields=64).get(name, [])
        if not re.fullmatch(pattern, value, re.ASCII):
            raise ValueError
        return value

    if host == "static-hw.xvideos.com":
        if path != "/swf/xv-player.swf":
            raise ValueError
        host, path = "www.xvideos.com", "/embedframe/" + param("id_video", "[a-z0-9]+")
    elif host == "thumbs2.redgifs.com":
        match = re.fullmatch(r"/([a-zA-Z0-9]+)(?:-[\w-]+)?\.mp4", path, re.ASCII)
        if not match:
            raise ValueError
        host, path = "www.redgifs.com", "/watch/" + match[1].lower()
    elif key == "XVideos" and fragment.startswith("quickies/a/"):
        quick = re.fullmatch(r"quickies/a/([0-9a-z]+)", fragment)
        if not quick or not re.fullmatch(r"/(?:(?:profiles|amateur-channels)/)?[\w-]+", path, re.ASCII):
            raise ValueError
        path = "/video" + ("" if quick[1].isdigit() else ".") + quick[1] + "/_"
    if not re.fullmatch(entry.path, path, re.ASCII):
        raise ValueError

    suffix = ""
    if host.startswith("player.") and not path.startswith("/video/"):
        raise ValueError
    if entry.service == "pornhub.com":
        video_id = path.split("/")[-1] if path.startswith("/embed/") else param("viewkey", "[a-z0-9]+")
        host, path, suffix = "www.pornhub.com", "/view_video.php", "?viewkey=" + video_id
    elif key == "RedTube":
        if host == "embed.redtube.com" and not path:
            path = "/" + param("id")
        if not path:
            raise ValueError
        host = "www.redtube.com"
    elif key == "XHamster" and path == "/xembed.php":
        path = "/movies/" + param("video") + "/_.html"
    elif key == "XNXX":
        host = "www.xnxx.com"
        if path.count("/") == 1:
            path += "/"
    elif key == "XVideos" and path.startswith("/embedframe/"):
        host = "www.xvideos.com"
    elif key == "NonkTube" and path.endswith(".php"):
        path = "/embed/" + param("id")
    elif key == "PeekVids" and path == "/embed":
        suffix = "?v=" + param("v", r"[\w-]+")
    elif key == "Nuvid":
        host = "www.nuvid.com"
    elif key in ("NoodleMagazine", "Murrtube"):
        host = entry.service
    elif key == "HellPorno":
        host = "hellporno.net" if path.startswith("/v/") else "hellporno.com"
    elif key == "SunPorno":
        host = "embeds.sunporno.com" if path.startswith("/embed/") else "www.sunporno.com"
    elif key in ("TNAFlix", "EMPFlix") and path.startswith("/video/"):
        host, path = "www." + entry.service, "/category/clip/video" + path.split("/")[-1]
    return entry, "https://" + host + path + suffix


def manifest():
    """Export the same allowlist for the Laravel router and its support dialog."""
    return {
        site.service: {"label": site.label, "hosts": site.hosts, "path": site.path}
        for site in sorted(SITES, key=lambda s: s.label.lower())
    }


if __name__ == "__main__":
    print(json.dumps(manifest(), indent=2))
