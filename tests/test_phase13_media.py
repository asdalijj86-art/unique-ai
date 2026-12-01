"""Phase 13 — Media Studio beyond probe/thumbnail/resize (item 26).

Only ffprobe/ffmpeg paths existed before; no Pillow. These tests use
PIL-generated images only (no external files) and check every new
Pillow operation in ``studios/media.py``: crop, rotate, flip,
grayscale, format convert, resize with quality, and EXIF strip.
"""

from __future__ import annotations

import io

import pytest
from PIL import Image

from studios import media
from studios.common import StudioError


@pytest.fixture(autouse=True)
def _studio_tmp(monkeypatch, tmp_path):
    """Point the studio root at a throwaway dir for every test."""
    monkeypatch.setenv("UNIQUE_AI_STUDIO_DIR", str(tmp_path / "studios"))


def _make_image(path, size=(200, 100), color=(255, 0, 0), fmt="PNG"):
    img = Image.new("RGB", size, color)
    img.save(path, format=fmt)
    return path


def _make_noisy_image(path, size=(200, 100)):
    """Deterministic multi-colour image (quality differences show up)."""
    img = Image.new("RGB", size)
    pixels = [
        ((x * 7) % 256, (y * 13) % 256, ((x + y) * 5) % 256)
        for y in range(size[1])
        for x in range(size[0])
    ]
    img.putdata(pixels)
    img.save(path, format="PNG")
    return path


def _open(path):
    img = Image.open(path)
    img.load()
    return img


# ----------------------------------------------------------------------
# Individual operations (path-level edit_image)
# ----------------------------------------------------------------------

def test_crop_produces_expected_size(tmp_path):
    src = _make_image(tmp_path / "src.png")
    out = tmp_path / "cropped.png"
    result = media.edit_image(src, out, crop=(10, 10, 110, 60))
    assert result["size"] == [100, 50]
    assert _open(out).size == (100, 50)
    assert result["format"] == "PNG"


def test_rotate_90_swaps_dimensions(tmp_path):
    src = _make_image(tmp_path / "src.png", size=(200, 100))
    out = tmp_path / "rotated.png"
    result = media.edit_image(src, out, rotate=90)
    assert result["size"] == [100, 200]
    assert _open(out).size == (100, 200)


def test_flip_horizontal_moves_pixels(tmp_path):
    img = Image.new("RGB", (4, 2))
    for x in range(4):
        for y in range(2):
            img.putpixel((x, y), (255, 0, 0) if x < 2 else (0, 0, 255))
    src = tmp_path / "src.png"
    img.save(src, format="PNG")
    out = tmp_path / "flipped.png"
    media.edit_image(src, out, flip="horizontal")
    flipped = _open(out)
    assert flipped.size == (4, 2)
    assert flipped.getpixel((0, 0)) == (0, 0, 255)  # was right-side blue
    assert flipped.getpixel((3, 0)) == (255, 0, 0)  # was left-side red


def test_flip_vertical_moves_pixels(tmp_path):
    img = Image.new("RGB", (2, 4))
    for x in range(2):
        for y in range(4):
            img.putpixel((x, y), (255, 0, 0) if y < 2 else (0, 0, 255))
    src = tmp_path / "src.png"
    img.save(src, format="PNG")
    out = tmp_path / "flipped.png"
    media.edit_image(src, out, flip="vertical")
    flipped = _open(out)
    assert flipped.getpixel((0, 0)) == (0, 0, 255)
    assert flipped.getpixel((0, 3)) == (255, 0, 0)


def test_grayscale_mode_is_l(tmp_path):
    src = _make_image(tmp_path / "src.png", color=(10, 200, 90))
    out = tmp_path / "gray.png"
    result = media.edit_image(src, out, grayscale=True)
    assert result["mode"] == "L"
    assert _open(out).mode == "L"


def test_convert_png_to_jpg_and_webp(tmp_path):
    src = _make_image(tmp_path / "src.png")
    jpg = tmp_path / "out.jpg"
    result = media.edit_image(src, jpg, format="JPEG")
    assert result["format"] == "JPEG"
    assert _open(jpg).format == "JPEG"
    webp = tmp_path / "out.webp"
    result = media.edit_image(src, webp, format="WEBP")
    assert result["format"] == "WEBP"
    assert _open(webp).format == "WEBP"


