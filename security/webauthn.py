"""Optional biometric authentication — WebAuthn platform authenticator
(Master Plan 1, Phase 13, plan §12).

What this is
------------
An OPTIONAL second factor for the owner, on top of the password login.
After signing in with the password, the owner can enrol this device's
platform authenticator (fingerprint / face / PIN — the biometric never
leaves the device) and later prove possession of the enrolled key with
``authenticate``. It is a second factor, not a password replacement:
there is deliberately NO passwordless login from a bare assertion —
an assertion only verifies after a password login, and the endpoint
says so. See ``documentation/security.md``.

What is verified (real verification, not a stub)
-----------------------------------------------
- Registration (``verify_registration``): the client-data challenge
  matches the challenge this server issued, the origin is one of the
  allowed origins, the RP ID hash matches, the User-Present flag is
  set, the attested credential data parses, and the COSE public key
  is a P-256 key. Attestation format ``"none"`` is accepted as-is;
  ``"packed"`` self-attestation is verified against the credential's
  own public key. Any other attestation format is refused.
- Authentication (``verify_assertion``): the client-data challenge
  matches, the origin is allowed, the RP ID hash matches, the
  User-Present flag is set, the ECDSA P-256 signature over
  ``authenticatorData || SHA-256(clientDataJSON)`` verifies with the
  stored public key, and the signature counter has not gone backwards
  (a counter that decreases means a cloned authenticator).

CBOR is decoded with the small decoder in this file (the ``cbor2`` /
``fido2`` / ``webauthn`` packages are not installed in this VM and no
new dependency is introduced for one ceremony). The decoder handles
the major types WebAuthn uses: unsigned/negative ints, byte/text
strings, arrays, maps, booleans and null. The matching encoder is
used by the tests to build authenticator responses with real keys.

Honest limits
-------------
- Whether a platform authenticator EXISTS on a machine can only be
  probed in the browser
  (``PublicKeyCredential.isUserVerifyingPlatformAuthenticatorAvailable()``).
  The server reports enrolled credentials only; the dashboard shows
  the browser's real answer. In this VM's headless Chromium there is
  no authenticator, so the dashboard honestly reports "not supported
  on this device".
- Live biometric verification on a real device is UNTESTED in this VM
  (no authenticator hardware, no fingerprint/face sensor). The
  ceremony code paths ARE unit-tested end to end with locally built
  authenticator responses signed by a real P-256 key.
"""

from __future__ import annotations

import base64
import hashlib
import hmac as hmac_mod
import json
import os
import secrets
import time
from dataclasses import dataclass, field

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import (
    decode_dss_signature,
    encode_dss_signature,
)

from database.models import WebAuthnCredential

CHALLENGE_TTL_SECONDS = 300
RP_NAME = "UNIQUE AI"

AUDIT_BIOMETRIC_ENROLLED = "security.biometric_enrolled"
AUDIT_BIOMETRIC_VERIFIED = "security.biometric_verified"
AUDIT_BIOMETRIC_REMOVED = "security.biometric_removed"


class WebAuthnError(ValueError):
    """A WebAuthn ceremony failed (message is safe to show)."""


# ---------------------------------------------------------------------------
# base64url helpers
# ---------------------------------------------------------------------------


def b64url_encode(raw: bytes) -> str:
    """URL-safe base64 without padding (the WebAuthn wire format)."""
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def b64url_decode(value: str) -> bytes:
    """Decode URL-safe base64 with or without padding."""
    if not isinstance(value, str):
        raise WebAuthnError("Expected a base64url string.")
    padded = value + "=" * (-len(value) % 4)
    try:
        return base64.urlsafe_b64decode(padded.encode("ascii"))
    except Exception as exc:
        raise WebAuthnError("Value is not valid base64url.") from exc


# ---------------------------------------------------------------------------
# Minimal CBOR codec (definite-length only — all WebAuthn uses it)
# ---------------------------------------------------------------------------


