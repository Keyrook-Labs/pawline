"""Twilio request signing, rate limiting and origin checks."""

from __future__ import annotations

import base64
import hashlib
import hmac
import threading
import time
from collections import deque
from typing import Callable, Mapping
from urllib.parse import urlsplit


def compute_twilio_signature(auth_token: str, url: str, params: Mapping[str, str] | None = None) -> str:
    """HMAC-SHA1 over the full URL followed by POST params sorted by name (Twilio spec)."""
    payload = url
    for key in sorted(params or {}):
        payload += key + str((params or {})[key])
    digest = hmac.new(auth_token.encode(), payload.encode(), hashlib.sha1).digest()
    return base64.b64encode(digest).decode()


def _url_variants(url: str) -> list[str]:
    """Twilio may sign with or without the default port; accept both forms."""
    parts = urlsplit(url)
    variants = [url]
    host = parts.hostname or ""
    if parts.port is None:
        default = 443 if parts.scheme in {"https", "wss"} else 80
        variants.append(url.replace(f"{parts.scheme}://{parts.netloc}", f"{parts.scheme}://{host}:{default}", 1))
    elif (parts.scheme in {"https", "wss"} and parts.port == 443) or (parts.scheme in {"http", "ws"} and parts.port == 80):
        variants.append(url.replace(f"{parts.scheme}://{parts.netloc}", f"{parts.scheme}://{host}", 1))
    return variants


def validate_twilio_signature(
    auth_token: str | None, url: str, params: Mapping[str, str] | None, signature: str | None
) -> bool:
    if not auth_token or not signature:
        return False
    for candidate in _url_variants(url):
        expected = compute_twilio_signature(auth_token, candidate, params)
        if hmac.compare_digest(expected, signature):
            return True
    return False


class SlidingWindowLimiter:
    """In-memory per-key limiter. Fine for the single-worker deployment we ship."""

    def __init__(self, limit: int, window_seconds: float, clock: Callable[[], float] = time.time):
        self.limit = limit
        self.window = window_seconds
        self.clock = clock
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def allow(self, key: str) -> tuple[bool, int]:
        now = self.clock()
        with self._lock:
            q = self._hits.setdefault(key, deque())
            while q and now - q[0] >= self.window:
                q.popleft()
            if len(q) >= self.limit:
                retry = int(self.window - (now - q[0])) + 1
                return False, retry
            q.append(now)
            return True, 0

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


def same_origin(origin: str | None, host: str | None, allowed: list[str]) -> bool:
    """True when the browser Origin (or Referer) points at this host or an allow-listed origin."""
    if not origin:
        return False
    parts = urlsplit(origin)
    normalized = f"{parts.scheme}://{parts.netloc}".rstrip("/")
    if normalized in allowed:
        return True
    return bool(host) and parts.netloc.lower() == host.lower()
