import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory, TemporaryFile

from app import id3, ytdlp_update
from app.config import cfg
from app.models import MediaError

# Stream copy avoids decoding and re-encoding every frame, especially for 4K.
MP4_COPY_CODECS = {"h264", "av1", "vp9", "hevc"}
RETRY_AS_H264 = {"process_failed", "invalid_media", "invalid_mp4", "incomplete_download"}


def execute(command, timeout, tick, line, *, cwd=None, payload=None, extractor_version=None):
    """Run a bounded child. Poll even when the child is silent or the network stalls."""
    deadline = time.monotonic() + timeout
    env = {k: v for k, v in os.environ.items() if k not in ("API_KEY", "REDIS_URL")}
    env["PYTHONPATH"] = str(Path(__file__).resolve().parent.parent)
    if ytdlp_update.installed(extractor_version):
        env["PYTHONPATH"] += os.pathsep + str(ytdlp_update.ROOT / extractor_version)
    # Independent handles let the child keep appending while the parent reads progress.
    with TemporaryDirectory() as temp:
        log = Path(temp) / "progress"
        with log.open("wb") as out, log.open("rb") as stream, TemporaryFile() as stdin:
            if payload:
                stdin.write(json.dumps(payload).encode())
                stdin.seek(0)
            with subprocess.Popen(
                command,
                cwd=cwd,
                env=env,
                stdin=stdin,
                stdout=out,
                stderr=subprocess.DEVNULL,
                start_new_session=os.name == "posix",
            ) as child:
                try:
                    pending = b""
                    while True:
                        tick()
                        if time.monotonic() > deadline:
                            raise MediaError("timeout")
                        done = child.poll() is not None
                        if os.fstat(out.fileno()).st_size > 8 * 1024 * 1024:
                            raise MediaError("output_limit")
                        lines = (pending + stream.read()).split(b"\n")
                        pending = lines.pop()
                        for chunk in lines:
                            line(chunk.decode("utf-8").strip())
                        if done:
                            if child.returncode:
                                raise MediaError("process_failed")
                            return
                        time.sleep(0.25)
                finally:
                    if child.poll() is None:
                        if os.name == "posix":
                            try:
                                os.killpg(child.pid, signal.SIGKILL)
                            except ProcessLookupError:
                                pass
                        else:
                            child.kill()


def source(link, spec=None, directory=None, update=None, tick=lambda: None):
    event = {}
    selected = ytdlp_update.for_job(spec.get("extractor_version") if spec else None)

    def consume(line):
        if line.startswith("{"):
            nonlocal event
            event = json.loads(line)
            if "error" in event:
                raise MediaError(event["error"])
            if update and "status" in event:
                update(event)

    limits = dict(
        duration=cfg.max_duration_seconds,
        height=cfg.max_video_height,
        bytes=cfg.max_bytes,
        retries=cfg.job_max_retries,
    )
    execute(
        [sys.executable, "-m", "app.extractor"],
        cfg.job_timeout if spec else cfg.extract_timeout,
        tick,
        consume,
        cwd=directory,
        extractor_version=selected,
        payload={
            "limits": limits,
            "link": link,
            **({k: spec[k] for k in ("id", "formats", "output")} if spec else {}),
        },
    )
    if not event.get("done") and not event.get("data"):
        raise MediaError("source_unavailable")
    if "data" in event:
        event["data"]["_private"]["extractor_version"] = selected
    return event.get("data")


def plan(extracted, request):
    fid = request.format_id if request.action == "download" else f"mp3-{request.bitrate}"
    choice = extracted["plans"].get(fid)
    if not choice:
        raise MediaError("invalid_format")
    # A direct option is an explicit fallback only if a client cannot use its URL.
    return {k: v for k, v in extracted.items() if k != "plans"} | choice


