"""Synthetic browser acceptance of the account completion screen."""

from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright

FRONTEND = Path(__file__).resolve().parents[2] / "src/crosspost/web/frontend"


@pytest.mark.parametrize("kind", ["invite", "recover"])
@pytest.mark.parametrize("response", ["success", "lost", "malformed"])
def test_account_completion_never_replays_unknown_result(kind, response):
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page()
            page.route(
                "https://crosspost.test/account",
                lambda route: route.fulfill(
                    content_type="text/html",
                    body=(FRONTEND / "account.html").read_text(),
                ),
            )
            page.route(
                "https://crosspost.test/static/**",
                lambda route: route.fulfill(
                    content_type="application/javascript",
                    body="",
                ),
            )
            page.goto("https://crosspost.test/account#" + kind + "=" + "a" * 43)
            page.evaluate(
                """mode => {
                  window.calls = 0;
                  window.CrosspostRequest = {fetch: async () => {
                    window.calls++;
                    if (mode === "lost") throw Error("offline");
                    return {ok:true,json:async()=>mode==="success"?{ok:true}:{}};
                  }};
                }""",
                response,
            )
            page.add_script_tag(path=FRONTEND / "account.js")
            assert page.evaluate("location.hash") == ""
            if kind == "invite":
                page.get_by_label("Логин", exact=True).fill("synthetic-client")
            page.get_by_label("Новый пароль (от 12 символов)", exact=True).fill(
                "synthetic-password"
            )
            page.get_by_label("Повторите пароль", exact=True).fill("synthetic-password")
            page.get_by_role("button", name="Сохранить").click()
            page.get_by_role("link", name="Перейти ко входу").wait_for()
            assert page.evaluate("window.calls") == 1
            assert page.locator("form").count() == 0
            heading = "Готово" if response == "success" else "Проверьте доступ"
            assert page.locator("#heading").inner_text() == heading
        finally:
            browser.close()
