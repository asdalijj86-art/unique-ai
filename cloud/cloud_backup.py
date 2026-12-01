"""Cloud backup store — S3-compatible R2 client (Master Plan 2 v3,
Phase 13 — re-audit 2026-12-01, List 2 items 6 + 64; §2 / rows B-47,
B-4).

Before this file, R2 was a registry entry only (``cloud/providers.py``:
env vars, no upload/restore code; ``cloud/cloud_backup.py`` did not
exist) and the local encrypted backup files were the only proven backup
path. This module is the live Storage Adapter code for R2:

- :class:`R2Client` — upload / download / list / delete of encrypted
  backup envelopes over the S3-compatible R2 API (boto3; the shared venv
  has boto3 1.44.16 — verified importable 2026-12-01. The client imports
  boto3 lazily so this module still imports without it, and raises a
  clear error on use).
- Envelope safety: only valid ``unique-ai-full-backup`` envelopes
  (``security.backup.FULL_BACKUP_FORMAT`` / ``FULL_BACKUP_VERSION``)
  are uploaded or accepted on download — a wrong format is refused
  before any network call / before the caller sees the data.
- No credentials in code: endpoint, bucket and keys come from the
  caller (``R2Config``) or the environment (``from_env``). When any of
  them is missing the client reports ``not-configured`` — it never
  invents credentials and never silently falls back to local files.

**Honest scope — read this before quoting it:** code + mock test only.
No live R2 endpoint exists in this VM and no R2 credentials exist, so
no live upload/download/list/delete has ever run. The tests below run
against a local stub S3 server (``tests/test_phase13_r2_adapter.py``),
which verifies the SigV4 Authorization header is present and the bytes
round-trip exactly. A live test needs the user's R2 account + keys and
is NOT claimed here.

Environment (introduced by this adapter; no prior convention existed
for the endpoint/secret — the bucket + access-key names follow
``cloud/providers.py``):
``CLOUDFLARE_R2_ENDPOINT`` (e.g. ``https://<account-id>.r2.cloudflarestorage.com``),
``CLOUDFLARE_R2_BUCKET``, ``R2_ACCESS_KEY_ID``, ``R2_SECRET_ACCESS_KEY``.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass

from security.backup import FULL_BACKUP_FORMAT, FULL_BACKUP_VERSION

ENV_ENDPOINT = "CLOUDFLARE_R2_ENDPOINT"
ENV_BUCKET = "CLOUDFLARE_R2_BUCKET"
ENV_ACCESS_KEY = "R2_ACCESS_KEY_ID"
ENV_SECRET_KEY = "R2_SECRET_ACCESS_KEY"


class R2Error(ValueError):
    """An R2 operation failed (message is safe to show)."""


class R2NotConfigured(R2Error):
    """The R2 client cannot be built: endpoint, bucket or keys missing."""


@dataclass(frozen=True)
class R2Config:
    """Everything the R2 client needs — passed in, never read from a
    file by this module (``from_env`` is the only env reader)."""

    endpoint: str
    bucket: str
    access_key_id: str
    secret_access_key: str
    region: str = "auto"

    def missing(self) -> list[str]:
        missing = []
        if not self.endpoint.strip():
            missing.append(ENV_ENDPOINT)
        if not self.bucket.strip():
            missing.append(ENV_BUCKET)
        if not self.access_key_id.strip():
            missing.append(ENV_ACCESS_KEY)
        if not self.secret_access_key.strip():
            missing.append(ENV_SECRET_KEY)
        return missing


def config_from_env() -> R2Config:
    """Build the config from the environment (no defaults, no guessing)."""
    return R2Config(
        endpoint=os.environ.get(ENV_ENDPOINT, ""),
        bucket=os.environ.get(ENV_BUCKET, ""),
        access_key_id=os.environ.get(ENV_ACCESS_KEY, ""),
        secret_access_key=os.environ.get(ENV_SECRET_KEY, ""),
    )


def is_configured() -> bool:
    """True when every R2 setting is present (no live call made)."""
    return not config_from_env().missing()


def validate_backup_envelope(envelope: dict) -> None:
    """Refuse anything that is not a full-backup envelope, before any
    network call (upload) or before the caller sees the data (download)."""
    if not isinstance(envelope, dict):
        raise R2Error("Backup envelope must be a JSON object.")
    if envelope.get("format") != FULL_BACKUP_FORMAT:
        raise R2Error(
            f"Not a full-backup envelope: expected format "
            f"{FULL_BACKUP_FORMAT!r}, got {envelope.get('format')!r}."
        )
    if envelope.get("version") != FULL_BACKUP_VERSION:
        raise R2Error(
            f"Unsupported backup version: expected {FULL_BACKUP_VERSION}, "
            f"got {envelope.get('version')!r}."
        )


class R2Client:
    """S3-compatible R2 client for encrypted backup envelopes."""

    def __init__(self, config: R2Config | None = None) -> None:
        self.config = config or config_from_env()
        missing = self.config.missing()
        if missing:
            raise R2NotConfigured(
                "R2 is not configured — missing: " + ", ".join(missing) + ". "
                "Set the R2 endpoint, bucket and keys; no live call was made."
            )
        try:
            import boto3
            from botocore.config import Config as BotoConfig
        except ImportError as exc:
            raise R2Error(
                "boto3 is not installed in this environment; the R2 client "
                "cannot run without it."
            ) from exc
        self._s3 = boto3.client(
            "s3",
            endpoint_url=self.config.endpoint,
            region_name=self.config.region,
            aws_access_key_id=self.config.access_key_id,
            aws_secret_access_key=self.config.secret_access_key,
            config=BotoConfig(
                s3={"addressing_style": "path"},
                signature_version="s3v4",
            ),
        )

    # -- raw object operations (bytes in, bytes out) --------------------

    def put_object(self, key: str, data: bytes, content_type: str = "application/json") -> dict:
        """Upload bytes. Returns the key, size and ETag."""
        if not key:
            raise R2Error("An object key is required.")
        try:
            response = self._s3.put_object(
                Bucket=self.config.bucket,
                Key=key,
                Body=data,
                ContentType=content_type,
            )
        except Exception as exc:  # boto3 ClientError and friends
            raise R2Error(f"R2 upload failed for {key!r}: {exc}") from exc
        return {
            "key": key,
            "size_bytes": len(data),
            "etag": response.get("ETag"),
        }

    def get_object(self, key: str) -> bytes:
        """Download bytes (raises R2Error when the key is absent)."""
        if not key:
            raise R2Error("An object key is required.")
        try:
            response = self._s3.get_object(Bucket=self.config.bucket, Key=key)
            return response["Body"].read()
        except Exception as exc:
            raise R2Error(f"R2 download failed for {key!r}: {exc}") from exc

    def list_objects(self, prefix: str = "") -> list[dict]:
        """List objects (paginated). Each entry: key, size, last modified."""
        try:
            paginator = self._s3.get_paginator("list_objects_v2")
            out = []
            for page in paginator.paginate(Bucket=self.config.bucket, Prefix=prefix):
                for entry in page.get("Contents", []):
                    out.append(
                        {
                            "key": entry["Key"],
                            "size_bytes": entry["Size"],
                            "last_modified": entry["LastModified"].isoformat()
                            if entry.get("LastModified") is not None
                            else None,
                        }
                    )
            return out
        except Exception as exc:
            raise R2Error(f"R2 list failed for prefix {prefix!r}: {exc}") from exc

    def delete_object(self, key: str) -> bool:
        """Delete one object. Returns True (S3 delete is idempotent)."""
        if not key:
            raise R2Error("An object key is required.")
        try:
            self._s3.delete_object(Bucket=self.config.bucket, Key=key)
            return True
        except Exception as exc:
            raise R2Error(f"R2 delete failed for {key!r}: {exc}") from exc

    # -- backup-envelope operations -------------------------------------

    def upload_backup(self, key: str, envelope: dict) -> dict:
        """Upload one encrypted backup envelope (validated first)."""
        validate_backup_envelope(envelope)
        data = json.dumps(envelope, ensure_ascii=False, indent=2).encode("utf-8")
        return self.put_object(key, data)

    def download_backup(self, key: str) -> dict:
        """Download + validate one backup envelope."""
        raw = self.get_object(key)
        try:
            envelope = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise R2Error(f"R2 object {key!r} is not a JSON envelope: {exc}") from exc
        validate_backup_envelope(envelope)
        return envelope

    def list_backups(self, prefix: str = "") -> list[dict]:
        """List stored backup objects (same shape as list_objects)."""
        return self.list_objects(prefix=prefix)

    def delete_backup(self, key: str) -> bool:
        """Delete one stored backup."""
        return self.delete_object(key)