def probe(path):
    if not path.is_file() or not path.stat().st_size:
        raise MediaError("incomplete_download")
    if path.stat().st_size > cfg.max_bytes:
        raise MediaError("file_too_large")
    result = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-protocol_whitelist",
            "file",
            "-show_entries",
            "stream=codec_type,codec_name:stream_disposition=attached_pic:format=duration,format_name",
            "-of",
            "json",
            str(path),
        ],
        capture_output=True,
        check=False,
        timeout=15,
    )
    if result.returncode:
        raise MediaError("invalid_media")
    meta = json.loads(result.stdout)
    if not 0 < float(meta["format"].get("duration", 0)) <= cfg.max_duration_seconds + 2:
        raise MediaError("unsupported_duration")
    tracks = {}
    for stream in meta["streams"]:
        if not stream.get("disposition", {}).get("attached_pic") and stream.get("codec_name"):
            # Match FFmpeg's first video and first audio mapping.
            tracks.setdefault(stream["codec_type"], stream["codec_name"])
    tracks["container"] = meta["format"]["format_name"]
    return tracks


def cover(directory, path, tick):
    """Prefer the original thumbnail, then embedded art or a frame of the video."""
    dest = directory / "cover.jpg"
    for src in (directory / "artwork", path):
        if not src.is_file():
            continue
        try:
            execute(
                [
                    "ffmpeg",
                    "-nostdin",
                    "-y",
                    "-v",
                    "error",
                    "-protocol_whitelist",
                    "file",
                    "-max_pixels",
                    "36000000",
                    "-i",
                    str(src),
                    "-map",
                    "0:v:0",
                    "-an",
                    "-frames:v",
                    "1",
                    "-vf",
                    "scale=1024:1024:force_original_aspect_ratio=decrease",
                    "-q:v",
                    "3",
                    str(dest),
                ],
                15,
                tick,
                lambda _: None,
            )
        except MediaError as exc:
            if str(exc) != "process_failed":
                raise
            continue
        if dest.exists() and dest.stat().st_size:
            return dest
    # Audio-only sources without artwork still get a cover derived from the recording.
    execute(
        [
            "ffmpeg",
            "-nostdin",
            "-y",
            "-v",
            "error",
            "-protocol_whitelist",
            "file",
            "-t",
            "30",
            "-i",
            str(path),
            "-filter_complex",
            "[0:a:0]aformat=channel_layouts=mono,showwavespic=s=800x800:colors=0x36c9a7",
            "-frames:v",
            "1",
            "-q:v",
            "3",
            str(dest),
        ],
        30,
        tick,
        lambda _: None,
    )
    if not dest.exists() or not dest.stat().st_size:
        raise MediaError("missing_artwork")
    return dest


