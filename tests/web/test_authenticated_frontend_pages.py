"""Authenticated full-page UI using only local assets and synthetic read responses."""

from pathlib import Path
from urllib.parse import urlsplit

import pytest
from playwright.sync_api import expect, sync_playwright

FRONTEND = Path(__file__).resolve().parents[2] / "src/crosspost/web/frontend"
LONG_NAME = "Демонстрационный" * 8


@pytest.mark.parametrize("role", ["client", "admin"])
def test_authenticated_workspace_viewports(role):
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page(viewport={"width": 390, "height": 844})
            errors = []
            unexpected = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            entry = "/client" if role == "client" else "/"
            target = {
                "channel": "telegraph",
                "title": LONG_NAME,
                "platform": "telegraph",
                "platform_title": "Telegraph",
                "target_id": "",
                "target_name": "",
                "state": "live",
                "eligible": True,
            }
            scheduled = [
                {
                    "id": 9,
                    "text": LONG_NAME,
                    "content_type": "post",
                    "scheduled_at": "2099-01-01T10:00:00Z",
                    "time_basis": "utc",
                    "status": "scheduled",
                    "channels": ["telegraph"],
                }
            ]
            responses = {
                "/api/auth/me": {"id": 1, "login": LONG_NAME, "role": role, "profile_id": 1},
                "/api/auth/csrf": {"enabled": True, "token": "c" * 64},
                "/api/profiles": [{"id": 1, "name": LONG_NAME}],
                "/api/settings/browser": {"headless": True},
                "/pwa/config": {"enabled": False},
                "/editor/config": {"external_sources": False, "live_publication": False},
                "/api/profiles/1/settings/moderation": {"enabled": False},
                "/api/profiles/1/settings/timezone": {"zone": "Europe/Moscow"},
                "/api/profiles/1/editor-draft": {
                    "scope": "a" * 64,
                    "revision": None,
                    "data": None,
                    "operation_state": None,
                },
                "/api/profiles/1/publish/targets": [target],
                "/api/profiles/1/scheduled": scheduled,
                "/api/profiles/1/scheduled/pending": [],
                "/api/profiles/1/scheduled/report": [],
                "/api/profiles/1/history": {
                    "scope": "scheduled_and_observed_immediate",
                    "entries": [],
                    "next_cursor": None,
                },
                "/api/profiles/1/channels": [],
            }

            def serve(route):
                request = route.request
                url = urlsplit(request.url)
                if url.netloc != "crosspost.test":
                    unexpected.append(request.url)
                    route.abort()
                elif url.path == entry:
                    name = "client.html" if role == "client" else "index.html"
                    route.fulfill(path=FRONTEND / name, content_type="text/html")
                elif url.path.startswith("/static/"):
                    route.fulfill(path=FRONTEND / url.path.removeprefix("/static/"))
                elif request.method == "GET" and url.path in responses:
                    route.fulfill(json=responses[url.path])
                elif request.method == "PUT" and url.path.endswith("/editor-draft"):
                    if request.headers.get("x-csrf-token") != "c" * 64:
                        unexpected.append("Missing synthetic CSRF proof")
                        route.fulfill(status=403, json={"detail": "CSRF proof required"})
                        return
                    body = request.post_data_json
                    route.fulfill(
                        json={
                            "scope": "a" * 64,
                            "revision": "b" * 32,
                            "data": body["data"],
                            "operation_state": None,
                        }
                    )
                else:
                    unexpected.append(f"{request.method} {url.path}")
                    route.fulfill(status=404, json={"detail": "Unexpected synthetic request"})

            page.route("**/*", serve)
            page.goto("http://crosspost.test" + entry)
            expect(page.get_by_role("textbox", name="Текст поста", exact=True)).to_be_visible()
            expect(page.get_by_text("Выбрано целей: 0 из 1", exact=True)).to_be_visible()

            def check_layout():
                for theme in ("light", "dark"):
                    page.emulate_media(color_scheme=theme)
                    expect(page.locator("html")).to_have_attribute("data-theme", theme)
                    for width in (360, 390, 768, 1440):
                        page.set_viewport_size({"width": width, "height": 900})
                        layout = page.evaluate(
                            """() => ({
                              width: innerWidth, actual: document.documentElement.scrollWidth,
                              overflowing: [...document.querySelectorAll("body *")]
                                .filter(el => el.getBoundingClientRect().right > innerWidth + 1)
                                .slice(0, 10).map(el => el.tagName + "." + el.className)
                            })"""
                        )
                        assert layout["actual"] <= layout["width"], (role, theme, width, layout)
                        nav = page.locator("nav:visible")
                        expect(nav).to_have_count(1)
                        assert all(
                            height >= 44
                            for height in nav.get_by_role("button").evaluate_all(
                                "buttons => buttons.map(b => b.getBoundingClientRect().height)"
                            )
                        )

            check_layout()
            if role == "client":
                # Disabling immediate sends changes the hydrated mode to later.
                # Wait for the real autosave instead of bypassing the leave guard.
                expect(page.get_by_text("Черновик сохранён", exact=True)).to_be_visible()
            nav = page.locator("nav:visible")
            nav.get_by_role("button", name="Главная" if role == "client" else "Обзор").click()
            expect(page.get_by_role("heading", name="Активное расписание")).to_be_visible()
            expect(page.get_by_text("Запланировано", exact=True).first).to_be_visible()
            check_layout()
            page.locator("nav:visible").get_by_role(
                "button", name="Расписание" if role == "client" else "Календарь"
            ).click()
            expect(page.get_by_role("heading", name="Календарь", exact=True)).to_be_visible()
            expect(page.get_by_role("button", name="Месяц", exact=True)).to_be_enabled()
            page.get_by_role("button", name="Месяц", exact=True).click()
            expect(page.locator(".cp-calendar-grid")).to_be_visible()
            check_layout()
            assert not errors
            assert not unexpected
        finally:
            browser.close()
