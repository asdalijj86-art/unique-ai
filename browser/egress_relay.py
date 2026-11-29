"""Loopback egress relay (Master Plan 1, Phase 8, plan §5).

Why this exists
---------------
This development VM reaches the internet only through an authenticated
egress proxy (``HTTPS_PROXY`` / ``HTTP_PROXY`` in the environment) that
also terminates TLS with its own CA. Two facts about that proxy make a
stock Chromium unable to use it:

1. Chromium never sends ``Proxy-Authorization`` preemptively — it waits
   for a ``407`` challenge. This proxy answers a missing credential
   with ``403 "The proxy did not authorize this connection."``
   (``policy_denied``) instead of ``407``, so Chromium never gets the
   chance to retry with credentials and every tunnel fails with
   ``ERR_TUNNEL_CONNECTION_FAILED``. Verified with Chromium's own net
   log (``--log-net-log``): the CONNECT went out without credentials
   and the proxy answered 403.
2. The proxy MITMs TLS (its presented chain is issued by a sandbox
   egress CA), so strict certificate validation also fails in Chromium
   (``ERR_CERT_AUTHORITY_INVALID``); the CA bundle it uses
   (``SSL_CERT_FILE``) is not honoured by Chromium's certificate
   verifier.

The relay fixes (1) only: it listens on ``127.0.0.1`` (loopback, never
exposed), accepts Chromium's plain (unauthenticated) requests, re-issues
them to the egress proxy WITH a ``Basic`` credential header, and splices
the bytes through. It never logs, stores or prints the credential —
the credential is read from the environment at start-up and lives only
in memory. Point (2) is handled by the workspace manager, which turns
on ``ignore_https_errors`` ONLY while this relay is in use (i.e. only
behind this MITM proxy); on a normal network certificate validation
stays on.

On a machine with direct internet (no proxy in the environment) or an
unauthenticated proxy, the relay is never started at all — see
:func:`resolve_upstream_proxy`.
"""

from __future__ import annotations

import base64
import os
import socket
import threading
from urllib.parse import urlparse

_BUFFER_SIZE = 65536
_CONNECT_TIMEOUT = 30


class RelayError(ValueError):
    """The relay could not be configured or started."""


def resolve_upstream_proxy() -> dict | None:
    """The proxy the environment configures, if any.

    Returns ``None`` when no proxy is configured (direct internet), or
    ``{"server": ..., "username": ..., "password": ...}`` (username /
    password are ``None`` when the proxy URL carries no credentials).
    Only the ``HTTPS_PROXY`` / ``HTTP_PROXY`` environment variables are
    read — nothing is invented, and no credential is ever logged.
    """
    raw = os.environ.get("HTTPS_PROXY") or os.environ.get("HTTP_PROXY") or ""
    raw = raw.strip()
    if not raw:
        return None
    parsed = urlparse(raw)
    if not parsed.hostname or not parsed.port:
        raise RelayError(
            "Proxy URL in HTTPS_PROXY/HTTP_PROXY has no host or port."
        )
    return {
        "server": f"{parsed.scheme or 'http'}://{parsed.hostname}:{parsed.port}",
        "username": parsed.username,
        "password": parsed.password,
    }


def upstream_needs_relay(proxy: dict | None) -> bool:
    """True when Chromium cannot authenticate to ``proxy`` on its own.

    That is the case exactly when the proxy carries credentials:
    Chromium waits for a 407 and this environment's proxy answers 403
    instead, so the credentials must be injected preemptively by the
    relay. An unauthenticated proxy is used directly by Chromium.
    """
    return bool(proxy and proxy.get("username") and proxy.get("password"))