def render(spec, directory, update, tick):
    inputs = [directory / f"input{i}.{f['ext']}" for i, f in enumerate(spec["formats"])]
    tracks = [probe(path) for path in inputs]
    output = directory / ("result." + spec["output"])
    command = ["ffmpeg", "-nostdin", "-y", "-v", "error", "-progress", "pipe:1", "-nostats"]
    for path in inputs:
        command += ["-protocol_whitelist", "file", "-i", str(path)]
    silent = spec["output"] == "mp4" and spec.get("allow_silent") and "audio" not in tracks[-1]
    if spec["output"] != "gif" and not silent and "audio" not in tracks[-1]:
        raise MediaError("missing_audio")
    output_args = ["-threads", str(cfg.ffmpeg_threads), "-map_metadata", "-1", str(output)]

    def run(args, mode):
        def progress(line):
            if line.startswith("out_time_us=") and line[12:].isdigit():
                ratio = int(line[12:]) / (1_000_000 * spec["duration"])
                update(
                    dict(
                        status="processing",
                        processing_mode=mode,
                        progress=round(80 + 18 * min(1, ratio), 1),
                    )
                )

        update(dict(status="processing", processing_mode=mode, progress=80))
        execute(command + args + output_args, cfg.job_timeout, tick, progress)

    if spec["output"] == "gif":
        if not tracks[0].get("video") or not 0 < spec["duration"] <= 60:
            raise MediaError("invalid_format")
        run(
            [
                "-map",
                "0:V:0",
                "-an",
                "-t",
                "60",
                "-vf",
                "fps=15,scale=w='min(iw,640)':h='min(ih,640)':force_original_aspect_ratio=decrease:flags=lanczos,"
                "split[a][b];[a]palettegen=stats_mode=single[p];[b][p]paletteuse=new=1",
                "-loop",
                "0",
            ],
            "gif",
        )
        if probe(output).get("video") != "gif":
            raise MediaError("invalid_media")
        return output, {"processing_mode": "gif", "video_codec": "gif"}

    if spec["output"] == "mp3":
        args = ["-map", "0:a:0", "-vn"]
        if not spec["bitrate"] and tracks[0]["audio"] == "mp3":
            args += ["-c:a", "copy"]
        else:
            args += ["-c:a", "libmp3lame", "-ac", "2", "-b:a", f"{spec['bitrate'] or 192}k"]
        run(args, "mp3")
        update(dict(status="processing", progress=99))
        id3.write(output, spec["tags"], cover(directory, inputs[0], tick))
        result = probe(output)
        if result.get("audio") != "mp3" or "video" in result:
            raise MediaError("invalid_mp3")
        return output, {"processing_mode": "mp3", "audio_codec": "mp3"}

    if spec["output"] != "mp4":
        raise MediaError("invalid_format")
    video = tracks[0].get("video")
    if not video:
        raise MediaError("missing_video")
    copy_audio = silent or tracks[-1]["audio"] == "aac"

    def mp4(copy_video):
        args = ["-map", "0:V:0"]
        if not silent:
            args += ["-map", f"{len(inputs) - 1}:a:0"]
        if copy_video:
            mode = "remux" if copy_audio else "encode_audio"
            args += ["-c:v", "copy"]
        else:
            mode = "encode_video"
            args += [
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "20",
                "-pix_fmt",
                "yuv420p",
                "-vf",
                "pad=ceil(iw/2)*2:ceil(ih/2)*2",
            ]
        if not silent:
            args += ["-c:a", "copy" if copy_audio else "aac"]
        args += ["-movflags", "+faststart"]
        run(args, mode)
        result = probe(output)
        if (
            "mp4" not in result["container"]
            or result.get("video") != (video if copy_video else "h264")
            or result.get("audio") != (None if silent else "aac")
        ):
            raise MediaError("invalid_mp4")
        return output, {
            "processing_mode": mode,
            "video_codec": result["video"],
            "audio_codec": result.get("audio"),
        }

    if video == "h264" or (cfg.mp4_video_mode == "auto" and video in MP4_COPY_CODECS):
        try:
            return mp4(copy_video=True)
        except MediaError as exc:
            # Retry only mux/validation failures. Respect cancellation and resource limits.
            if str(exc) not in RETRY_AS_H264:
                raise
            tick()
    return mp4(copy_video=False)


def process(job_id, spec, update, cancelled):
    cfg.downloads.mkdir(parents=True, exist_ok=True)
    cfg.temp.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=cfg.temp, prefix=job_id + "-") as tmp:
        directory = Path(tmp)

        def tick():
            if cancelled():
                raise MediaError("cancelled")
            if shutil.disk_usage(directory).free < cfg.min_free_space_mb * 1024 * 1024:
                raise MediaError("insufficient_storage")
            inputs = 0
            for path in directory.iterdir():
                try:
                    size = path.stat().st_size
                except FileNotFoundError:
                    # yt-dlp renames .part files and removes fragments while we poll.
                    continue
                if path.name.startswith("input"):
                    inputs += size
                if max(size, inputs) > cfg.max_bytes:
                    raise MediaError("file_too_large")

        tick()
        update(dict(status="extracting", progress=0))
        source(spec["link"], spec, directory, update, tick)
        tick()
        started = time.monotonic()
        file, details = render(spec, directory, update, tick)
        processing_seconds = round(time.monotonic() - started, 3)
        tick()
        dest = cfg.downloads / (job_id + file.suffix)
        file.chmod(0o644)
        file.touch()
        file.replace(dest)
        return dict(
            **details,
            processing_seconds=processing_seconds,
            filename=spec["filename"],
            filesize=dest.stat().st_size,
            ext=spec["output"],
            expires_at=int(dest.stat().st_mtime) + cfg.file_ttl,
        )
