"""Actual login pages load without browser access to external services."""

from pathlib import Path

import pytest
from playwright.sync_api import expect, sync_playwright

FRONTEND = Path(__file__).resolve().parents[2] / "src/crosspost/web/frontend"


@pytest.mark.parametrize("route,page_name", [("/", "index.html"), ("/client", "client.html")])
def test_local_login_pages_at_supported_widths(route, page_name):
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page(viewport={"width": 390, "height": 844})
            external = []
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))

            def serve(request_route):
                from urllib.parse import urlsplit

                url = urlsplit(request_route.request.url)
                if url.netloc != "crosspost.test":
                    external.append(request_route.request.url)
                    request_route.abort()
                    return
                if url.path == route:
                    request_route.fulfill(path=FRONTEND / page_name, content_type="text/html")
                elif url.path.startswith("/static/"):
                    path = FRONTEND / url.path.removeprefix("/static/")
                    request_route.fulfill(path=path)
                elif url.path == "/pwa/config":
                    request_route.fulfill(json={"enabled": False})
                else:
                    request_route.fulfill(status=401, json={"detail": "Not logged in"})

            page.route("**/*", serve)
            page.goto("http://crosspost.test" + route)
            expect(page.get_by_role("button", name="Войти", exact=True)).to_be_visible()
            expect(page.get_by_label("Логин", exact=True)).to_be_visible()
            for theme in ("light", "dark"):
                page.emulate_media(color_scheme=theme)
                expect(page.locator("html")).to_have_attribute("data-theme", theme)
                for width in (360, 390, 768, 1440):
                    page.set_viewport_size({"width": width, "height": 900})
                    expect(page.get_by_role("button", name="Войти", exact=True)).to_be_visible()
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            assert not external
            assert not errors
        finally:
            browser.close()
