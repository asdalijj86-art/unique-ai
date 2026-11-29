"""Outbound-network helpers for the voice pipeline (Phase 11).

This VM reaches the internet only through an authenticated egress
proxy that also terminates TLS with its own CA (see
``browser/egress_relay.py`` for the Chromium side of the same story).
Two environment quirks bite stock HTTP clients here:

1. ``edge-tts`` pins ``ssl.create_default_context(cafile=certifi.where())``
   and ``httpx`` defaults to certifi too — neither bundle contains the
   egress CA, so both fail with ``CERTIFICATE_VERIFY_FAILED`` even
   though the CA is installed system-wide. The fix is a plain
   ``ssl.create_default_context()``, which honours ``SSL_CERT_FILE``
   (``/run/hatch/egress-tls/ca-bundle.pem`` in this VM) — verified
   live: the same request succeeds with the default context.
2. ``httpx`` with ``trust_env=True`` chokes on this VM's ``NO_PROXY``
   (it contains bracketed IPv6 literals such as ``[::1]`` and raises
   ``InvalidURL: Invalid port: ':1]'``). Passing the proxy explicitly
   with ``trust_env=False`` avoids that entirely.

On a normal network (no proxy in the environment) both helpers degrade
gracefully: :func:`resolve_proxy` returns ``None`` and
:func:`default_ssl_context` is just the system default.
"""

from __future__ import annotations

import os
import ssl
from urllib.parse import urlparse


def resolve_proxy() -> str | None:
    """The outbound proxy URL from the environment, if one is set.

    Returns the full URL (credentials included — it is only ever passed
    to an HTTP client in-process, never logged or returned by the API).
    ``None`` means direct internet.
    """
    raw = (
        os.environ.get("HTTPS_PROXY")
        or os.environ.get("HTTP_PROXY")
        or os.environ.get("ALL_PROXY")
        or ""
    ).strip()
    if not raw:
        return None
    parsed = urlparse(raw)
    if not parsed.hostname or not parsed.port:
        return None
    return raw


def default_ssl_context() -> ssl.SSLContext:
    """A TLS context that trusts the system CA bundle (and therefore
    the egress MITM CA via ``SSL_CERT_FILE`` when one is configured).
    Never ``ssl=False`` and never a pinned certifi bundle."""
    return ssl.create_default_context()
