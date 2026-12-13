import threading

import pytest

from gfms.server.app import create_server

playwright_api = pytest.importorskip("playwright.sync_api")


@pytest.fixture()
def terminal_url():
    server = create_server(port=0, seed=20_261_202)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}/"
    finally:
        server.shutdown()
        server.server_close()


def test_place_order_and_advance_day_in_browser(terminal_url: str) -> None:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        try:
            browser = p.chromium.launch()
        except Exception as exc:  # 本机没装浏览器内核时跳过，不算失败
            pytest.skip(f"Chromium 不可用：{exc}")
        page = browser.new_page(viewport={"width": 1280, "height": 900})
        page.goto(terminal_url)
        page.fill("#qty", "100")
        page.fill("#px", "10000")
        page.click("#submit")
        page.wait_for_function("document.getElementById('msg').textContent.includes('已挂单')")
        page.click("#step")
        page.wait_for_function("document.getElementById('meta').textContent.includes('第 2 个交易日')")
        assert "0" in page.text_content("#totals")
        browser.close()


def test_terminal_is_usable_on_mobile_width(terminal_url: str) -> None:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        try:
            browser = p.chromium.launch()
        except Exception as exc:
            pytest.skip(f"Chromium 不可用：{exc}")
        page = browser.new_page(viewport={"width": 390, "height": 844})
        page.goto(terminal_url)
        assert page.is_visible("#submit")
        assert page.is_visible("#step")
        page.fill("#qty", "100")
        page.click("#submit")
        page.wait_for_function("document.getElementById('msg').textContent.length > 0")
        browser.close()


def test_mobile_can_place_and_cancel_order(terminal_url: str) -> None:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        try:
            browser = p.chromium.launch()
        except Exception as exc:
            pytest.skip(f"Chromium 不可用：{exc}")
        page = browser.new_page(viewport={"width": 390, "height": 844})
        page.goto(terminal_url)
        page.fill("#qty", "100")
        page.fill("#px", "10000")
        page.click("#submit")
        page.wait_for_function("document.getElementById('msg').textContent.includes('已挂单')")
        page.wait_for_selector("#orders button")
        page.click("#orders button")
        page.wait_for_function("document.getElementById('msg').textContent.includes('撤销')")
        browser.close()


def test_scenario_panel_runs_in_browser(terminal_url: str) -> None:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        try:
            browser = p.chromium.launch()
        except Exception as exc:
            pytest.skip(f"Chromium 不可用：{exc}")
        page = browser.new_page(viewport={"width": 1280, "height": 1000})
        page.goto(terminal_url)
        page.select_option("#scenario-key", "rate_hike")
        page.click("button:has-text('运行情景')")
        page.wait_for_function("document.getElementById('scenario-out').textContent.includes('机制')", timeout=20000)
        browser.close()
