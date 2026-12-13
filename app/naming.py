"""Metadata and UTF-8 filenames shared by direct and processed downloads."""

import re
import unicodedata
from urllib.parse import quote


def text(value):
    if isinstance(value, (list, tuple)):
        value = ", ".join(str(v) for v in value if v)
    return " ".join(str(value or "").replace("\x00", "").split())[:512]


def tags_for(raw, link, service):
    title = text(raw.get("track") or raw.get("title") or raw["id"])
    artist = re.sub(
        r" - Topic$",
        "",
        text(
            raw.get("artist")
            or raw.get("artists")
            or raw.get("creator")
            or raw.get("uploader")
            or raw.get("channel")
            or service
        ),
    )
    album = text(raw.get("album")) or title
    date = text(raw.get("release_date") or raw.get("release_year") or raw.get("upload_date"))
    if re.fullmatch(r"\d{8}", date):
        date = f"{date[:4]}-{date[4:6]}-{date[6:]}"
    result = dict(
        title=title,
        artist=artist,
        album=album,
        album_artist=text(raw.get("album_artist")) or artist,
        date=date,
        genre=text(raw.get("genre") or raw.get("genres") or raw.get("categories")),
        track=text(raw.get("track_number")),
        disc=text(raw.get("disc_number")),
        composer=text(raw.get("composer")),
        copyright=text(raw.get("license")),
        publisher=text(raw.get("label") or raw.get("publisher") or service),
        source=link,
        comment=text(raw.get("description")) or link,
    )
    return {k: v for k, v in result.items() if v}


def content_disposition(name: str) -> str:
    # Keep the plain filename first for download managers that do not read filename*.
    plain = unicodedata.normalize("NFD", name.replace("đ", "d").replace("Đ", "D"))
    plain = plain.encode("ascii", "ignore").decode("ascii")
    plain = re.sub(r'[\x00-\x1f\x7f\\/:*?"<>|;%]+', " ", plain)
    fallback = " ".join(plain.split())
    encoded = quote(name, safe="")
    return f"attachment; filename=\"{fallback}\"; filename*=UTF-8''{encoded}"


def filename(tags, quality, ext, video_title=None):
    title = text(video_title) or tags["title"]
    artist = tags["artist"]
    if not title.casefold().startswith(artist.casefold() + " - "):
        title = f"{artist[:70]} - {title}"
    title = unicodedata.normalize("NFC", title)
    title = re.sub(r'[\x00-\x1f\x7f\\/:*?"<>|\u202a-\u202e\u2066-\u2069]+', " ", title)
    title = re.sub(r"\s+", " ", title).strip(". ")
    title = re.sub(r"\.(mp[34]|m4a|webm|mov|wav)$", "", title, flags=re.I)
    title = title.encode("utf-8")[:190].decode("utf-8", "ignore").rstrip(". -") or "Vuiz"
    if re.match(r"(?i)^(con|prn|aux|nul|com\d|lpt\d)(?:\.|$)", title):
        title = "_" + title
    return f"[vuiz.net] {title} [{quality}].{ext}"
