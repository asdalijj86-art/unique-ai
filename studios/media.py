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
    try:
        import PIL  # noqa: F401

        pillow = True
    except ImportError:
        pillow = False
    return {
        "ffprobe": {"available": ffprobe is not None, "path": ffprobe},
        "ffmpeg": {"available": ffmpeg is not None, "path": ffmpeg},
        "pillow": {"available": pillow},
        "probe": ffprobe is not None,
        "thumbnail": ffmpeg is not None,
        "resize": ffmpeg is not None,
        "crop": pillow,
        "rotate": pillow,
        "flip": pillow,
        "grayscale": pillow,
        "convert": pillow,
        "pillow_resize": pillow,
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


# ----------------------------------------------------------------------
# Pillow-based image operations (Phase 13, re-audit item 26).
# ffmpeg/ffprobe above are untouched; these ops need only Pillow.
# ----------------------------------------------------------------------

PILLOW_FORMATS = {"PNG", "JPEG", "WEBP", "GIF", "BMP"}
_FORMAT_EXTENSIONS = {
    "PNG": ".png",
    "JPEG": ".jpg",
    "WEBP": ".webp",
    "GIF": ".gif",
    "BMP": ".bmp",
}


def _require_pillow():
    try:
        from PIL import Image  # noqa: F401

        return Image
    except ImportError as exc:
        raise StudioUnavailable(
            "Pillow image operations need Pillow, which is not installed "
            "in this environment."
        ) from exc


def _validate_crop_box(box, size: tuple[int, int]) -> tuple[int, int, int, int]:
    if box is None:
        raise StudioError("crop needs a (left, upper, right, lower) box.")
    try:
        left, upper, right, lower = (int(v) for v in box)
    except (TypeError, ValueError):
        raise StudioError("crop box must be four integers (left, upper, right, lower).")
    width, height = size
    if not (0 <= left < right <= width and 0 <= upper < lower <= height):
        raise StudioError(
            f"crop box {(left, upper, right, lower)} is outside the "
            f"image size {width}x{height}."
        )
    return (left, upper, right, lower)


def edit_image(
    src: Path,
    dst: Path,
    *,
    crop: tuple[int, int, int, int] | None = None,
    rotate: float | None = None,
    flip: str | None = None,
    grayscale: bool = False,
    format: str | None = None,
    width: int | None = None,
    height: int | None = None,
    quality: int = 85,
    strip_exif: bool = False,
) -> dict:
    """Apply Pillow operations to an image file, in a fixed order.

    Order: crop → rotate (expand) → flip → grayscale → resize →
    format convert. ``format`` is one of PNG/JPEG/WEBP/GIF/BMP
    (default: keep the source format). ``quality`` (1–95) applies to
    lossy formats (JPEG/WEBP). ``strip_exif`` drops all EXIF metadata
    from the output. Returns ``{"path", "format", "mode", "size",
    "size_bytes", "operations"}``. Raises StudioError on bad input,
    StudioUnavailable when Pillow is missing.
    """
    Image = _require_pillow()
    src = Path(src)
    dst = Path(dst)
    if not src.exists():
        raise StudioError(f"Source image does not exist: {src}.")
    if not (1 <= quality <= 95):
        raise StudioError("quality must be between 1 and 95.")
    if width is not None and not (1 <= width <= 3840):
        raise StudioError("width must be between 1 and 3840.")
    if height is not None and not (1 <= height <= 3840):
        raise StudioError("height must be between 1 and 3840.")
    if flip is not None and flip not in ("horizontal", "vertical"):
        raise StudioError("flip must be 'horizontal' or 'vertical'.")
    out_format = (format or "").strip().upper() or None
    if out_format is not None and out_format not in PILLOW_FORMATS:
        raise StudioError(
            f"Unsupported format {format!r}. Supported: "
            + ", ".join(sorted(PILLOW_FORMATS))
            + "."
        )
    if width is not None and height is None:
        raise StudioError("resize needs both width and height.")
    if height is not None and width is None:
        raise StudioError("resize needs both width and height.")

    operations: list[str] = []
    try:
        img = Image.open(src)
        img.load()
    except Exception as exc:
        raise StudioError(f"Not a readable image file: {src.name} ({exc}).") from exc
    if crop is not None:
        img = img.crop(_validate_crop_box(crop, img.size))
        operations.append(f"crop={img.size}")
    if rotate is not None:
        img = img.rotate(float(rotate), expand=True)
        operations.append(f"rotate={rotate}")
    if flip == "horizontal":
        img = img.transpose(Image.FLIP_LEFT_RIGHT)
        operations.append("flip=horizontal")
    elif flip == "vertical":
        img = img.transpose(Image.FLIP_TOP_BOTTOM)
        operations.append("flip=vertical")
    if grayscale:
        img = img.convert("L")
        operations.append("grayscale")
    if width is not None and height is not None:
        img = img.resize((width, height))
        operations.append(f"resize={width}x{height}")
    final_format = out_format or (img.format or "PNG")
    if final_format == "JPEG" and img.mode in ("RGBA", "LA", "P"):
        img = img.convert("RGB")
        operations.append("mode=RGB(for JPEG)")
    save_kwargs: dict = {}
    if final_format in ("JPEG", "WEBP"):
        save_kwargs["quality"] = quality
        operations.append(f"quality={quality}")
    if strip_exif:
        # Re-saving without passing exif drops the EXIF block; paste
        # the pixels into a fresh image so no EXIF tag survives.
        fresh = Image.new(img.mode, img.size)
        fresh.paste(img)
        img = fresh
        operations.append("strip_exif")
    if out_format is not None:
        operations.append(f"convert={out_format}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    try:
        img.save(dst, format=final_format, **save_kwargs)
    except Exception as exc:
        raise StudioUnavailable(f"Pillow save failed: {exc}") from exc
    return {
        "path": str(dst),
        "format": final_format,
        "mode": img.mode,
        "size": list(img.size),
        "size_bytes": dst.stat().st_size,
        "operations": operations,
    }


def pillow_edit(settings, user_id: int, media_id: str, **kwargs) -> dict:
    """Pillow-edit a stored media image; result is a new file.

    Keyword args are those of :func:`edit_image`. The output filename
    records the operations (e.g. ``edited_crop_rotate_...png``) and the
    returned dict adds ``filename`` + ``media_id`` to the edit result.
    Only image media can be edited.
    """
    _require_pillow()
    meta = get_media(settings, user_id, media_id)
    if meta["kind"] != "image":
        raise StudioError("Pillow editing is only supported for image files.")
    src = media_file_path(settings, user_id, media_id)
    out_format = (kwargs.get("format") or "").strip().upper() or None
    ext = _FORMAT_EXTENSIONS.get(out_format) or src.suffix.lower()
    ops = []
    for key in ("crop", "rotate", "flip", "grayscale", "convert", "resize", "strip_exif"):
        if key == "convert" and out_format:
            ops.append("convert")
        elif key == "resize" and kwargs.get("width"):
            ops.append("resize")
        elif kwargs.get(key):
            ops.append(key)
    suffix = "_".join(ops) or "edit"
    out_name = f"edited_{suffix}_{meta['filename'].rsplit('.', 1)[0]}{ext}"
    out_path = src.parent / out_name
    result = edit_image(src, out_path, **kwargs)
    result["filename"] = out_name
    result["media_id"] = media_id
    return result
