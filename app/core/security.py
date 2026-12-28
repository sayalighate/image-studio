"""API keys, rate limiting and SSRF-safe outbound fetching."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import ipaddress
import socket
import time
from collections import defaultdict, deque
from collections.abc import Callable
from urllib.parse import urljoin, urlsplit

import httpx

from app.core.errors import (
    AuthError,
    BlockedUrlError,
    PayloadTooLargeError,
    RateLimitedError,
    ValidationFailed,
)


def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def extract_key(headers: dict[bytes, bytes]) -> str | None:
    auth = headers.get(b"authorization", b"").decode("latin-1")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    key = headers.get(b"x-api-key")
    return key.decode("latin-1").strip() if key else None


class ApiKeys:
    """Keys come from STUDIO_API_KEYS (plaintext or sha256:<hex>) and the database."""

    def __init__(self, env_value: str, db_hashes: Callable[[], set[str]] | None = None) -> None:
        self._env: set[str] = set()
        for raw in env_value.split(","):
            raw = raw.strip()
            if not raw:
                continue
            self._env.add(raw.removeprefix("sha256:") if raw.startswith("sha256:") else hash_key(raw))
        self._db_hashes = db_hashes

    def verify(self, presented: str | None) -> str:
        """Return a stable key id, or raise AuthError."""
        if not presented:
            raise AuthError("missing API key")
        digest = hash_key(presented)
        known = set(self._env)
        if self._db_hashes:
            known |= self._db_hashes()
        ok = False
        for k in known:  # constant-time comparison against every key
            ok |= hmac.compare_digest(k, digest)
        if not ok:
            raise AuthError("invalid API key")
        return digest[:12]


class RateLimiter:
    """Sliding window limiter, per key. Process-local (single worker deployment)."""

    def __init__(self, limit: int, window_s: float = 60.0, clock: Callable[[], float] = time.monotonic) -> None:
        self.limit = limit
        self.window = window_s
        self._clock = clock
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def check(self, key: str) -> None:
        now = self._clock()
        q = self._hits[key]
        while q and now - q[0] >= self.window:
            q.popleft()
        if len(q) >= self.limit:
            retry = max(1, int(self.window - (now - q[0])) + 1)
            err = RateLimitedError(f"rate limit of {self.limit}/min exceeded")
            err.retry_after = retry  # type: ignore[attr-defined]
            raise err
        q.append(now)


# --------------------------------------------------------------------------- SSRF
Resolver = Callable[[str, int], list[str]]


def default_resolver(host: str, port: int) -> list[str]:
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return sorted({str(i[4][0]) for i in infos})


def _is_public(ip: str) -> bool:
    addr = ipaddress.ip_address(ip.split("%")[0])
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped:
        addr = addr.ipv4_mapped
    return addr.is_global and not addr.is_multicast


def check_url(
    url: str,
    allowed_hosts: frozenset[str],
    *,
    allow_private: bool = False,
    resolver: Resolver = default_resolver,
) -> tuple[str, int, list[str]]:
    """Validate scheme, host allowlist and resolved addresses. Returns host, port, ips."""
    parts = urlsplit(url)
    if parts.scheme != "https" and not (allow_private and parts.scheme == "http"):
        raise BlockedUrlError("only https URLs are allowed", "url")
    if parts.username or parts.password:
        raise BlockedUrlError("credentials in URLs are not allowed", "url")
    host = (parts.hostname or "").lower()
    if not host:
        raise BlockedUrlError("URL has no host", "url")
    # Literal IPs are never on an allowlist of names; private literals are blocked outright.
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is not None and not _is_public(host) and not allow_private:
        raise BlockedUrlError("private or reserved addresses are blocked", "url")
    if host not in allowed_hosts:
        raise BlockedUrlError(f"host '{host}' is not in the allowed host list", "url")
    port = parts.port or (443 if parts.scheme == "https" else 80)
    if port not in (80, 443) and not allow_private:
        raise BlockedUrlError("only ports 80/443 are allowed", "url")
    try:
        ips = [host] if literal is not None else resolver(host, port)
    except OSError as e:
        raise BlockedUrlError(f"cannot resolve host '{host}'", "url") from e
    if not ips:
        raise BlockedUrlError(f"cannot resolve host '{host}'", "url")
    if not allow_private:
        for ip in ips:
            if not _is_public(ip):
                raise BlockedUrlError("host resolves to a private or reserved address", "url")
    return host, port, ips


async def safe_fetch(
    url: str,
    allowed_hosts: frozenset[str],
    *,
    max_bytes: int,
    timeout: float = 10.0,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    content: bytes | None = None,
    allow_private: bool = False,
    resolver: Resolver = default_resolver,
    transport: httpx.AsyncBaseTransport | None = None,
    max_redirects: int = 3,
) -> tuple[int, bytes, httpx.Headers]:
    """Fetch a URL with SSRF checks on every hop. Pins the connection to the vetted IP."""
    current = url
    for _ in range(max_redirects + 1):
        host, _port, ips = await asyncio.to_thread(
            check_url, current, allowed_hosts, allow_private=allow_private, resolver=resolver
        )
        parts = urlsplit(current)
        req_headers = {"Host": parts.netloc, **(headers or {})}
        target = current
        extensions: dict[str, object] = {}
        if transport is None:  # pin to the vetted address (defeats DNS rebinding)
            ip = ips[0]
            netloc = f"[{ip}]" if ":" in ip else ip
            if parts.port:
                netloc += f":{parts.port}"
            target = parts._replace(netloc=netloc).geturl()
            extensions["sni_hostname"] = host
        async with (
            httpx.AsyncClient(transport=transport, timeout=timeout, follow_redirects=False) as client,
            client.stream(method, target, headers=req_headers, content=content, extensions=extensions) as resp,
        ):
            if resp.is_redirect and resp.headers.get("location"):
                current = urljoin(current, resp.headers["location"])
                continue
            body = bytearray()
            async for chunk in resp.aiter_bytes():
                body.extend(chunk)
                if len(body) > max_bytes:
                    raise PayloadTooLargeError("remote response exceeds size limit", "url")
            return resp.status_code, bytes(body), resp.headers
    raise ValidationFailed("too many redirects", "url")
