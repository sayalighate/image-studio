from __future__ import annotations

import httpx
import pytest

from app.core.errors import (
    AuthError,
    BlockedUrlError,
    PayloadTooLargeError,
    RateLimitedError,
    UnsupportedMediaError,
    ValidationFailed,
)
from app.core.files import check_size, looks_like_svg, sniff_font, sniff_image
from app.core.security import ApiKeys, RateLimiter, check_url, hash_key, safe_fetch
from app.core.svg import sanitize_svg
from tests.conftest import fake_resolver

ALLOWED = frozenset({"images.example", "evil.example"})


# ---------------------------------------------------------------- SSRF
@pytest.mark.parametrize(
    "url",
    [
        "https://10.0.0.1/x.png",
        "https://127.0.0.1/x.png",
        "https://169.254.169.254/latest/meta-data",
        "https://[::1]/x.png",
        "https://192.168.1.10/x.png",
        "https://[::ffff:10.0.0.1]/x.png",
        "http://images.example/x.png",
        "https://user:pw@images.example/x.png",
        "https://images.example:8443/x.png",
        "https://other.example/x.png",
        "https://evil.example/x.png",  # allowlisted name but resolves to 10.0.0.5
        "https://localhost/x.png",
        "ftp://images.example/x.png",
        "https:///nohost",
    ],
)
def test_private_and_unlisted_urls_are_blocked(url: str) -> None:
    with pytest.raises(BlockedUrlError) as e:
        check_url(url, ALLOWED | {"localhost"}, resolver=fake_resolver)
    assert e.value.status == 422
    assert e.value.code == "url_blocked"


def test_allowlisted_public_host_passes() -> None:
    host, port, ips = check_url("https://images.example/a.png", ALLOWED, resolver=fake_resolver)
    assert (host, port, ips) == ("images.example", 443, ["93.184.216.34"])


def test_allow_private_flag_is_explicit() -> None:
    host, _, _ = check_url("http://evil.example/a", ALLOWED, allow_private=True, resolver=fake_resolver)
    assert host == "evil.example"


def _transport(handler):  # type: ignore[no-untyped-def]
    return httpx.MockTransport(handler)


async def test_safe_fetch_returns_body_and_checks_redirects() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/redir":
            return httpx.Response(302, headers={"location": "https://evil.example/secret"})
        return httpx.Response(200, content=b"hello")

    status, body, _ = await safe_fetch(
        "https://images.example/ok", ALLOWED, max_bytes=100, resolver=fake_resolver,
        transport=_transport(handler),
    )  # fmt: skip
    assert (status, body) == (200, b"hello")
    with pytest.raises(BlockedUrlError):  # redirect into a private address is re-checked
        await safe_fetch(
            "https://images.example/redir", ALLOWED, max_bytes=100, resolver=fake_resolver,
            transport=_transport(handler),
        )  # fmt: skip


async def test_safe_fetch_enforces_size_and_redirect_limit() -> None:
    big = httpx.MockTransport(lambda r: httpx.Response(200, content=b"x" * 500))
    with pytest.raises(PayloadTooLargeError):
        await safe_fetch(
            "https://images.example/a",
            ALLOWED,
            max_bytes=100,
            resolver=fake_resolver,
            transport=big,
        )
    loop = httpx.MockTransport(lambda r: httpx.Response(302, headers={"location": "https://images.example/again"}))
    with pytest.raises(ValidationFailed, match="redirects"):
        await safe_fetch(
            "https://images.example/a", ALLOWED, max_bytes=100, resolver=fake_resolver,
            transport=loop,
        )  # fmt: skip


# ---------------------------------------------------------------- keys and limits
def test_api_keys_plain_hashed_and_db() -> None:
    keys = ApiKeys(f"alpha, sha256:{hash_key('beta')}", lambda: {hash_key("gamma")})
    for k in ("alpha", "beta", "gamma"):
        assert len(keys.verify(k)) == 12
    with pytest.raises(AuthError):
        keys.verify("nope")
    with pytest.raises(AuthError, match="missing"):
        keys.verify(None)
    with pytest.raises(AuthError):
        ApiKeys("").verify("anything")  # no configured keys means nothing is accepted


