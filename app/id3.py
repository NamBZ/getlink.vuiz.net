"""Write standard ID3v2.3 text, source and front cover frames."""

from mutagen import id3

from app.models import MediaError

FIELDS = {
    "title": id3.TIT2,
    "artist": id3.TPE1,
    "album": id3.TALB,
    "album_artist": id3.TPE2,
    "track": id3.TRCK,
    "disc": id3.TPOS,
    "date": id3.TDRC,
    "genre": id3.TCON,
    "copyright": id3.TCOP,
    "publisher": id3.TPUB,
    "composer": id3.TCOM,
}


def write(path, values, artwork):
    tags = id3.ID3()
    for field, frame in FIELDS.items():
        if values.get(field):
            tags.add(frame(encoding=1, text=values[field]))
    tags.add(id3.COMM(encoding=1, lang="eng", desc="", text=values["comment"]))
    tags.add(id3.WOAS(url=values["source"]))
    tags.add(id3.TXXX(encoding=1, desc="SOURCE", text=values["source"]))
    tags.add(
        id3.APIC(
            encoding=1,
            mime="image/jpeg",
            type=id3.PictureType.COVER_FRONT,
            desc="Cover",
            data=artwork.read_bytes(),
        )
    )
    tags.save(path, v2_version=3)
    verify = id3.ID3(path)
    if not all(verify.getall(k) for k in ("TIT2", "TPE1", "TALB", "APIC")):
        raise MediaError("invalid_metadata")
