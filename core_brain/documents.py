"""Document reading (Master Plan 1, Phase 3, plan §8).

Reads plain-text / Markdown files only. Safety rules, enforced always:

- The path must resolve INSIDE the given base directory (no ``..``
  traversal, no symlinks escaping it).
- Only ``.txt`` and ``.md`` files (no binaries, no code execution by
  reading a file).
- Maximum 1 MB — larger files are refused, not truncated silently.
"""

from __future__ import annotations

import os

MAX_DOCUMENT_BYTES = 1_000_000
ALLOWED_SUFFIXES = {".txt", ".md"}


class DocumentError(Exception):
    """A document could not be read (missing, forbidden, too large)."""


def read_document(path: str, base_dir: str) -> str:
    """Read a plain-text/Markdown document under ``base_dir``.

    Returns the file's text. Raises :class:`DocumentError` on any refusal.
    """
    if not path:
        raise DocumentError("No document path was given.")
    base = os.path.realpath(base_dir)
    target = os.path.realpath(os.path.join(base, path))
    if os.path.commonpath([base, target]) != base:
        raise DocumentError(f"Refused: {path!r} is outside the allowed directory.")
    if os.path.splitext(target)[1].lower() not in ALLOWED_SUFFIXES:
        raise DocumentError(
            f"Refused: only .txt and .md documents can be read, not {path!r}."
        )
    if not os.path.isfile(target):
        raise DocumentError(f"Document not found: {path!r}.")
    size = os.path.getsize(target)
    if size > MAX_DOCUMENT_BYTES:
        raise DocumentError(
            f"Refused: {path!r} is {size} bytes, over the {MAX_DOCUMENT_BYTES} byte limit."
        )
    try:
        with open(target, "r", encoding="utf-8") as handle:
            return handle.read()
    except UnicodeDecodeError as exc:
        raise DocumentError(f"Document {path!r} is not valid UTF-8 text.") from exc
    except OSError as exc:
        raise DocumentError(f"Could not read {path!r}: {exc}") from exc