def test_rate_limiter_window() -> None:
    now = [0.0]
    rl = RateLimiter(3, 60.0, clock=lambda: now[0])
    for _ in range(3):
        rl.check("k")
    with pytest.raises(RateLimitedError) as e:
        rl.check("k")
    assert e.value.status == 429 and e.value.retry_after >= 1  # type: ignore[attr-defined]
    rl.check("other")  # separate budget per key
    now[0] = 61.0
    rl.check("k")


# ---------------------------------------------------------------- files
def test_check_size_and_empty() -> None:
    with pytest.raises(PayloadTooLargeError):
        check_size(b"x" * 11, 10)
    with pytest.raises(ValidationFailed):
        check_size(b"", 10)


def test_sniff_image_rejects_junk_and_huge(tmp_path) -> None:  # type: ignore[no-untyped-def]
    import io

    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (20, 10), "red").save(buf, "PNG")
    info = sniff_image(buf.getvalue(), 100)
    assert (info.mime, info.width, info.height) == ("image/png", 20, 10)
    with pytest.raises(ValidationFailed, match="exceeds"):
        sniff_image(buf.getvalue(), 15)
    with pytest.raises(UnsupportedMediaError):
        sniff_image(b"MZ\x90\x00 not an image", 100)
    gif = io.BytesIO()
    Image.new("P", (2, 2)).save(gif, "GIF")
    with pytest.raises(UnsupportedMediaError):
        sniff_image(gif.getvalue(), 100)


def test_sniff_font_checks_extension_and_magic() -> None:
    assert sniff_font(b"\x00\x01\x00\x00rest", "a.ttf") == "ttf"
    assert sniff_font(b"wOF2rest", "a.WOFF2") == "woff2"
    with pytest.raises(UnsupportedMediaError):
        sniff_font(b"wOF2rest", "a.ttf")
    with pytest.raises(UnsupportedMediaError):
        sniff_font(b"\x00\x01\x00\x00", "a.exe")


# ---------------------------------------------------------------- SVG
DIRTY = b"""<?xml version="1.0"?>
<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink"
     width="100" height="100" onload="alert(1)">
  <script>alert(1)</script>
  <foreignObject><div>x</div></foreignObject>
  <style>@import url(http://evil.example/x.css);</style>
  <rect width="10" height="10" fill="red" onclick="evil()" style="fill:url(http://evil.example/a)"/>
  <image xlink:href="http://evil.example/a.png" width="5" height="5"/>
  <image xlink:href="javascript:alert(1)" width="5" height="5"/>
  <circle cx="5" cy="5" r="5" fill="url(http://evil.example/g)"/>
  <a xlink:href="https://evil.example"><text>hi</text></a>
</svg>"""


def test_svg_sanitizer_strips_active_content() -> None:
    res = sanitize_svg(DIRTY)
    out = res.svg.decode().lower()
    for bad in (
        "script",
        "foreignobject",
        "onload",
        "onclick",
        "evil.example",
        "javascript",
        "@import",
    ):
        assert bad not in out
    assert "<rect" in out and "<circle" in out
    assert any("script" in r for r in res.removed)


def test_svg_sanitizer_rejects_xxe_and_bad_root() -> None:
    xxe = b'<?xml version="1.0"?><!DOCTYPE s [<!ENTITY x SYSTEM "file:///etc/passwd">]><svg>&x;</svg>'
    with pytest.raises(ValidationFailed):
        sanitize_svg(xxe)
    with pytest.raises(ValidationFailed, match="root"):
        sanitize_svg(b"<html/>")
    with pytest.raises(ValidationFailed):
        sanitize_svg(b"<svg><unclosed></svg>")
    assert looks_like_svg(b"  <svg xmlns='x'/>")
    assert not looks_like_svg(b"\x89PNG")
