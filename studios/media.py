"""Media Studio (v3 §12, T-17) — media file management + processing.

Ported BEHAVIOUR from the old React MediaStudio (280 lines): video /
photo workflows, trim/filters/formats as metadata the user picks. The
old client processed in the browser (Canvas + MediaRecorder); this
server port processes with the tools that actually exist in the VM:

- ``ffprobe`` — real metadata (format, duration, width/height, codec).
- ``ffmpeg`` — real thumbnails (image resize or a video frame) and
  real image resize.

No Pillow in the venv (verified 2026-11-30) and no new dependency is
added — ffmpeg does the image work. When a tool is absent the
capability is reported as ``available: false`` with the reason, and
the processing endpoint returns 502 with the same honest note — never
a claimed step that did not run.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

from .common import (
    MAX_UPLOAD_BYTES,
    StudioError,
    StudioNotFound,
    StudioUnavailable,
    check_id,
    find_item,
    iso_now,
    load_index,
    new_id,
    safe_filename,
    save_index,
    studio_dir,
)

ALLOWED_EXTENSIONS = {
    ".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp",
    ".mp4", ".webm", ".mov", ".mkv", ".mp3", ".wav", ".ogg", ".m4a",
}
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"}
VIDEO_EXTENSIONS = {".mp4", ".webm", ".mov", ".mkv"}
AUDIO_EXTENSIONS = {".mp3", ".wav", ".ogg", ".m4a"}


def capabilities() -> dict:
    """Which processing tools exist in this environment (honest)."""
    ffprobe = shutil.which("ffprobe")
    ffmpeg = shutil.which("ffmpeg")
    return {
        "ffprobe": {"available": ffprobe is not None, "path": ffprobe},
        "ffmpeg": {"available": ffmpeg is not None, "path": ffmpeg},
        "probe": ffprobe is not None,
        "thumbnail": ffmpeg is not None,
        "resize": ffmpeg is not None,
        "note": (
            "Processing uses the system ffmpeg/ffprobe binaries. "
            "If a tool is missing the capability reports unavailable "
            "instead of pretending the step ran."
            if ffprobe and ffmpeg
            else "ffmpeg/ffprobe are not installed here — upload and "
            "metadata listing still work, processing reports unavailable."
        ),
    }


def kind_for(filename: str) -> str:
    ext = Path(filename).suffix.lower()
    if ext in IMAGE_EXTENSIONS:
        return "image"
    if ext in VIDEO_EXTENSIONS:
        return "video"
    if ext in AUDIO_EXTENSIONS:
        return "audio"
    return "other"


def _run(cmd: list[str], timeout: int = 60) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd, capture_output=True, text=True, timeout=timeout
    )


def probe_file(path: Path) -> dict:
    """Real ffprobe metadata, or an honest unavailable note."""
    caps = capabilities()
    if not caps["probe"]:
        return {"available": False, "reason": "ffprobe is not installed in this environment."}
    result = _run([
        "ffprobe", "-v", "quiet", "-print_format", "json",
        "-show_format", "-show_streams", str(path),
    ])
    if result.returncode != 0:
        return {"available": False, "reason": f"ffprobe failed: {result.stderr.strip()[:200]}"}
    try:
        data = json.loads(result.stdout)
    except json.JSONDecodeError:
        return {"available": False, "reason": "ffprobe returned unparsable output."}
    fmt = data.get("format", {})
    streams = data.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    return {
        "available": True,
        "format_name": fmt.get("format_name"),
        "duration_seconds": float(fmt["duration"]) if fmt.get("duration") else None,
        "size_bytes": int(fmt["size"]) if fmt.get("size") else None,
        "width": video.get("width") if video else None,
        "height": video.get("height") if video else None,
        "video_codec": video.get("codec_name") if video else None,
        "audio_codec": audio.get("codec_name") if audio else None,
        "streams": len(streams),
    }


def store_upload(settings, user_id: int, filename: str, data: bytes) -> dict:
    """Store an uploaded media file + probe it. Real file on disk."""
    if len(data) > MAX_UPLOAD_BYTES:
        raise StudioError("Upload is too large: maximum 10 MB.")
    name = safe_filename(filename)
    ext = Path(name).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise StudioError(
            f"Unsupported media type {ext!r}. Supported: "
            + ", ".join(sorted(ALLOWED_EXTENSIONS))
            + "."
        )
    item_id = new_id()
    directory = studio_dir(settings, user_id, "media")
    item_dir = directory / item_id
    item_dir.mkdir(parents=True, exist_ok=True)
    stored = item_dir / name
    stored.write_bytes(data)
    meta = {
        "id": item_id,
        "filename": name,
        "kind": kind_for(name),
        "size_bytes": len(data),
        "probe": probe_file(stored),
        "created_at": iso_now(),
    }
    (item_dir / "meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    items = load_index(directory)
    items.append(
        {
            "id": item_id,
            "filename": name,
            "kind": meta["kind"],
            "size_bytes": len(data),
            "created_at": meta["created_at"],
        }
    )
    save_index(directory, items)
    return meta


def list_media(settings, user_id: int) -> list[dict]:
    return load_index(studio_dir(settings, user_id, "media"))


def get_media(settings, user_id: int, media_id: str) -> dict:
    media_id = check_id(media_id)
    directory = studio_dir(settings, user_id, "media")
    path = directory / media_id / "meta.json"
    if not path.exists():
        raise StudioNotFound(f"Unknown media item: {media_id}.")
    return json.loads(path.read_text(encoding="utf-8"))


def media_file_path(settings, user_id: int, media_id: str) -> Path:
    meta = get_media(settings, user_id, media_id)
    return (
        studio_dir(settings, user_id, "media") / media_id / meta["filename"]
    )


def make_thumbnail(settings, user_id: int, media_id: str, width: int = 320) -> Path:
    """A real thumbnail via ffmpeg (image resize, or a video frame).

    Returns the thumbnail path. Raises StudioError (→ 502 in the API)
    with the honest reason when ffmpeg is absent or the step fails.
    """
    caps = capabilities()
    if not caps["thumbnail"]:
        raise StudioUnavailable("Thumbnail is not available: ffmpeg is not installed in this environment.")
    if width <= 0 or width > 1920:
        raise StudioError("width must be between 1 and 1920.")
    meta = get_media(settings, user_id, media_id)
    if meta["kind"] not in ("image", "video"):
        raise StudioError(f"Thumbnails are not supported for {meta['kind']} files.")
    src = media_file_path(settings, user_id, media_id)
    thumb = src.parent / f"thumb_{width}.jpg"
    if meta["kind"] == "image":
        cmd = ["ffmpeg", "-y", "-v", "error", "-i", str(src),
               "-vf", f"scale={width}:-2", str(thumb)]
    else:
        cmd = ["ffmpeg", "-y", "-v", "error", "-ss", "1", "-i", str(src),
               "-vf", f"scale={width}:-2", "-frames:v", "1", str(thumb)]
    result = _run(cmd, timeout=120)
    if result.returncode != 0 or not thumb.exists():
        raise StudioUnavailable(f"ffmpeg thumbnail failed: {result.stderr.strip()[:200]}")
    return thumb


def resize_image(settings, user_id: int, media_id: str, width: int, height: int) -> dict:
    """A real image resize via ffmpeg (stored as a new file)."""
    caps = capabilities()
    if not caps["resize"]:
        raise StudioUnavailable("Resize is not available: ffmpeg is not installed in this environment.")
    if not (1 <= width <= 3840 and 1 <= height <= 3840):
        raise StudioError("width and height must each be between 1 and 3840.")
    meta = get_media(settings, user_id, media_id)
    if meta["kind"] != "image":
        raise StudioError("Resize is only supported for image files.")
    src = media_file_path(settings, user_id, media_id)
    out_name = f"resized_{width}x{height}_{meta['filename']}"
    out_path = src.parent / out_name
    result = _run([
        "ffmpeg", "-y", "-v", "error", "-i", str(src),
        "-vf", f"scale={width}:{height}", str(out_path),
    ], timeout=120)
    if result.returncode != 0 or not out_path.exists():
        raise StudioUnavailable(f"ffmpeg resize failed: {result.stderr.strip()[:200]}")
    probe = probe_file(out_path)
    return {
        "filename": out_name,
        "width": width,
        "height": height,
        "size_bytes": out_path.stat().st_size,
        "probe": probe,
    }


def delete_media(settings, user_id: int, media_id: str) -> None:
    media_id = check_id(media_id)
    directory = studio_dir(settings, user_id, "media")
    get_media(settings, user_id, media_id)  # 404 when unknown
    item_dir = directory / media_id
    if item_dir.exists():
        import shutil as _shutil

        _shutil.rmtree(item_dir)
    save_index(
        directory,
        [item for item in load_index(directory) if item.get("id") != media_id],
    )
