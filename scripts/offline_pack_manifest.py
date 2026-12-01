"""Offline-pack manifest (Master Plan 2 v3, Phase 13 — re-audit 2026-12-01,
List 2 item 52; T-26 / row F-9).

Defines the SINGLE offline pack — every model + asset the app needs to
run fully offline — and generates its manifest with sizes measured from
disk where the files are present. It NEVER downloads anything: a missing
entry is reported as missing, with the stated size and the reason.

Pack contents (see ``documentation/offline-pack.md`` for the install
steps and the verification command):

- Whisper (faster-whisper) models ``tiny`` / ``base`` / ``small`` —
  REQUIRED, the shipped set (``small`` is the shipped default since
  Phase 12). ``medium`` is OPTIONAL and currently MISSING on disk
  (its download stalled; only ``.incomplete`` blobs exist).
- Piper Urdu voices (2) — REQUIRED: ``ur_PK-fasih-medium`` (UNIQUE)
  and ``ur_PK-aegis_female-medium`` (UNICA), ``.onnx`` + ``.onnx.json``.
- MapLibre vendored assets — REQUIRED: ``frontend/vendor/maplibre-gl.js``
  + ``.css`` (the map renders from these, no CDN).
- PWA shell — REQUIRED: the 8 ``APP_SHELL`` assets from ``frontend/sw.js``
  (``/``, ``/app.js``, ``/styles.css``, ``/manifest.webmanifest``,
  vendor MapLibre, both icons).

NOT in the pack (online-only by design): Edge/Gemini voices, OSM raster
tiles (fetched live; browser cache only — see ``frontend/sw.js``),
Nominatim geocoding, the PCTB library PDFs, cloud backup (R2).

Usage (from the repo root):
    .venv/bin/python scripts/offline_pack_manifest.py [--out FILE] [--verify]

``--verify`` re-checks every entry that the manifest says is present
(exists + size + sha256) and exits non-zero when a REQUIRED entry is
missing or changed. Paths resolve from the environment exactly like the
app does: ``HF_HOME``/``HF_HUB_CACHE`` (else ``~/.cache/huggingface``)
for Whisper, ``UNIQUE_AI_PIPER_VOICE_DIR`` (else
``~/.cache/unique-ai/piper-voices``) for Piper.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

PACK_VERSION = 1
PACK_DATE = "2026-12-01"

# Stated sizes (bytes) for entries that are NOT on disk, from the
# Phase 11/12 size measurements (T-26). A stated size is NEVER reported
# as measured — the manifest marks it ``size_source: "stated"``.
STATED_SIZES = {
    "whisper-medium": 1_600_000_000,  # ~1.6 GB (Phase 11 §3); model.bin absent
}

WHISPER_MODELS = [
    # (size name, HF repo, required, role)
    ("tiny", "Systran/faster-whisper-tiny", True, "Whisper tiny — low profile"),
    ("base", "Systran/faster-whisper-base", True, "Whisper base — fallback"),
    ("small", "Systran/faster-whisper-small", True, "Whisper small — SHIPPED DEFAULT"),
    ("medium", "Systran/faster-whisper-medium", False, "Whisper medium — optional, higher accuracy"),
]

PIPER_VOICES = [
    # (stem, role)
    ("ur_PK-fasih-medium", "Piper Urdu male (UNIQUE)"),
    ("ur_PK-aegis_female-medium", "Piper Urdu female (UNICA)"),
]

# PWA shell: the 8 APP_SHELL assets from frontend/sw.js ("/" == index.html).
PWA_SHELL = [
    ("index.html", "PWA shell — index"),
    ("app.js", "PWA shell — app"),
    ("styles.css", "PWA shell — styles"),
    ("sw.js", "PWA shell — service worker"),
    ("manifest.webmanifest", "PWA shell — manifest"),
    ("vendor/maplibre-gl.js", "MapLibre vendored JS"),
    ("vendor/maplibre-gl.css", "MapLibre vendored CSS"),
    ("icons/icon-192.png", "PWA icon 192"),
    ("icons/icon-512.png", "PWA icon 512"),
]


def hf_cache_dir() -> Path:
    custom = os.environ.get("HF_HOME", "").strip() or os.environ.get("HF_HUB_CACHE", "").strip()
    if custom:
        return Path(custom)
    return Path.home() / ".cache" / "huggingface"


def piper_voice_dir() -> Path:
    custom = os.environ.get("UNIQUE_AI_PIPER_VOICE_DIR", "").strip()
    if custom:
        return Path(custom)
    return Path.home() / ".cache" / "unique-ai" / "piper-voices"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _file_entry(entry_id, kind, role, required, path, note=""):
    """One manifest entry; size/sha measured from disk where present."""
    resolved = Path(path)
    present = resolved.is_file()
    entry = {
        "id": entry_id,
        "kind": kind,
        "role": role,
        "required": required,
        "path": str(resolved),
        "present": present,
        "size_bytes": None,
        "size_source": None,
        "sha256": None,
        "note": note,
    }
    if present:
        entry["size_bytes"] = resolved.stat().st_size
        entry["size_source"] = "measured"
        entry["sha256"] = _sha256(resolved)
    elif entry_id in STATED_SIZES:
        entry["size_bytes"] = STATED_SIZES[entry_id]
        entry["size_source"] = "stated"
    return entry


def _whisper_model_bin(hf_cache: Path, size_name: str) -> Path | None:
    """The model.bin inside the newest snapshot dir, or None."""
    model_dir = hf_cache / "hub" / f"models--Systran--faster-whisper-{size_name}"
    snapshots = model_dir / "snapshots"
    if not snapshots.is_dir():
        return None
    candidates = sorted(snapshots.iterdir())
    for snapshot in reversed(candidates):
        model_bin = snapshot / "model.bin"
        if model_bin.is_symlink() or model_bin.exists():
            return model_bin
    return None


def build_manifest(repo_root: Path = REPO) -> dict:
    """The full offline-pack manifest, sizes from disk where present."""
    hf_cache = hf_cache_dir()
    piper_dir = piper_voice_dir()
    frontend = repo_root / "frontend"
    entries: list[dict] = []

    for size_name, hf_repo, required, role in WHISPER_MODELS:
        model_bin = _whisper_model_bin(hf_cache, size_name)
        note = f"Hugging Face repo {hf_repo}."
        snapshots_dir = (
            hf_cache / "hub" / f"models--Systran--faster-whisper-{size_name}" / "snapshots"
        )
        if model_bin is None:
            if snapshots_dir.is_dir():
                note += (
                    " Snapshot dir exists but model.bin is absent — the "
                    "download never finished (only .incomplete blobs)."
                )
            else:
                note += " No snapshot dir on disk."
        elif not model_bin.exists():
            # A dangling symlink: the download never finished.
            note += " model.bin symlink is dangling — download incomplete."
        entries.append(
            _file_entry(
                f"whisper-{size_name}",
                "whisper-model",
                role,
                required,
                model_bin if model_bin is not None else hf_cache / "hub" / f"models--Systran--faster-whisper-{size_name}" / "snapshots" / "model.bin",
                note,
            )
        )

    for stem, role in PIPER_VOICES:
        for suffix in (".onnx", ".onnx.json"):
            entries.append(
                _file_entry(
                    f"piper-{stem}{suffix}",
                    "piper-voice",
                    f"{role} ({suffix})",
                    True,
                    piper_dir / f"{stem}{suffix}",
                    "Piper voice file; cached after first download.",
                )
            )

    for rel, role in PWA_SHELL:
        entries.append(
            _file_entry(
                f"pwa-{rel}",
                "pwa-shell",
                role,
                True,
                frontend / rel,
                "In-repo asset; ships with the release.",
            )
        )

    present = [e for e in entries if e["present"]]
    missing_required = [e for e in entries if e["required"] and not e["present"]]
    missing_optional = [e for e in entries if not e["required"] and not e["present"]]
    total_present = sum(e["size_bytes"] or 0 for e in present)
    total_required = sum(
        e["size_bytes"] or 0 for e in entries if e["required"] and e["size_bytes"] is not None
    )
    return {
        "pack": "unique-ai-offline-pack",
        "version": PACK_VERSION,
        "date": PACK_DATE,
        "paths": {
            "repo": str(repo_root),
            "hf_cache": str(hf_cache),
            "piper_voices": str(piper_dir),
        },
        "entries": entries,
        "totals": {
            "entries": len(entries),
            "present": len(present),
            "missing_required": len(missing_required),
            "missing_optional": len(missing_optional),
            "present_bytes": total_present,
            "required_bytes": total_required,
        },
        "complete": not missing_required,
    }


def verify_manifest(manifest: dict) -> list[dict]:
    """Re-check every present entry (exists + size + sha256)."""
    results = []
    for entry in manifest["entries"]:
        if not entry["present"]:
            results.append(
                {"id": entry["id"], "status": "missing", "detail": entry["note"]}
            )
            continue
        path = Path(entry["path"])
        if not path.is_file():
            results.append({"id": entry["id"], "status": "FAIL", "detail": "file gone"})
            continue
        if path.stat().st_size != entry["size_bytes"]:
            results.append(
                {"id": entry["id"], "status": "FAIL",
                 "detail": f"size changed: {path.stat().st_size} != {entry['size_bytes']}"}
            )
            continue
        if _sha256(path) != entry["sha256"]:
            results.append({"id": entry["id"], "status": "FAIL", "detail": "sha256 changed"})
            continue
        results.append({"id": entry["id"], "status": "OK", "detail": ""})
    return results


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", help="Write the manifest JSON to this path.")
    parser.add_argument(
        "--verify",
        action="store_true",
        help="Re-check every present entry against the fresh manifest.",
    )
    args = parser.parse_args(argv)

    manifest = build_manifest()
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"manifest: {out}")

    totals = manifest["totals"]
    print(
        f"offline pack v{manifest['version']} ({manifest['date']}): "
        f"{totals['present']}/{totals['entries']} entries present, "
        f"{totals['missing_required']} required missing, "
        f"{totals['missing_optional']} optional missing"
    )
    print(f"present on disk: {totals['present_bytes']:,} bytes "
          f"({totals['present_bytes'] / 1_000_000:.1f} MB)")
    print(f"required total:  {totals['required_bytes']:,} bytes "
          f"({totals['required_bytes'] / 1_000_000:.1f} MB)")
    for entry in manifest["entries"]:
        if not entry["present"]:
            print(
                f"  MISSING {'(required)' if entry['required'] else '(optional)'} "
                f"{entry['id']}: {entry['note']} "
                f"(stated size {entry['size_bytes'] or 'unknown'} bytes)"
            )
    print(f"pack complete (all required present): {manifest['complete']}")

    if args.verify:
        results = verify_manifest(manifest)
        ok = [r for r in results if r["status"] == "OK"]
        bad = [r for r in results if r["status"] == "FAIL"]
        missing = [r for r in results if r["status"] == "missing"]
        for result in results:
            if result["status"] != "OK":
                print(f"  verify {result['status']}: {result['id']} — {result['detail']}")
        print(f"verify: {len(ok)}/{len(results)} OK, "
              f"{len(missing)} missing, {len(bad)} failed")
        if bad or manifest["totals"]["missing_required"]:
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
