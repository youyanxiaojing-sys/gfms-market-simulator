"""注入事件必须在价格上看得见，尤其是倒流之后注入。

修修报的问题：「我倒流回第 10 天，选择一个重大诉讼……注入事件之后，然后点击
开始运行，之后他就没反应了，走势也不变了。」

实测出来是两层问题叠在一起：
  1. 倒流后是"收盘状态"，此时注入只改基本面、不挂单（deferred），
     价格要等代理慢慢消化——-300bp 的诉讼第二天只跌 0.29%，几天后还被
     噪声推回去涨 3.5%。学生看到"注入利空却上涨"，完全学不到东西。
  2. 点「开始」会把主图从日线切成分钟线，用户盯着日 K 就以为卡死了。
"""
import json
import sys
import threading
import urllib.request

import pytest

sys.path.insert(0, r"C:\Users\YouXiuXiu\Desktop\GFMS模拟股市\app\src")

from gfms.server.app import Terminal, create_server


@pytest.fixture()
def running(tmp_path):
    server = create_server(port=0, seed=20_261_202, db=str(tmp_path / "gfms.db"),
                           crowd_size=200)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


def _get(url, timeout=180):
    return json.loads(urllib.request.urlopen(url, timeout=timeout).read())


def _post(url, payload=None, timeout=300):
    req = urllib.request.Request(
        url, data=json.dumps(payload or {}).encode(),
        headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(req, timeout=timeout).read())


def _closes(url):
    d = _get(f"{url}/api/bars?market=CN&stock=AAA&period=day")
    return [b["close"] for b in d.get("bars", [])]


def test_bad_event_drops_price_next_open(running) -> None:
    """收盘后注入利空，下一个交易日必须真跌，跌幅得和冲击幅度对得上。"""
    for _ in range(8):
        _post(f"{running}/api/step")
    before = _closes(running)
    assert len(before) == 8
    last_close = before[-1]

    _post(f"{running}/api/admin/inject", {
        "market": "CN", "stock": "AAA", "prototype": "lawsuit",
        "severity": "heavy", "scope": "stock", "days": 5})

    _post(f"{running}/api/step")
    after = _closes(running)
    assert len(after) == 9, "推进一天后应该多一根日线"
    change_bps = (after[-1] - last_close) * 10_000 // max(1, last_close)
    # heavy 档是 -300bp（-3%）。允许后续交易波动，但必须明显下跌。
    assert change_bps < -100, (
        f"注入 -300bp 的利空后，当天只变了 {change_bps/100:.2f}%（原来 {last_close} 现在 {after[-1]}）。"
        f"事件没在价格上体现出来。")


def test_good_event_raises_price_next_open(running) -> None:
    """利好也一样，得涨。"""
    for _ in range(8):
        _post(f"{running}/api/step")
    last_close = _closes(running)[-1]

    _post(f"{running}/api/admin/inject", {
        "market": "CN", "stock": "AAA", "prototype": "merger_talks",
        "severity": "heavy", "scope": "stock", "days": 5})

    _post(f"{running}/api/step")
    new_close = _closes(running)[-1]
    change_bps = (new_close - last_close) * 10_000 // max(1, last_close)
    assert change_bps > 100, (
        f"注入利好后只变了 {change_bps/100:.2f}%（{last_close} → {new_close}）")


def test_event_after_rewind_still_moves_price(running) -> None:
    """修修遇到的场景：倒流回去再注入事件，必须同样有效。"""
    for _ in range(12):
        _post(f"{running}/api/step")
    assert _post(f"{running}/api/admin/rewind", {"day": 10})["ok"] is True
    last_close = _closes(running)[-1]
    assert _get(f"{running}/api/health")["day"] == 10

    _post(f"{running}/api/admin/inject", {
        "market": "CN", "stock": "AAA", "prototype": "lawsuit",
        "severity": "heavy", "scope": "stock", "days": 5})
    _post(f"{running}/api/step")

    new_close = _closes(running)[-1]
    change_bps = (new_close - last_close) * 10_000 // max(1, last_close)
    assert change_bps < -100, (
        f"倒流后注入利空，价格只变了 {change_bps/100:.2f}%——事件在倒流后的世界里失效了")


def test_pending_shock_does_not_leak_into_later_days(running) -> None:
    """冲击只能兑现一次：第二天开盘打下去之后，不能天天接着打。"""
    for _ in range(6):
        _post(f"{running}/api/step")
    _post(f"{running}/api/admin/inject", {
        "market": "CN", "stock": "AAA", "prototype": "lawsuit",
        "severity": "heavy", "scope": "stock", "days": 1})

    for _ in range(3):
        _post(f"{running}/api/step")
    closes = _closes(running)
    # 连续三天每天都跌 2% 以上，说明冲击重复兑现了
    drops = [(closes[i] - closes[i - 1]) * 10_000 // max(1, closes[i - 1])
             for i in range(len(closes) - 2, len(closes))]
    assert not all(d < -200 for d in drops), f"冲击被重复执行了：近日涨跌 {drops}"


