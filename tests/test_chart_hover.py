"""主图悬停提示必须「稳住」：图表刷新重画后不能自己消失，也不能被 MA 图例盖住。

修修报的 bug：暂停后把鼠标停到主图上，那行小字不到一秒就没了，
而且会被 MA5/MA10 压住看不清。根因是提示画在 SVG 里，图表每 1~2 秒重画一次
就把 innerHTML 整个换掉；位置又在图例正下方。现在改成独立浮层 + 记住鼠标位置。
"""
import threading

import pytest

from gfms.server.app import create_server

pytest.importorskip("playwright.sync_api")


@pytest.fixture()
def running_url(tmp_path):
    server = create_server(port=0, seed=20_261_202, db=str(tmp_path / "gfms.db"),
                           crowd_size=200)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}/"
    finally:
        server.shutdown()
        server.server_close()


def test_chart_hover_survives_redraw(running_url: str) -> None:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        try:
            browser = p.chromium.launch()
        except Exception as exc:
            pytest.skip(f"Chromium 不可用：{exc}")
        page = browser.new_page(viewport={"width": 1500, "height": 950})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(running_url)
        page.wait_for_timeout(1500)
        page.evaluate("(() => { try { tourEnd(); } catch(e){} localStorage.setItem('gfms-tour-done','1'); })()")

        # 先跑两天，让 K 线有数据
        for _ in range(2):
            page.click("#step")
            page.wait_for_timeout(2500)

        box = page.query_selector("#kline").bounding_box()
        page.mouse.move(box["x"] + box["width"] * 0.45, box["y"] + box["height"] * 0.35)
        page.wait_for_timeout(400)

        def tip():
            return page.evaluate("""(() => {
              const t = document.getElementById('kx-tip');
              return {shown: getComputedStyle(t).display !== 'none', text: t.innerText};
            })()""")

        first = tip()
        assert first["shown"], "鼠标停在图上应该马上出现提示"
        assert "开" in first["text"] and "收" in first["text"]

        # 鼠标不动，等过一个完整刷新周期——以前这里提示就没了
        page.wait_for_timeout(3000)
        second = tip()
        assert second["shown"], "图表重画后悬停提示不能消失"
        assert second["text"] == first["text"], "同一根 K 线的提示内容不该变"

        # 提示浮层不能被 MA5/MA10 图例压住
        overlapped = page.evaluate("""(() => {
          const t = document.getElementById('kx-tip').getBoundingClientRect();
          return [...document.querySelectorAll('#kline text')]
            .filter(e => ['MA5','MA10'].includes(e.textContent.trim()))
            .some(e => {
              const r = e.getBoundingClientRect();
              return !(r.right < t.left || r.left > t.right || r.bottom < t.top || r.top > t.bottom);
            });
        })()""")
        assert not overlapped, "悬停提示不能被 MA5/MA10 图例遮挡"

        # 鼠标移开要收起来
        page.mouse.move(box["x"] - 80, box["y"] + 120)
        page.wait_for_timeout(500)
        assert not tip()["shown"], "鼠标移出主图后提示应消失"

        assert not errors, f"页面有 JS 错误：{errors}"
        browser.close()