def cbor_encode(value) -> bytes:
    """Encode ints, bytes, str, bool, None, lists and dicts as CBOR."""
    if value is None:
        return b"\xf6"
    if value is True:
        return b"\xf5"
    if value is False:
        return b"\xf4"
    if isinstance(value, int):
        if value >= 0:
            return _cbor_head(0, value)
        return _cbor_head(1, -value - 1)
    if isinstance(value, bytes):
        return _cbor_head(2, len(value)) + value
    if isinstance(value, str):
        raw = value.encode("utf-8")
        return _cbor_head(3, len(raw)) + raw
    if isinstance(value, list):
        return _cbor_head(4, len(value)) + b"".join(cbor_encode(v) for v in value)
    if isinstance(value, dict):
        out = _cbor_head(5, len(value))
        for key, item in value.items():
            out += cbor_encode(key) + cbor_encode(item)
        return out
    raise WebAuthnError(f"Cannot CBOR-encode value of type {type(value).__name__}.")


def _cbor_head(major: int, value: int) -> bytes:
    prefix = major << 5
    if value < 24:
        return bytes([prefix | value])
    if value < 256:
        return bytes([prefix | 24, value])
    if value < 65536:
        return bytes([prefix | 25]) + value.to_bytes(2, "big")
    if value < 4294967296:
        return bytes([prefix | 26]) + value.to_bytes(4, "big")
    return bytes([prefix | 27]) + value.to_bytes(8, "big")


def cbor_decode(data: bytes):
    """Decode one CBOR value; returns (value, bytes_consumed)."""
    if not isinstance(data, (bytes, bytearray)):
        raise WebAuthnError("CBOR input must be bytes.")
    value, consumed = _cbor_decode_at(bytes(data), 0)
    return value, consumed


def _cbor_decode_at(data: bytes, pos: int):
    if pos >= len(data):
        raise WebAuthnError("Truncated CBOR data.")
    initial = data[pos]
    major = initial >> 5
    info = initial & 0x1F
    pos += 1
    if info < 24:
        value = info
    elif info == 24:
        if pos >= len(data):
            raise WebAuthnError("Truncated CBOR data.")
        value = data[pos]
        pos += 1
    elif info == 25:
        value = int.from_bytes(data[pos:pos + 2], "big")
        pos += 2
    elif info == 26:
        value = int.from_bytes(data[pos:pos + 4], "big")
        pos += 4
    elif info == 27:
        value = int.from_bytes(data[pos:pos + 8], "big")
        pos += 8
    elif info == 31:
        raise WebAuthnError("Indefinite-length CBOR is not supported.")
    else:
        raise WebAuthnError(f"Unsupported CBOR additional info {info}.")
    if major == 0:
        return value, pos
    if major == 1:
        return -value - 1, pos
    if major == 2:
        end = pos + value
        if end > len(data):
            raise WebAuthnError("Truncated CBOR byte string.")
        return data[pos:end], end
    if major == 3:
        end = pos + value
        if end > len(data):
            raise WebAuthnError("Truncated CBOR text string.")
        return data[pos:end].decode("utf-8"), end
    if major == 4:
        items = []
        for _ in range(value):
            item, pos = _cbor_decode_at(data, pos)
            items.append(item)
        return items, pos
    if major == 5:
        mapping = {}
        for _ in range(value):
            key, pos = _cbor_decode_at(data, pos)
            item, pos = _cbor_decode_at(data, pos)
            mapping[key] = item
        return mapping, pos
    if major == 7:
        if info == 20:
            return False, pos
        if info == 21:
            return True, pos
        if info == 22:
            return None, pos
        raise WebAuthnError(f"Unsupported CBOR simple value (major 7, info {info}).")
    raise WebAuthnError(f"Unsupported CBOR major type {major}.")


# ---------------------------------------------------------------------------
# Challenge store (server-side, in memory, short-lived)
# ---------------------------------------------------------------------------


