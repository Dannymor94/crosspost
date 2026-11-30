"""Shared modal keyboard controller, with real Chromium focus traversal."""

from pathlib import Path

from playwright.sync_api import expect, sync_playwright

FRONTEND = Path(__file__).resolve().parents[2] / "src/crosspost/web/frontend"


def test_dialog_focus_trap_nested_escape_and_restore():
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page()
            page.set_content(
                '<button id="open">Open</button><button id="outside">Outside</button>'
                '<div id="outer" role="dialog" tabindex="-1"><button id="first">First</button>'
                '<input disabled><button id="last">Last</button></div>'
                '<div id="inner" role="dialog" tabindex="-1" hidden>'
                '<button id="inside">Inside</button></div>'
            )
            page.add_script_tag(path=FRONTEND / "shared/ux-dialog.js")
            page.locator("#open").focus()
            page.evaluate(
                """() => {
                  window.calls=[];
                  window.outerDispose=window.CrosspostDialog.mount(
                    document.querySelector("#outer"),()=>{
                      window.calls.push("outer");window.outerDispose();
                      document.querySelector("#outer").hidden=true;
                    });
                }"""
            )
            expect(page.locator("#first")).to_be_focused()
            page.keyboard.press("Shift+Tab")
            expect(page.locator("#last")).to_be_focused()
            page.keyboard.press("Tab")
            expect(page.locator("#first")).to_be_focused()
            page.locator("#outside").focus()
            expect(page.locator("#first")).to_be_focused()
            page.locator("#last").focus()
            page.evaluate(
                """() => {
                  const inner=document.querySelector("#inner");
                  inner.hidden=false;
                  window.innerDispose=window.CrosspostDialog.mount(inner,()=>{
                    window.calls.push("inner");window.innerDispose();inner.hidden=true;
                  });
                }"""
            )
            expect(page.locator("#inside")).to_be_focused()
            page.keyboard.press("Escape")
            expect(page.locator("#last")).to_be_focused()
            assert page.evaluate("window.calls") == ["inner"]
            page.keyboard.press("Escape")
            expect(page.locator("#open")).to_be_focused()
            assert page.evaluate("window.calls") == ["inner", "outer"]
        finally:
            browser.close()