def test_resize_with_quality(tmp_path):
    src = _make_noisy_image(tmp_path / "src.png")
    low = tmp_path / "low.jpg"
    high = tmp_path / "high.jpg"
    r_low = media.edit_image(src, low, format="JPEG", width=100, height=50, quality=10)
    r_high = media.edit_image(src, high, format="JPEG", width=100, height=50, quality=95)
    assert r_low["size"] == [100, 50] == r_high["size"]
    assert _open(low).size == (100, 50)
    assert _open(high).size == (100, 50)
    # Lower quality really does compress harder on varied content.
    assert r_low["size_bytes"] < r_high["size_bytes"]


def test_exif_strip(tmp_path):
    exif = Image.Exif()
    exif[271] = "TestMake"  # Make
    exif[274] = 1  # Orientation
    src = tmp_path / "src.jpg"
    Image.new("RGB", (50, 50), (0, 128, 0)).save(src, format="JPEG", exif=exif)
    assert _open(src).getexif().get(271) == "TestMake"
    out = tmp_path / "stripped.jpg"
    result = media.edit_image(src, out, strip_exif=True)
    assert result["format"] == "JPEG"
    stripped = _open(out)
    assert stripped.format == "JPEG"
    assert not dict(stripped.getexif())


def test_combined_operations(tmp_path):
    src = _make_image(tmp_path / "src.png", size=(200, 100), color=(0, 0, 255))
    out = tmp_path / "combo.jpg"
    result = media.edit_image(
        src, out, crop=(0, 0, 100, 100), rotate=90, grayscale=True,
        format="JPEG", width=50, height=50, quality=80, strip_exif=True,
    )
    assert result["size"] == [50, 50]
    assert result["mode"] == "L"
    assert result["format"] == "JPEG"
    assert _open(out).size == (50, 50)


# ----------------------------------------------------------------------
# Validation errors
# ----------------------------------------------------------------------

def test_edit_rejects_bad_inputs(tmp_path):
    src = _make_image(tmp_path / "src.png", size=(100, 100))
    with pytest.raises(StudioError):
        media.edit_image(src, tmp_path / "o.png", crop=(90, 90, 200, 200))
    with pytest.raises(StudioError):
        media.edit_image(src, tmp_path / "o.png", flip="diagonal")
    with pytest.raises(StudioError):
        media.edit_image(src, tmp_path / "o.png", format="TIFF")
    with pytest.raises(StudioError):
        media.edit_image(src, tmp_path / "o.png", quality=0)
    with pytest.raises(StudioError):
        media.edit_image(src, tmp_path / "o.png", width=100)  # height missing
    with pytest.raises(StudioError):
        media.edit_image(tmp_path / "missing.png", tmp_path / "o.png")


# ----------------------------------------------------------------------
# Stored-media path (pillow_edit) + capabilities
# ----------------------------------------------------------------------

def test_pillow_capabilities_reported():
    caps = media.capabilities()
    assert caps["pillow"]["available"] is True
    for op in ("crop", "rotate", "flip", "grayscale", "convert", "pillow_resize"):
        assert caps[op] is True
    # Existing ffmpeg/ffprobe reporting is untouched.
    assert "ffprobe" in caps and "ffmpeg" in caps


def test_pillow_edit_stored_media(tmp_path):
    buf = io.BytesIO()
    Image.new("RGB", (200, 100), (255, 0, 0)).save(buf, format="PNG")
    meta = media.store_upload(None, 1, "photo.png", buf.getvalue())
    result = media.pillow_edit(None, 1, meta["id"], crop=(0, 0, 100, 50), grayscale=True)
    assert result["media_id"] == meta["id"]
    assert result["size"] == [100, 50]
    assert result["mode"] == "L"
    out_path = tmp_path / "studios" / "user_1" / "media" / meta["id"] / result["filename"]
    assert out_path.exists()
    assert _open(out_path).size == (100, 50)


def test_pillow_edit_rejects_non_image(tmp_path):
    buf = io.BytesIO()
    Image.new("RGB", (10, 10)).save(buf, format="PNG")
    meta = media.store_upload(None, 1, "photo.png", buf.getvalue())
    # Audio cannot be Pillow-edited: store a wav and try.
    wav = media.store_upload(None, 1, "tone.wav", b"RIFF" + b"\x00" * 100)
    assert wav["kind"] == "audio"
    with pytest.raises(StudioError):
        media.pillow_edit(None, 1, wav["id"], grayscale=True)