@dataclass
class ChallengeStore:
    """One-time challenges, keyed by (user_id, purpose).

    Held on the app instance (``app.state.webauthn_challenges``) — a
    desktop app with one owner and one process. A challenge is consumed
    on first use and expires after 5 minutes; a replayed or expired
    challenge fails the ceremony.
    """

    _challenges: dict = field(default_factory=dict)

    def issue(self, user_id: int, purpose: str) -> str:
        challenge = b64url_encode(secrets.token_bytes(32))
        self._challenges[(user_id, purpose)] = (
            challenge,
            time.monotonic() + CHALLENGE_TTL_SECONDS,
        )
        return challenge

    def consume(self, user_id: int, purpose: str, challenge: str) -> bool:
        """True only when the challenge matches a live, unexpired one —
        and it is removed either way, so it can never be replayed."""
        stored = self._challenges.pop((user_id, purpose), None)
        if stored is None:
            return False
        expected, expires_at = stored
        if time.monotonic() > expires_at:
            return False
        return hmac_mod.compare_digest(expected, challenge or "")


# ---------------------------------------------------------------------------
# Authenticator data parsing
# ---------------------------------------------------------------------------


def _parse_client_data(raw: bytes, expected_type: str) -> dict:
    try:
        client_data = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        raise WebAuthnError("clientDataJSON is not valid JSON.") from exc
    if not isinstance(client_data, dict):
        raise WebAuthnError("clientDataJSON is not a JSON object.")
    if client_data.get("type") != expected_type:
        raise WebAuthnError(
            f"clientData type must be {expected_type!r}, got {client_data.get('type')!r}."
        )
    if not isinstance(client_data.get("challenge"), str):
        raise WebAuthnError("clientDataJSON has no challenge.")
    if not isinstance(client_data.get("origin"), str):
        raise WebAuthnError("clientDataJSON has no origin.")
    return client_data


def _check_origin(origin: str, rp_id: str, allowed_origins: list[str]) -> None:
    """The origin must be an explicitly allowed origin, or a
    localhost/127.0.0.1 origin whose host matches the RP ID. Anything
    else (a phishing site replaying the ceremony) is refused."""
    if origin in allowed_origins:
        return
    from urllib.parse import urlparse

    host = (urlparse(origin).hostname or "").lower()
    if host in ("localhost", "127.0.0.1") and host == rp_id.lower():
        return
    raise WebAuthnError(f"Origin {origin!r} is not allowed for this RP.")


def _rp_id_hash(rp_id: str) -> bytes:
    return hashlib.sha256(rp_id.encode("utf-8")).digest()


def _parse_auth_data(auth_data: bytes, rp_id: str, *, attested: bool) -> dict:
    """Parse authenticator data: rpIdHash (32) + flags (1) + signCount
    (4) [+ attested credential data when the AT flag is set]."""
    if len(auth_data) < 37:
        raise WebAuthnError("Authenticator data is too short.")
    if auth_data[:32] != _rp_id_hash(rp_id):
        raise WebAuthnError("RP ID hash in authenticator data does not match.")
    flags = auth_data[32]
    if not flags & 0x01:
        raise WebAuthnError("User-Present flag is not set — no user was present.")
    sign_count = int.from_bytes(auth_data[33:37], "big")
    out: dict = {"flags": flags, "sign_count": sign_count}
    if not attested:
        return out
    if not flags & 0x40:
        raise WebAuthnError("Attested-credential-data flag is not set.")
    pos = 37
    if len(auth_data) < pos + 18:
        raise WebAuthnError("Attested credential data is truncated.")
    out["aaguid"] = auth_data[pos:pos + 16]
    pos += 16
    cred_id_len = int.from_bytes(auth_data[pos:pos + 2], "big")
    pos += 2
    if len(auth_data) < pos + cred_id_len:
        raise WebAuthnError("Credential ID is truncated.")
    out["credential_id"] = auth_data[pos:pos + cred_id_len]
    pos += cred_id_len
    cose_key, _consumed = cbor_decode(auth_data[pos:])
    if not isinstance(cose_key, dict):
        raise WebAuthnError("COSE public key is not a CBOR map.")
    out["cose_key"] = cose_key
    return out


def _ec_public_key_bytes(cose_key: dict) -> bytes:
    """Raw uncompressed P-256 point (0x04 || x || y) for a COSE key.

    Requires kty=2 (EC2), alg=-7 (ES256), crv=1 (P-256)."""
    if cose_key.get(1) != 2:
        raise WebAuthnError("Only EC2 COSE keys (kty=2) are supported.")
    if cose_key.get(3) != -7:
        raise WebAuthnError("Only ES256 (alg=-7) COSE keys are supported.")
    if cose_key.get(-1) != 1:
        raise WebAuthnError("Only the P-256 curve (crv=1) is supported.")
    x = cose_key.get(-2)
    y = cose_key.get(-3)
    if not isinstance(x, bytes) or len(x) != 32:
        raise WebAuthnError("COSE key has no valid x coordinate.")
    if not isinstance(y, bytes) or len(y) != 32:
        raise WebAuthnError("COSE key has no valid y coordinate.")
    return b"\x04" + x + y