class EgressRelay:
    """A minimal loopback HTTP proxy that injects proxy credentials.

    Listens on ``127.0.0.1`` on an ephemeral port. Handles:

    - ``CONNECT host:port`` — opens a TCP connection to the upstream
      proxy, sends ``CONNECT`` with ``Proxy-Authorization: Basic ...``,
      and, on ``200 Connection Established``, splices bytes in both
      directions until either side closes.
    - Plain ``http://`` requests — forwards the request to the
      upstream proxy with the credential header and relays the
      response back.
    - Loopback targets (``localhost`` / ``127.*`` / ``::1``) are
      connected to DIRECTLY, never sent to the upstream proxy: from
      the proxy's network that address would mean the proxy itself.
      This also covers Chromium sending loopback requests to its
      configured proxy (its bypass flag does not bypass them here).

    All sockets are loopback or to the configured upstream proxy; the
    relay never accepts a connection from another host.
    """

    def __init__(self, upstream_url: str) -> None:
        parsed = urlparse(upstream_url)
        if not parsed.hostname or not parsed.port:
            raise RelayError("Upstream proxy URL has no host or port.")
        if not parsed.username or not parsed.password:
            raise RelayError(
                "EgressRelay needs an upstream proxy URL with credentials."
            )
        self._upstream = (parsed.hostname, parsed.port)
        credentials = f"{parsed.username}:{parsed.password}".encode()
        self._auth_header = (
            "Basic " + base64.b64encode(credentials).decode()
        )
        self._listener: socket.socket | None = None
        self._accept_thread: threading.Thread | None = None
        self._stopped = threading.Event()
        self._port: int | None = None

    @property
    def url(self) -> str:
        """The loopback URL Chromium should use as its proxy."""
        if self._port is None:
            raise RelayError("EgressRelay is not started.")
        return f"http://127.0.0.1:{self._port}"

    def start(self) -> str:
        """Bind the loopback listener and start accepting. Returns the URL."""
        if self._listener is not None:
            return self.url
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(("127.0.0.1", 0))
        listener.listen(64)
        listener.settimeout(0.5)
        self._listener = listener
        self._port = listener.getsockname()[1]
        self._stopped.clear()
        thread = threading.Thread(
            target=self._accept_loop, name="egress-relay", daemon=True
        )
        thread.start()
        self._accept_thread = thread
        return self.url

    def stop(self) -> None:
        """Stop accepting. In-flight relays are daemon threads and end
        when either side closes; no credential is retained afterwards."""
        self._stopped.set()
        listener, self._listener = self._listener, None
        if listener is not None:
            try:
                listener.close()
            except OSError:
                pass
        self._port = None
        self._auth_header = ""

    def _accept_loop(self) -> None:
        assert self._listener is not None
        while not self._stopped.is_set():
            try:
                client, _address = self._listener.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(
                target=self._handle, args=(client,), daemon=True
            ).start()

    # -- per-connection handling -------------------------------------------

    @staticmethod
    def _read_headers(conn: socket.socket) -> tuple[str, bytes]:
        """Read until the end of the HTTP headers. Returns the header
        text and any bytes already read past it."""
        data = b""
        while b"\r\n\r\n" not in data:
            chunk = conn.recv(_BUFFER_SIZE)
            if not chunk:
                break
            data += chunk
            if len(data) > 65536:
                break
        head, separator, rest = data.partition(b"\r\n\r\n")
        if not separator:
            return "", b""
        return head.decode("latin-1"), rest

    @staticmethod
    def _relay(source: socket.socket, target: socket.socket) -> None:
        """Copy bytes from ``source`` to ``target`` until EOF or error."""
        try:
            while True:
                chunk = source.recv(_BUFFER_SIZE)
                if not chunk:
                    break
                target.sendall(chunk)
        except OSError:
            pass
        finally:
            try:
                target.shutdown(socket.SHUT_WR)
            except OSError:
                pass

    @staticmethod
    def _is_loopback(host: str | None) -> bool:
        """True for loopback hosts — the relay itself, local test
        servers, the app server. A loopback target must NEVER be sent
        to the egress proxy: from the proxy's network the address
        means the proxy's own loopback, so the request dies there.
        Chromium also routes loopback requests to its configured proxy
        in this build (its ``--proxy-bypass-list=<-loopback>`` flag,
        which Playwright always adds, does not bypass them — verified
        2026-11-29), so the relay is the place that must get this
        right: loopback targets are connected to directly."""
        if not host:
            return False
        host = host.strip().lower().strip("[]")
        return (
            host == "localhost"
            or host == "::1"
            or host == "127.0.0.1"
            or host.startswith("127.")
        )

    @staticmethod
    def _splice(client: socket.socket, other: socket.socket, rest: bytes) -> None:
        """Bidirectional byte splice between client and ``other``."""
        if rest:
            client.sendall(rest)
        first = threading.Thread(
            target=EgressRelay._relay, args=(client, other), daemon=True
        )
        second = threading.Thread(
            target=EgressRelay._relay, args=(other, client), daemon=True
        )
        first.start()
        second.start()
        first.join()
        second.join()

    def _handle(self, client: socket.socket) -> None:
        upstream: socket.socket | None = None
        try:
            client.settimeout(_CONNECT_TIMEOUT)
            head, rest = self._read_headers(client)
            lines = head.split("\r\n")
            if not lines or not lines[0]:
                return
            parts = lines[0].split(" ", 2)
            if len(parts) != 3:
                return
            method, target, _version = parts
            if method.upper() == "CONNECT":
                host, _, port = target.rpartition(":")
                if self._is_loopback(host):
                    upstream = socket.create_connection(
                        (host, int(port)), timeout=_CONNECT_TIMEOUT
                    )
                    client.sendall(
                        b"HTTP/1.1 200 Connection Established\r\n\r\n"
                    )
                    self._splice(client, upstream, rest)
                else:
                    upstream = socket.create_connection(
                        self._upstream, timeout=_CONNECT_TIMEOUT
                    )
                    self._handle_connect(client, upstream, target, rest)
            else:
                parsed = urlparse(target)
                if parsed.netloc and self._is_loopback(parsed.hostname):
                    upstream = socket.create_connection(
                        (parsed.hostname, parsed.port or 80),
                        timeout=_CONNECT_TIMEOUT,
                    )
                    self._handle_plain_http_direct(
                        client, upstream, method, parsed, lines, rest
                    )
                elif parsed.netloc:
                    upstream = socket.create_connection(
                        self._upstream, timeout=_CONNECT_TIMEOUT
                    )
                    self._handle_plain_http(client, upstream, lines, rest)
                else:
                    return
        except Exception:
            # A relay failure must never leak a credential or crash the
            # browser thread; the client simply sees a dropped request.
            pass
        finally:
            try:
                client.close()
            except OSError:
                pass
            if upstream is not None:
                try:
                    upstream.close()
                except OSError:
                    pass

    def _handle_plain_http_direct(
        self,
        client: socket.socket,
        upstream: socket.socket,
        method: str,
        parsed,
        lines: list[str],
        rest: bytes,
    ) -> None:
        """Forward a plain-HTTP request straight to a loopback server
        (origin-form request line — the target server is not a proxy)."""
        origin = parsed.path or "/"
        if parsed.query:
            origin += "?" + parsed.query
        forwarded = [f"{method} {origin} HTTP/1.1"] + [
            line
            for line in lines[1:]
            if not line.lower().startswith("proxy-authorization:")
            and not line.lower().startswith("proxy-connection:")
        ]
        forwarded.append("Connection: close")
        upstream.sendall(("\r\n".join(forwarded) + "\r\n\r\n").encode("latin-1"))
        if rest:
            upstream.sendall(rest)
        self._relay(upstream, client)

    def _handle_connect(
        self,
        client: socket.socket,
        upstream: socket.socket,
        target: str,
        rest: bytes,
    ) -> None:
        upstream.sendall(
            f"CONNECT {target} HTTP/1.1\r\n"
            f"Host: {target}\r\n"
            f"Proxy-Authorization: {self._auth_header}\r\n"
            "Proxy-Connection: keep-alive\r\n\r\n".encode()
        )
        response_head, response_rest = self._read_headers(upstream)
        status_line = response_head.split("\r\n", 1)[0] if response_head else ""
        if " 200 " not in status_line:
            client.sendall(
                b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\n\r\n"
            )
            return
        client.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
        self._splice(client, upstream, response_rest)

    def _handle_plain_http(
        self,
        client: socket.socket,
        upstream: socket.socket,
        lines: list[str],
        rest: bytes,
    ) -> None:
        forwarded = [lines[0]] + [
            line
            for line in lines[1:]
            if not line.lower().startswith("proxy-authorization:")
        ]
        forwarded.append(f"Proxy-Authorization: {self._auth_header}")
        forwarded.append("Connection: close")
        upstream.sendall(("\r\n".join(forwarded) + "\r\n\r\n").encode("latin-1"))
        if rest:
            upstream.sendall(rest)
        self._relay(upstream, client)