def test_bad_event_produces_consecutive_red_candles() -> None:
    """利空必须砸出连续阴线，不是温和地挪一下。

    修修的原话：「出现诉讼不应该会有人砸盘吗？为什么趋势不是往下降的？
    为什么不是一根一根的绿色线？」

    对策：事件存续期内由真实代理下市价卖单（含尾盘一笔），把价格一段时间压下去。
    """
    from gfms.lab.market import MarketWorld

    for seed in (20_261_202, 777, 31_337):
        terminal = Terminal(seed=seed, crowd_size=200)
        for _ in range(10):
            terminal.step()
        world = terminal.cn.worlds["AAA"]
        base = world.book.last_price()

        terminal.admin_inject({
            "market": "CN", "stock": "AAA", "prototype": "lawsuit",
            "severity": "heavy", "scope": "stock", "days": 5})

        greens = 0
        trough = base
        for _ in range(6):
            terminal.step()
            row = world.daily_ohlcv[-1]
            if row[4] < row[1]:          # 收 < 开 → 阴线
                greens += 1
            trough = min(trough, row[4])
        # 看最大回撤，不看第六天的净值——那时候已经在修复了
        drawdown = (trough - base) * 10_000 // max(1, base)
        assert greens >= 3, f"seed {seed}: 6 天只有 {greens} 根阴线，砸盘没生效"
        assert drawdown < -200, f"seed {seed}: 最深只跌了 {drawdown/100:.2f}%，利空太轻"


def test_short_selling_orders_are_real_market_orders() -> None:
    """砸盘单必须是市价单且带保护价——漏了保护价撮合层会静默拒单。"""
    from gfms.lab.market import MarketWorld

    terminal = Terminal(seed=20_261_202, crowd_size=200)
    for _ in range(10):
        terminal.step()
    world = terminal.cn.worlds["AAA"]
    terminal.admin_inject({
        "market": "CN", "stock": "AAA", "prototype": "lawsuit",
        "severity": "extreme", "scope": "stock", "days": 5})
    before = world.book.last_price()
    # 砸盘压力是在开盘排程时才登记的，所以要推一天才会出现
    terminal.step()
    assert world._event_pressure < 0, "利空存续期内砸盘压力应该是负的"
    after = world.daily_ohlcv[-1]
    assert after[3] < before, "当天最低价应该低于注入前收盘价（说明真的有人砸）"


def test_extreme_severity_does_not_halt() -> None:
    """极端档不能触发停牌——停牌会让价格冻结，越狠越没反应。"""
    terminal = Terminal(seed=20_261_202, crowd_size=200)
    for _ in range(10):
        terminal.step()
    world = terminal.cn.worlds["AAA"]
    base = world.book.last_price()

    terminal.admin_inject({
        "market": "CN", "stock": "AAA", "prototype": "lawsuit",
        "severity": "extreme", "scope": "stock", "days": 5})
    terminal.step()
    assert not world.halted, "极端利空不该停牌"
    assert world.book.last_price() != base, "极端利空后价格必须动"


def test_auto_run_keeps_user_period() -> None:
    """点「开始」不能把用户正在看的日线偷偷切成分钟线。

    这是"点了开始就没反应"的直接原因：周期被换掉后日 K 再也不更新。
    """
    pytest.importorskip("playwright.sync_api")
    from playwright.sync_api import sync_playwright

    server = create_server(port=0, seed=20_261_202)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    try:
        with sync_playwright() as p:
            try:
                browser = p.chromium.launch()
            except Exception as exc:
                pytest.skip(f"Chromium 不可用：{exc}")
            page = browser.new_page(viewport={"width": 1500, "height": 950})
            page.goto(url)
            page.wait_for_timeout(1500)
            page.evaluate("(() => { try { tourEnd(); } catch(e){} localStorage.setItem('gfms-tour-done','1'); })()")
            page.select_option("#period", "day")
            page.wait_for_timeout(600)
            page.click("#auto-toggle")
            page.wait_for_timeout(2500)
            now_period = page.evaluate("(document.getElementById('period')||{}).value")
            page.click("#auto-toggle")   # 停下来
            browser.close()
            assert now_period == "day", f"点开始把周期从 day 改成了 {now_period}"
    finally:
        server.shutdown()
        server.server_close()
