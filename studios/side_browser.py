"""Side Browser (v3 §14, T-35) — the user's own browser panel in the PWA.

Ported BEHAVIOUR from the old React SideBrowser (448 lines) +
``lib/browser-intent.ts`` + ``lib/wiki-search.ts``:

- A dedicated "user" workspace in the Phase 6 ``WorkspaceManager``
  (see ``browser/manager.py`` ``USER_WORKSPACE_NAME``) — its own
  persistent Chromium profile, isolated from all seven agents
  (T-16 isolation must hold: the user workspace never shares a
  session/cookies with any agent workspace).
- Address bar + navigate / read / screenshot through that workspace.
- Search: Wikipedia's public OpenSearch API (the same live search the
  agent work screen uses) — real results only, never invented.
- HONESTY (non-negotiable, as in the old panel): YouTube, Facebook,
  Instagram, TikTok, X/Twitter, WhatsApp Web, Gmail, Google, Google
  Maps and Google Drive refuse to render inside another page
  (X-Frame-Options / CSP). For those the panel shows the honest blocked
  message + an "open in a new tab" button — never a fake page, never a
  claim it opened inside. Only hosts we are SURE about are listed;
  anything else is tried in the frame first.
- Send a page to an agent: the existing ``share_results`` machinery,
  from the USER workspace to a named agent.
"""

from __future__ import annotations

import re

import httpx

BLOCKED_EMBED_HOSTS = (
    "youtube.com",
    "youtu.be",
    "facebook.com",
    "instagram.com",
    "tiktok.com",
    "x.com",
    "twitter.com",
    "web.whatsapp.com",
    "mail.google.com",
    "google.com",
    "maps.google.com",
    "drive.google.com",
)


def is_blocked_embed_url(raw_url: str) -> bool:
    """True when the host is known to refuse embedding (X-Frame-Options
    / CSP) — the old ``isBlockedEmbedUrl``, ported 1:1."""
    from urllib.parse import urlparse

    try:
        host = urlparse(raw_url).hostname or ""
    except ValueError:
        return False
    host = host.lower()
    if host.startswith("www."):
        host = host[4:]
    return any(host == h or host.endswith("." + h) for h in BLOCKED_EMBED_HOSTS)


def normalize_browser_url(raw: str) -> str | None:
    """``example.com`` → https://example.com; a full URL passes
    through; anything with spaces (a search phrase) is not a URL."""
    text = (raw or "").strip()
    if not text or re.search(r"\s", text):
        return None
    if re.match(r"^https?://", text, re.IGNORECASE):
        return text
    if re.match(r"^[a-z0-9-]+(\.[a-z0-9-]+)+(:\d+)?(/\S*)?$", text, re.IGNORECASE):
        return f"https://{text}"
    return None


def search_wikipedia(query: str) -> list[dict]:
    """Real Wikipedia OpenSearch results (Urdu → ur.wikipedia.org,
    otherwise en). Raises RuntimeError on any failure — the caller
    shows the honest 'no connection' message, never invented results.
    """
    query = (query or "").strip()
    if not query:
        raise ValueError("query must not be empty.")
    lang = "ur" if re.search(r"[\u0600-\u06FF]", query) else "en"
    from voice.proxy import default_ssl_context, resolve_proxy

    try:
        with httpx.Client(
            proxy=resolve_proxy(),
            trust_env=False,
            verify=default_ssl_context(),
            timeout=30.0,
        ) as client:
            response = client.get(
                f"https://{lang}.wikipedia.org/w/api.php",
                params={
                    "action": "opensearch",
                    "search": query,
                    "limit": "6",
                    "namespace": "0",
                    "format": "json",
                },
            )
    except httpx.HTTPError as exc:
        raise RuntimeError(f"Wikipedia search network error: {exc}") from exc
    if response.status_code != 200:
        raise RuntimeError(f"Wikipedia answered HTTP {response.status_code}.")
    try:
        data = response.json()
    except ValueError as exc:
        raise RuntimeError("Wikipedia returned unparsable JSON.") from exc
    if not isinstance(data, list) or len(data) < 4:
        return []
    titles, descs, urls = data[1], data[2], data[3]
    out = []
    for i, title in enumerate(titles):
        url = urls[i] if i < len(urls) else ""
        if title and url:
            out.append({
                "title": str(title),
                "desc": str(descs[i]) if i < len(descs) else "",
                "url": str(url),
            })
    return out
