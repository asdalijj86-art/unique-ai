"""Shared storage helpers for the Phase 8 studios (v3 §12/§13).

Per-user studio files live on disk under the studio root
(``Settings.studio_dir``, default ``~/.unique-ai/studios``):

    <root>/user_<id>/documents/index.json
    <root>/user_<id>/documents/<doc-id>.json
    <root>/user_<id>/documents/<doc-id>.html
    <root>/user_<id>/media/index.json
    <root>/user_<id>/media/<media-id>/file.<ext>
    <root>/user_<id>/media/<media-id>/meta.json
    <root>/user_<id>/games/index.json
    <root>/user_<id>/games/<game-id>/game.html
    <root>/user_<id>/games/<game-id>/project.json
    <root>/user_<id>/games/<game-id>/game.zip
    <root>/user_<id>/study/exams.json

No database table is involved (the 15-table pin forbids one). The JSON
index is the list; the files are the content. Index writes are atomic
(write temp + rename) so a crash cannot leave a half-written index.
"""

from __future__ import annotations

import json
import os
import re
import secrets
from pathlib import Path

MAX_UPLOAD_BYTES = 10 * 1024 * 1024  # same 10 MB cap as workspace uploads


class StudioError(ValueError):
    """Bad studio input (400)."""


class StudioUnavailable(RuntimeError):
    """A real processing step or live source is unavailable (502) —
    the tool is absent or the upstream failed. Never a fake result."""


class StudioNotFound(LookupError):
    """Unknown studio item id (404)."""


def studio_root(settings=None) -> Path:
    """The studio root directory from settings (or the env default)."""
    if settings is not None and getattr(settings, "studio_dir", None):
        return Path(settings.studio_dir)
    return Path(
        os.environ.get(
            "UNIQUE_AI_STUDIO_DIR",
            str(Path.home() / ".unique-ai" / "studios"),
        )
    )


def user_dir(settings, user_id: int) -> Path:
    """Per-user studio directory (created on demand)."""
    path = studio_root(settings) / f"user_{int(user_id)}"
    path.mkdir(parents=True, exist_ok=True)
    return path


def studio_dir(settings, user_id: int, studio: str) -> Path:
    path = user_dir(settings, user_id) / studio
    path.mkdir(parents=True, exist_ok=True)
    return path


def new_id() -> str:
    """A short random id for a studio item (no user input in paths)."""
    return secrets.token_hex(6)


_SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


def check_id(item_id: str) -> str:
    """Validate an item id from the URL — no path traversal, ever."""
    item_id = (item_id or "").strip()
    if not _SAFE_ID.match(item_id):
        raise StudioError(f"Invalid id: {item_id!r}.")
    if ".." in item_id:
        raise StudioError(f"Invalid id: {item_id!r}.")
    return item_id


def safe_filename(name: str | None, default: str = "file") -> str:
    """A sanitised basename for an uploaded file (no directories)."""
    name = (name or "").strip().replace("\\", "/").split("/")[-1].strip()
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("._")
    if not name:
        name = default
    return name[:120]


def load_index(directory: Path, name: str = "index.json") -> list[dict]:
    """Read a studio index (missing/corrupt file → empty list)."""
    path = directory / name
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return []
    return data if isinstance(data, list) else []


def save_index(directory: Path, items: list[dict], name: str = "index.json") -> None:
    """Atomically write a studio index (temp file + rename)."""
    directory.mkdir(parents=True, exist_ok=True)
    tmp = directory / f".{name}.tmp-{os.getpid()}"
    tmp.write_text(
        json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    os.replace(tmp, directory / name)


def find_item(items: list[dict], item_id: str) -> dict | None:
    for item in items:
        if item.get("id") == item_id:
            return item
    return None


def iso_now() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