def _ec_public_key_from_bytes(raw: bytes):
    """A ``cryptography`` public key from a stored raw point."""
    if len(raw) != 65 or raw[0] != 0x04:
        raise WebAuthnError("Stored public key is not a raw P-256 point.")
    x = int.from_bytes(raw[1:33], "big")
    y = int.from_bytes(raw[33:65], "big")
    try:
        return ec.EllipticCurvePublicNumbers(x, y, ec.SECP256R1()).public_key()
    except ValueError as exc:
        raise WebAuthnError("Stored public key is not a valid P-256 point.") from exc


# ---------------------------------------------------------------------------
# Registration ceremony
# ---------------------------------------------------------------------------


def registration_options(
    user_id: int,
    username: str,
    display_name: str,
    rp_id: str,
    challenge: str,
    existing_credential_ids: list[str],
) -> dict:
    """The ``PublicKeyCredentialCreationOptions`` the browser passes to
    ``navigator.credentials.create()``. Attestation is ``"none"``: the
    server does not need (or store) attestation certificates — it
    verifies the key itself."""
    return {
        "rp": {"id": rp_id, "name": RP_NAME},
        "user": {
            "id": b64url_encode(str(user_id).encode("utf-8")),
            "name": username,
            "displayName": display_name or username,
        },
        "challenge": challenge,
        "pubKeyCredParams": [{"type": "public-key", "alg": -7}],
        "timeout": 60000,
        "attestation": "none",
        "authenticatorSelection": {
            "authenticatorAttachment": "platform",
            "userVerification": "required",
            "residentKey": "preferred",
        },
        "excludeCredentials": [
            {"type": "public-key", "id": cred_id}
            for cred_id in existing_credential_ids
        ],
    }


def verify_registration(
    credential: dict,
    *,
    rp_id: str,
    allowed_origins: list[str],
    expected_challenge: str,
) -> dict:
    """Verify a ``navigator.credentials.create()`` response.

    Returns ``{"credential_id", "public_key", "sign_count", "name"}``
    (public key as base64url of the raw point) ready to store. Raises
    WebAuthnError on any failure. ``expected_challenge`` must already
    have been consumed from the challenge store by the caller.
    """
    if not isinstance(credential, dict):
        raise WebAuthnError("Credential response must be a JSON object.")
    raw_id = credential.get("id")
    if not isinstance(raw_id, str) or not raw_id:
        raise WebAuthnError("Credential response has no id.")
    response = credential.get("response")
    if not isinstance(response, dict):
        raise WebAuthnError("Credential response has no response object.")
    try:
        client_data_raw = b64url_decode(response.get("clientDataJSON", ""))
        attestation_raw = b64url_decode(response.get("attestationObject", ""))
    except WebAuthnError:
        raise
    except Exception as exc:
        raise WebAuthnError("Credential response fields are not valid base64url.") from exc
    client_data = _parse_client_data(client_data_raw, "webauthn.create")
    if not hmac_mod.compare_digest(client_data["challenge"], expected_challenge):
        raise WebAuthnError("Challenge does not match the one this server issued.")
    _check_origin(client_data["origin"], rp_id, allowed_origins)
    attestation, _ = cbor_decode(attestation_raw)
    if not isinstance(attestation, dict):
        raise WebAuthnError("Attestation object is not a CBOR map.")
    fmt = attestation.get("fmt")
    auth_data = attestation.get("authData")
    if not isinstance(auth_data, bytes):
        raise WebAuthnError("Attestation object has no authenticator data.")
    parsed = _parse_auth_data(auth_data, rp_id, attested=True)
    public_key = _ec_public_key_bytes(parsed["cose_key"])
    if fmt == "none":
        att_stmt = attestation.get("attStmt", {})
        if att_stmt not in ({}, None):
            raise WebAuthnError("Attestation format 'none' must carry an empty attStmt.")
    elif fmt == "packed":
        # Self-attestation: the attestation signature verifies with the
        # credential's own public key over authData || clientDataHash.
        att_stmt = attestation.get("attStmt")
        if not isinstance(att_stmt, dict) or att_stmt.get("alg") != -7:
            raise WebAuthnError("Packed attestation must carry alg -7 (ES256).")
        signature = att_stmt.get("sig")
        if not isinstance(signature, bytes):
            raise WebAuthnError("Packed attestation has no signature.")
        _verify_es256_signature(
            _ec_public_key_from_bytes(public_key),
            signature,
            auth_data + hashlib.sha256(client_data_raw).digest(),
        )
    else:
        raise WebAuthnError(f"Attestation format {fmt!r} is not supported.")
    return {
        "credential_id": raw_id,
        "public_key": b64url_encode(public_key),
        "sign_count": parsed["sign_count"],
        "name": (credential.get("name") or "This device").strip()[:128] or "This device",
    }


