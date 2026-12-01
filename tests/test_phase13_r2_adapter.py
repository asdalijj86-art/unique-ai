"""Phase 13 — R2 adapter tests (re-audit 2026-12-01, List 2 items 6 + 64).

The client is tested against a LOCAL stub S3 server on loopback — NEVER
a real R2 endpoint; no credentials exist. The stub is a real HTTP
server (like the Phase 6 local server): it stores objects in memory,
answers the S3 XML list shape, and VERIFIES every request's SigV4
signature by recomputing it from the shared secret. A request with a
bad or missing signature fails the test — the client must really sign.
"""

from __future__ import annotations

import hashlib
import hmac
import http.server
import json
import re
import socket
import threading
import urllib.parse

import pytest

from cloud.cloud_backup import (
    ENV_ACCESS_KEY,
    ENV_BUCKET,
    ENV_ENDPOINT,
    ENV_SECRET_KEY,
    R2Client,
    R2Config,
    R2Error,
    R2NotConfigured,
    is_configured,
)

_FAKE_ACCESS = "test-access-key"
_FAKE_SECRET = "test-secret-key-1234567890abcdef"
_FAKE_BUCKET = "test-bucket"
_FAKE_REGION = "auto"


def _hmac(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()


def verify_sigv4(handler: http.server.BaseHTTPRequestHandler, secret: str) -> tuple[bool, str]:
    """Recompute the SigV4 signature for the request the stub received.

    Returns (ok, detail). This is the same algorithm boto3 uses; the
    stub takes the SignedHeaders list + scope from the Authorization
    header itself, so it adapts to whatever boto3 signs.
    """
    auth = handler.headers.get("Authorization", "")
    match = re.match(
        r"AWS4-HMAC-SHA256 Credential=([^,]+), "
        r"SignedHeaders=([^,]+), Signature=([0-9a-f]{64})$",
        auth,
    )
    if not match:
        return False, f"bad Authorization shape: {auth[:80]!r}"
    credential, signed_headers, signature = match.groups()
    try:
        _access_key, date, region, service, _scope = credential.split("/")
    except ValueError:
        return False, f"bad credential scope: {credential!r}"
    if service != "s3" or _scope != "aws4_request":
        return False, f"bad scope: {credential!r}"
    amz_date = handler.headers.get("X-Amz-Date", "")
    if not amz_date.startswith(date):
        return False, f"X-Amz-Date {amz_date!r} does not match scope date {date!r}"
    payload_hash = handler.headers.get("X-Amz-Content-Sha256", "")

    parsed = urllib.parse.urlparse(handler.path)
    canonical_uri = parsed.path or "/"
    query = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
    canonical_qs = "&".join(
        f"{urllib.parse.quote(k, safe='~')}={urllib.parse.quote(v, safe='~')}"
        for k, v in sorted(query)
    )
    canonical_headers = "".join(
        f"{name}:{handler.headers.get(name, '').strip()}\n"
        for name in signed_headers.split(";")
    )
    canonical_request = "\n".join(
        [
            handler.command,
            canonical_uri,
            canonical_qs,
            canonical_headers,
            signed_headers,
            payload_hash,
        ]
    )
    scope = f"{date}/{region}/s3/aws4_request"
    string_to_sign = "\n".join(
        [
            "AWS4-HMAC-SHA256",
            amz_date,
            scope,
            hashlib.sha256(canonical_request.encode("utf-8")).hexdigest(),
        ]
    )
    k_date = _hmac(("AWS4" + secret).encode("utf-8"), date)
    k_region = _hmac(k_date, region)
    k_service = _hmac(k_region, "s3")
    k_signing = _hmac(k_service, "aws4_request")
    expected = hmac.new(k_signing, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()
    if expected != signature:
        return False, f"signature mismatch: expected {expected}, got {signature}"
    return True, "ok"


class _FakeS3Handler(http.server.BaseHTTPRequestHandler):
    """In-memory S3: PUT/GET/DELETE objects, list-type=2 listing."""

    store: dict = {}
    requests_log: list = []

    def _auth_check(self) -> bool:
        ok, detail = verify_sigv4(self, _FAKE_SECRET)
        self.requests_log.append(
            {
                "method": self.command,
                "path": self.path,
                "auth_ok": ok,
                "auth_detail": detail,
                "auth_header": self.headers.get("Authorization", "")[:60],
            }
        )
        return ok

    def _key(self) -> str:
        parsed = urllib.parse.urlparse(self.path)
        parts = parsed.path.lstrip("/").split("/", 1)
        return parts[1] if len(parts) == 2 else ""

    def _send(self, code, data, ctype="application/xml", extra=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(data)

    def do_PUT(self):  # noqa: N802 - stdlib name
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length) if length else b""
        if not self._auth_check():
            self._send(403, b"bad signature", "text/plain")
            return
        self.store[self._key()] = body
        self._send(
            200, b"", extra={"ETag": f'"{hashlib.md5(body).hexdigest()}"'}
        )

    def do_GET(self):  # noqa: N802 - stdlib name
        parsed = urllib.parse.urlparse(self.path)
        query = dict(urllib.parse.parse_qsl(parsed.query))
        if not self._auth_check():
            self._send(403, b"bad signature", "text/plain")
            return
        if query.get("list-type") == "2":
            prefix = query.get("prefix", "")
            items = "".join(
                f"<Contents><Key>{k}</Key><Size>{len(v)}</Size>"
                f"<LastModified>2026-12-01T00:00:00.000Z</LastModified></Contents>"
                for k, v in sorted(self.store.items())
                if k.startswith(prefix)
            )
            body = (
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
                f"<Name>{_FAKE_BUCKET}</Name>"
                f"<Prefix>{prefix}</Prefix>"
                "<KeyCount>"
                f"{len([k for k in self.store if k.startswith(prefix)])}"
                "</KeyCount><MaxKeys>1000</MaxKeys><IsTruncated>false</IsTruncated>"
                f"{items}</ListBucketResult>"
            ).encode("utf-8")
            self._send(200, body)
            return
        key = self._key()
        if key not in self.store:
            body = (
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<Error><Code>NoSuchKey</Code><Message>not found</Message></Error>'
            ).encode("utf-8")
            self._send(404, body)
            return
        self._send(200, self.store[key], "application/octet-stream")

    def do_DELETE(self):  # noqa: N802 - stdlib name
        if not self._auth_check():
            self._send(403, b"bad signature", "text/plain")
            return
        self.store.pop(self._key(), None)
        self._send(204, b"")

    def log_message(self, *args):  # silence the stub
        pass


@pytest.fixture()
def fake_s3():
    _FakeS3Handler.store = {}
    _FakeS3Handler.requests_log = []
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    server = http.server.ThreadingHTTPServer(("127.0.0.1", port), _FakeS3Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield (
            f"http://127.0.0.1:{port}",
            _FakeS3Handler.store,
            _FakeS3Handler.requests_log,
        )
    finally:
        server.shutdown()


def _client(endpoint: str) -> R2Client:
    return R2Client(
        R2Config(
            endpoint=endpoint,
            bucket=_FAKE_BUCKET,
            access_key_id=_FAKE_ACCESS,
            secret_access_key=_FAKE_SECRET,
            region=_FAKE_REGION,
        )
    )


def _envelope(backup_id="drill-backup-1") -> dict:
    return {
        "format": "unique-ai-full-backup",
        "version": 1,
        "id": backup_id,
        "created_at": "2026-12-01T00:00:00+00:00",
        "encrypted": False,
        "data": {"memories": [{"content": "drill"}]},
    }


def _assert_all_signed(requests_log) -> None:
    assert requests_log, "the stub saw no requests at all"
    for entry in requests_log:
        assert entry["auth_ok"] is True, (
            f"{entry['method']} {entry['path']}: {entry['auth_detail']}"
        )
        assert entry["auth_header"].startswith("AWS4-HMAC-SHA256 Credential=")


def test_r2_not_configured_without_env(monkeypatch):
    for var in (ENV_ENDPOINT, ENV_BUCKET, ENV_ACCESS_KEY, ENV_SECRET_KEY):
        monkeypatch.delenv(var, raising=False)
    assert is_configured() is False
    with pytest.raises(R2NotConfigured, match="missing"):
        R2Client()


def test_r2_config_from_env_builds(monkeypatch, fake_s3):
    endpoint, _store, _log = fake_s3
    monkeypatch.setenv(ENV_ENDPOINT, endpoint)
    monkeypatch.setenv(ENV_BUCKET, _FAKE_BUCKET)
    monkeypatch.setenv(ENV_ACCESS_KEY, _FAKE_ACCESS)
    monkeypatch.setenv(ENV_SECRET_KEY, _FAKE_SECRET)
    assert is_configured() is True
    client = R2Client()  # from env
    assert client.config.bucket == _FAKE_BUCKET


def test_r2_upload_download_round_trip(fake_s3):
    endpoint, store, requests_log = fake_s3
    client = _client(endpoint)
    envelope = _envelope()

    uploaded = client.upload_backup("backups/drill-backup-1.json", envelope)
    assert uploaded["key"] == "backups/drill-backup-1.json"
    assert uploaded["size_bytes"] > 0
    assert uploaded["etag"]
    # The exact bytes landed in the stub store.
    stored = json.loads(store["backups/drill-backup-1.json"].decode("utf-8"))
    assert stored == envelope

    downloaded = client.download_backup("backups/drill-backup-1.json")
    assert downloaded == envelope

    _assert_all_signed(requests_log)


def test_r2_list_and_delete(fake_s3):
    endpoint, _store, requests_log = fake_s3
    client = _client(endpoint)
    client.upload_backup("backups/a.json", _envelope("a"))
    client.upload_backup("backups/b.json", _envelope("b"))

    listed = client.list_backups(prefix="backups/")
    assert [entry["key"] for entry in listed] == ["backups/a.json", "backups/b.json"]
    assert all(entry["size_bytes"] > 0 for entry in listed)
    assert all(entry["last_modified"] for entry in listed)

    assert client.delete_backup("backups/a.json") is True
    listed = client.list_backups(prefix="backups/")
    assert [entry["key"] for entry in listed] == ["backups/b.json"]
    _assert_all_signed(requests_log)


def test_r2_rejects_bad_envelope_before_any_network_call(fake_s3):
    endpoint, store, requests_log = fake_s3
    client = _client(endpoint)

    with pytest.raises(R2Error, match="Not a full-backup envelope"):
        client.upload_backup("backups/bad.json", {"format": "something-else", "version": 1})
    assert requests_log == [], "a rejected envelope must never reach the network"

    # A stored object that is not a backup envelope is refused on download.
    client.put_object("backups/not-a-backup.json", b'{"hello": "world"}')
    requests_log.clear()
    with pytest.raises(R2Error, match="Not a full-backup envelope"):
        client.download_backup("backups/not-a-backup.json")


def test_r2_missing_key_download_is_a_clear_error(fake_s3):
    endpoint, _store, _log = fake_s3
    client = _client(endpoint)
    with pytest.raises(R2Error, match="download failed"):
        client.download_backup("backups/does-not-exist.json")


def test_r2_raw_bytes_round_trip(fake_s3):
    endpoint, store, requests_log = fake_s3
    client = _client(endpoint)
    payload = bytes(range(256)) * 4
    result = client.put_object("raw/blob.bin", payload, content_type="application/octet-stream")
    assert result["size_bytes"] == len(payload)
    assert client.get_object("raw/blob.bin") == payload
    _assert_all_signed(requests_log)
