"""Browser test of the web UI against a live server. Needs the UI built: cd ui && npm ci && npm run build."""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator

import httpx
import pytest
import pytest_asyncio
from playwright.async_api import Browser, Page, async_playwright, expect

from app.core.config import ROOT
from tests.conftest import KEY, make_settings
from tests.e2e.test_interfaces import Live, free_port

pytestmark = [
    pytest.mark.browser,
    pytest.mark.skipif(not (ROOT / "ui" / "dist" / "index.html").exists(), reason="UI is not built"),
]


@pytest.fixture(scope="module")
def server(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Live]:
    s = make_settings(tmp_path_factory.mktemp("ui"), rate_limit_per_min=10_000)
    with Live(s, free_port()) as lv:
        yield lv


@pytest_asyncio.fixture
async def browser() -> AsyncIterator[Browser]:
    async with async_playwright() as pw:
        b = await pw.chromium.launch()
        yield b
        await b.close()


@pytest_asyncio.fixture
async def page(browser: Browser) -> AsyncIterator[Page]:
    ctx = await browser.new_context(viewport={"width": 1400, "height": 900}, accept_downloads=True)
    p = await ctx.new_page()
    yield p
    await ctx.close()


async def sign_in(page: Page, server: Live) -> None:
    await page.goto(server.url + "/")
    await page.wait_for_url("**/ui/")
    await page.get_by_label("API key").fill(KEY)
    await page.get_by_role("button", name="Sign in").click()
    await expect(page.get_by_role("button", name="Sign out")).to_be_visible()


async def test_root_redirects_to_ui_and_bad_key_is_rejected(page: Page, server: Live) -> None:
    await page.goto(server.url + "/")
    await page.wait_for_url("**/ui/")
    await page.get_by_label("API key").fill("wrong-key")
    await page.get_by_role("button", name="Sign in").click()
    await expect(page.get_by_role("alert")).to_contain_text("unauthorized")
    assert httpx.get(server.url + "/ui/").status_code == 200  # the shell is public, the API is not
    assert httpx.get(server.url + "/v1/presets").status_code == 401


async def test_open_preset_edit_variables_preview_and_download(page: Page, server: Live) -> None:
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)

    await sign_in(page, server)
    await page.get_by_role("button", name="Open code-story").click()
    img = page.get_by_alt_text("Preview")
    await expect(img).to_be_visible(timeout=20_000)
    first = await img.get_attribute("src")
    assert first and first.startswith("data:image/png;base64,")

    await page.get_by_label("title *").fill("Edited from the UI")
    await page.get_by_label("code *").fill("print('ui')")
    await expect(img).not_to_have_attribute("src", first, timeout=20_000)
    await expect(page.get_by_text("1080×1920", exact=True)).to_be_visible()

    await page.get_by_label("Size").select_option("1080x1350")
    await expect(page.get_by_text("1080×1350", exact=True)).to_be_visible(timeout=20_000)

    async with page.expect_download() as dl:
        await page.get_by_role("button", name="Download").click()
    assert (await dl.value).suggested_filename == "code-story.png"
    assert errors == []


async def test_create_save_duplicate_delete_and_server_errors(page: Page, server: Live) -> None:
    await sign_in(page, server)
    await page.get_by_role("button", name="New", exact=True).click()
    await expect(page.get_by_alt_text("Preview")).to_be_visible(timeout=20_000)
    editor = page.get_by_label("Preset JSON")
    text = (await editor.input_value()).replace("my-preset", "ui-made")
    await editor.fill(text)
    await page.get_by_role("button", name="Save", exact=True).click()
    await expect(page.get_by_role("button", name="Open ui-made")).to_be_visible()
    await expect(page.get_by_role("status")).to_contain_text("Saved ui-made")

    # saving again creates version 2
    await page.get_by_role("button", name="Save", exact=True).click()
    await expect(page.get_by_role("status")).to_contain_text("v2")

    # a server-side field error is shown, with its field path
    await editor.fill(text.replace('"Inter"', '"No Such Font"'))
    await expect(page.get_by_role("alert")).to_contain_text("font_not_found", timeout=20_000)
    await expect(page.get_by_role("alert")).to_contain_text("layers[0].font")

    # invalid JSON is caught in the browser
    await editor.fill("{ nope")
    await expect(page.get_by_role("alert")).to_contain_text("Invalid preset JSON")
    await expect(page.get_by_role("button", name="Save", exact=True)).to_be_disabled()

    await editor.fill(text)
    page.once("dialog", lambda d: d.accept("ui-copy"))
    await page.get_by_role("button", name="Duplicate").click()
    await expect(page.get_by_role("button", name="Open ui-copy")).to_be_visible()

    page.once("dialog", lambda d: d.accept())
    await page.get_by_role("button", name="Delete").click()
    await expect(page.get_by_role("button", name="Open ui-copy")).to_have_count(0)
    r = httpx.get(server.url + "/v1/presets", headers={"Authorization": f"Bearer {KEY}"})
    names = [p["name"] for p in r.json()]
    assert "ui-made" in names and "code-story" in names and "ui-copy" not in names


async def test_import_shows_unsupported_report(page: Page, server: Live, tmp_path) -> None:  # type: ignore[no-untyped-def]
    svg = tmp_path / "logo.svg"
    svg.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">'
        '<rect width="50" height="50" fill="red" filter="url(#f)"/><script>alert(1)</script></svg>'
    )
    await sign_in(page, server)
    await page.get_by_label("Import file").set_input_files(str(svg))
    await expect(page.get_by_text("Import report")).to_be_visible()
    await expect(page.get_by_text("attribute filter on <rect>")).to_be_visible()
    await expect(page.get_by_role("button", name="Open logo")).to_be_visible()