# ---------------------------------------------------------------------------
# Authentication ceremony
# ---------------------------------------------------------------------------


def authentication_options(
    challenge: str, credential_ids: list[str], rp_id: str
) -> dict:
    """The ``PublicKeyCredentialRequestOptions`` for
    ``navigator.credentials.get()``."""
    return {
        "challenge": challenge,
        "rpId": rp_id,
        "timeout": 60000,
        "userVerification": "preferred",
        "allowCredentials": [
            {"type": "public-key", "id": cred_id} for cred_id in credential_ids
        ],
    }


def _verify_es256_signature(public_key, signature: bytes, signed_data: bytes) -> None:
    """Verify a raw (r||s) ES256 signature. Raises WebAuthnError."""
    if len(signature) != 64:
        raise WebAuthnError("ES256 signature must be 64 bytes (r||s).")
    r = int.from_bytes(signature[:32], "big")
    s = int.from_bytes(signature[32:], "big")
    try:
        public_key.verify(
            encode_dss_signature(r, s),
            signed_data,
            ec.ECDSA(hashes.SHA256()),
        )
    except InvalidSignature as exc:
        raise WebAuthnError("Signature does not verify with the stored public key.") from exc


def verify_assertion(
    assertion: dict,
    *,
    rp_id: str,
    allowed_origins: list[str],
    expected_challenge: str,
    credential_row: WebAuthnCredential,
) -> int:
    """Verify a ``navigator.credentials.get()`` response against a
    stored credential. Returns the NEW signature counter to store.
    Raises WebAuthnError on any failure."""
    if not isinstance(assertion, dict):
        raise WebAuthnError("Assertion response must be a JSON object.")
    raw_id = assertion.get("id")
    if raw_id != credential_row.credential_id:
        raise WebAuthnError("Assertion is for a different credential than the one requested.")
    response = assertion.get("response")
    if not isinstance(response, dict):
        raise WebAuthnError("Assertion response has no response object.")
    try:
        client_data_raw = b64url_decode(response.get("clientDataJSON", ""))
        auth_data = b64url_decode(response.get("authenticatorData", ""))
        signature = b64url_decode(response.get("signature", ""))
    except WebAuthnError:
        raise
    client_data = _parse_client_data(client_data_raw, "webauthn.get")
    if not hmac_mod.compare_digest(client_data["challenge"], expected_challenge):
        raise WebAuthnError("Challenge does not match the one this server issued.")
    _check_origin(client_data["origin"], rp_id, allowed_origins)
    parsed = _parse_auth_data(auth_data, rp_id, attested=False)
    public_key = _ec_public_key_from_bytes(b64url_decode(credential_row.public_key))
    _verify_es256_signature(
        public_key,
        signature,
        auth_data + hashlib.sha256(client_data_raw).digest(),
    )
    new_count = parsed["sign_count"]
    stored_count = credential_row.sign_count or 0
    if new_count != 0 and stored_count != 0 and new_count <= stored_count:
        raise WebAuthnError(
            "Signature counter did not increase — the authenticator may be cloned."
        )
    return new_count
