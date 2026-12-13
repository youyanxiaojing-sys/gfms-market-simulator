import json
import threading
import urllib.request

from gfms.server.app import create_server


def start_server():
    server = create_server(port=0, seed=20_261_202, crowd_size=50)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


def get_json(url: str) -> dict:
    with urllib.request.urlopen(url, timeout=10) as response:
        return json.loads(response.read().decode("utf-8"))


def post_json(url: str, payload: dict) -> dict:
    data = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.loads(response.read().decode("utf-8"))


def test_terminal_serves_page_and_state() -> None:
    server, base = start_server()
    try:
        with urllib.request.urlopen(base + "/", timeout=10) as response:
            body = response.read().decode("utf-8")
        assert "GFMS 交易终端" in body
        state = get_json(base + "/api/state")
        assert state["totals"]["currency"] == 0
        assert state["totals"]["securities"] == 0
        assert "account" in state and "book" in state
    finally:
        server.shutdown()
        server.server_close()


def test_invalid_lot_rejected_by_terminal() -> None:
    server, base = start_server()
    try:
        result = post_json(base + "/api/order", {"side": "buy", "qty": 150, "price": 10_000})
        assert result["ok"] is False
    finally:
        server.shutdown()
        server.server_close()


def test_order_then_step_then_ledger_stays_balanced() -> None:
    server, base = start_server()
    try:
        placed = post_json(base + "/api/order", {"side": "buy", "qty": 100, "price": 10_000})
        assert placed["ok"] is True
        stepped = post_json(base + "/api/step", {})
        assert stepped["ok"] is True
        state = get_json(base + "/api/state")
        assert state["day"] == 1
        assert state["totals"]["currency"] == 0
        assert state["totals"]["securities"] == 0
    finally:
        server.shutdown()
        server.server_close()


def test_cancel_own_order() -> None:
    server, base = start_server()
    try:
        post_json(base + "/api/order", {"side": "buy", "qty": 100, "price": 9_000})
        state = get_json(base + "/api/state")
        own = [o for o in state["orders"] if o["price"] == 9_000]
        assert own
        cancelled = post_json(base + "/api/cancel", {"order_id": own[-1]["id"]})
        assert cancelled["ok"] is True
    finally:
        server.shutdown()
        server.server_close()


def test_state_supports_two_markets() -> None:
    server, base = start_server()
    try:
        cn = get_json(base + "/api/state?market=CN")
        us = get_json(base + "/api/state?market=US")
        assert cn["currency"] == "CNY" and us["currency"] == "USD"
        assert "CNY" in cn["wallets"] and "USD" in cn["wallets"]
    finally:
        server.shutdown()
        server.server_close()


def test_convert_changes_wallets() -> None:
    server, base = start_server()
    try:
        before = get_json(base + "/api/state")
        result = post_json(base + "/api/convert", {"direction": "CN2US", "amount": 72_000})
        assert result["ok"] is True
        after = get_json(base + "/api/state")
        assert after["wallets"]["CNY"] < before["wallets"]["CNY"]
        assert after["wallets"]["USD"] > before["wallets"]["USD"]
    finally:
        server.shutdown()
        server.server_close()


def test_admin_status_and_time_control() -> None:
    server, base = start_server()
    try:
        status = get_json(base + "/api/admin/status")
        assert status["day"] == 0
        for market in status["markets"].values():
            assert market["invariants"]["currency"] == 0
            assert market["invariants"]["securities"] == 0
        paused = post_json(base + "/api/admin/time", {"action": "pause"})
        assert paused["ok"] is True
        assert get_json(base + "/api/admin/status")["paused"] is True
        post_json(base + "/api/admin/time", {"action": "resume"})
    finally:
        server.shutdown()
        server.server_close()


def test_admin_injection_is_audited_and_affects_state() -> None:
    server, base = start_server()
    try:
        result = post_json(
            base + "/api/admin/inject",
            {"market": "CN", "stock": "AAA", "prototype": "supply_shock", "effect_bps": -400, "days": 2},
        )
        assert result["ok"] is True
        status = get_json(base + "/api/admin/status")
        assert any(item["kind"] == "inject" and item["intervention"] for item in status["audit"])
        assert status["markets"]["CN:AAA"]["events"]
        post_json(base + "/api/step", {})
        after = get_json(base + "/api/admin/status")
        assert after["markets"]["CN:AAA"]["events"][0]["left"] <= 1
    finally:
        server.shutdown()
        server.server_close()


def test_explain_endpoint_returns_chain() -> None:
    server, base = start_server()
    try:
        post_json(base + "/api/step", {})
        state = get_json(base + "/api/state")
        if not state["trades"]:
            return
        result = get_json(base + "/api/explain?market=CN&stock=AAA&trade_id=1")
        assert result["ok"] is True
        assert result["chain"]
    finally:
        server.shutdown()
        server.server_close()


def test_bars_endpoint_returns_daily_candles() -> None:
    server, base = start_server()
    try:
        for _ in range(3):
            post_json(base + "/api/step", {})
        data = get_json(base + "/api/bars?market=CN&stock=AAA")
        assert data["ok"] is True
        for bar in data["bars"]:
            assert bar["high"] >= bar["low"]
            assert bar["volume"] > 0
    finally:
        server.shutdown()
        server.server_close()


def test_metrics_are_present_and_consistent() -> None:
    server, base = start_server()
    try:
        for _ in range(3):
            post_json(base + "/api/step", {})
        state = get_json(base + "/api/state")
        metrics = state["metrics"]
        assert metrics["prev_close"] > 0
        assert isinstance(metrics["change_bps"], int)
        assert metrics["amplitude_bps"] >= 0
        assert metrics["volume"] >= 0
    finally:
        server.shutdown()
        server.server_close()


def test_watchlist_and_alert_trigger() -> None:
    server, base = start_server()
    try:
        added = post_json(base + "/api/watchlist", {"action": "add", "market": "CN", "stock": "CCC"})
        assert added["ok"] is True
        state = get_json(base + "/api/watchlist")
        assert "CN:CCC" in state["items"]

        alert = post_json(base + "/api/alert", {"market": "CN", "stock": "AAA", "price": 1, "direction": "above"})
        assert alert["ok"] is True
        post_json(base + "/api/step", {})
        after = get_json(base + "/api/watchlist")
        assert after["triggered"], "价格必然高于一分钱，提醒应触发"
    finally:
        server.shutdown()
        server.server_close()


def test_pnl_and_history_endpoints() -> None:
    server, base = start_server()
    try:
        initial = get_json(base + "/api/state")
        assert initial["metrics"]["pnl"] == 0
        for _ in range(3):
            post_json(base + "/api/step", {})
        state = get_json(base + "/api/state")
        assert isinstance(state["metrics"]["pnl"], int)
        history = get_json(base + "/api/history?market=CN&stock=AAA")
        assert history["ok"] is True
        assert all("mine" in row for row in history["rows"])
    finally:
        server.shutdown()
        server.server_close()


def test_change_alert_triggers() -> None:
    server, base = start_server()
    try:
        post_json(base + "/api/alert", {"market": "CN", "stock": "AAA",
                                        "direction": "change_above", "threshold_bps": -10_000})
        post_json(base + "/api/step", {})
        state = get_json(base + "/api/watchlist")
        assert any("涨跌幅" in item for item in state["triggered"])
    finally:
        server.shutdown()
        server.server_close()


def test_admin_batch_runs_multiple_seeds() -> None:
    server, base = start_server()
    try:
        result = post_json(base + "/api/admin/batch", {"seeds": 3, "days": 20})
        assert result["ok"] is True
        assert len(result["returns"]) == 3
        assert result["min"] <= result["mean"] <= result["max"]
    finally:
        server.shutdown()
        server.server_close()


def test_admin_parameters_are_clamped_and_audited() -> None:
    server, base = start_server()
    try:
        result = post_json(base + "/api/admin/params", {
            "market": "CN", "stock": "AAA", "action": "set",
            "event_rate_pct": 500, "mm_spread_pct": 10, "risk_bias": -20,
        })
        assert result["ok"] is True
        params = result["params"]
        assert params["event_rate_pct"] == 300
        assert params["mm_spread_pct"] == 25
        assert params["risk_bias"] == -20
        status = get_json(base + "/api/admin/status")
        assert any(item["kind"] == "params" for item in status["audit"])
    finally:
        server.shutdown()
        server.server_close()


def test_chaos_preset_applies_knobs() -> None:
    server, base = start_server()
    try:
        result = post_json(base + "/api/admin/preset", {"market": "CN", "stock": "AAA", "preset": "stress"})
        assert result["ok"] is True
        params = post_json(base + "/api/admin/params", {"market": "CN", "stock": "AAA", "action": "get"})
        assert params["params"]["event_rate_pct"] == 300
        assert params["params"]["mm_spread_pct"] == 220
    finally:
        server.shutdown()
        server.server_close()


def test_admin_fork_compares_without_touching_parent() -> None:
    from gfms.core.store import Store
    from gfms.server.app import Terminal

    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        store = Store(f"{tmp}/f.db")
        try:
            terminal = Terminal(store=store)
            for _ in range(5):
                terminal.step()
            parent_head = terminal.cn.worlds["AAA"].chain.head
            result = terminal.admin_fork({"market": "CN", "stock": "AAA", "day": 2, "preset": "stress"})
            assert result["ok"] is True, result.get("message")
            assert terminal.cn.worlds["AAA"].chain.head == parent_head
            assert result["fork"]["parent_price"] is not None
        finally:
            # 必须在 finally 里关：断言失败时若跳过 close()，Windows 上临时目录删不掉，
            # 真正的失败原因会被 PermissionError 盖住（这个坑已经踩过一次）。
            store.close()


def test_limitations_endpoint_lists_assumptions() -> None:
    server, base = start_server()
    try:
        data = get_json(base + "/api/limitations")
        assert data["ok"] is True
        assert len(data["limitations"]) >= 5
        assert "模拟" in data["disclaimer"]
    finally:
        server.shutdown()
        server.server_close()


def test_large_order_returns_risk_hint() -> None:
    server, base = start_server()
    try:
        # 初始现金提高后权益变大，需更大单才能触发“仓位集中”提示（约占总权益 30% 以上）
        result = post_json(base + "/api/order", {"side": "sell", "qty": 95_000, "price": 10_000})
        assert result["ok"] is True
        assert result.get("hints"), "大额订单应当给出风险提示"
    finally:
        server.shutdown()
        server.server_close()


def test_review_endpoint_returns_flags() -> None:
    server, base = start_server()
    try:
        for _ in range(3):
            post_json(base + "/api/step", {})
        data = get_json(base + "/api/review?market=CN&stock=AAA")
        assert data["ok"] is True
        assert isinstance(data["flags"], list)
    finally:
        server.shutdown()
        server.server_close()


def test_session_summary_fields() -> None:
    server, base = start_server()
    try:
        for _ in range(3):
            post_json(base + "/api/step", {})
        data = get_json(base + "/api/summary?market=CN&stock=AAA")
        assert data["ok"] is True
        assert {"return_bps", "volatility_bps", "risk_adjusted", "review"} <= set(data)
    finally:
        server.shutdown()
        server.server_close()


def test_summary_includes_luck_percentile() -> None:
    server, base = start_server()
    try:
        post_json(base + "/api/step", {})
        data = get_json(base + "/api/summary?market=CN&stock=AAA")
        assert 0 <= data["luck_percentile"] <= 100
    finally:
        server.shutdown()
        server.server_close()


def test_report_renders_html_with_disclaimer() -> None:
    server, base = start_server()
    try:
        with urllib.request.urlopen(base + "/api/report?market=CN&stock=AAA", timeout=10) as response:
            body = response.read().decode("utf-8")
        assert "GFMS 复盘报告" in body
        assert "模拟世界，非投资建议" in body
        assert "模型局限" in body
    finally:
        server.shutdown()
        server.server_close()


def test_industry_index_endpoint() -> None:
    server, base = start_server()
    try:
        post_json(base + "/api/step", {})
        data = get_json(base + "/api/industry")
        assert data["ok"] is True
        assert data["members"] == ["AAA"]
    finally:
        server.shutdown()
        server.server_close()


def test_admin_region_shock_is_audited() -> None:
    server, base = start_server()
    try:
        result = post_json(base + "/api/admin/region", {"region": "port", "effect_bps": -300})
        assert result["ok"] is True
        assert result["applied"]["AAA"] == -300
        status = get_json(base + "/api/admin/status")
        assert any(item["kind"] == "region" for item in status["audit"])
    finally:
        server.shutdown()
        server.server_close()


def test_minute_bars_endpoint() -> None:
    server, base = start_server()
    try:
        for _ in range(3):
            post_json(base + "/api/step", {})
        data = get_json(base + "/api/bars?market=CN&stock=AAA&period=minute")
        assert data["ok"] is True
        assert len(data["bars"]) <= 240
        assert all(bar["high"] >= bar["low"] for bar in data["bars"])
    finally:
        server.shutdown()
        server.server_close()


def test_rumor_and_clarification_endpoints() -> None:
    server, base = start_server()
    try:
        rumor = post_json(base + "/api/admin/rumor", {"market": "CN", "stock": "AAA", "effect_bps": -180})
        assert rumor["ok"] is True
        clarify = post_json(base + "/api/admin/rumor", {"market": "CN", "stock": "AAA", "action": "clarify"})
        assert clarify["ok"] is True
        status = get_json(base + "/api/admin/status")
        kinds = {item["kind"] for item in status["audit"]}
        assert {"rumor", "clarify"} <= kinds
    finally:
        server.shutdown()
        server.server_close()


def test_truth_reveal_endpoint() -> None:
    server, base = start_server()
    try:
        post_json(base + "/api/admin/rumor", {"market": "CN", "stock": "AAA", "effect_bps": -120})
        data = get_json(base + "/api/reveal?market=CN&stock=AAA")
        assert data["ok"] is True
        # 默认单机模式不泄露潜变量真值与事件真实影响，只给公布值
        assert data["latent"] is None
        assert data["rumors"], "注入的传闻应出现在揭示结果里（但只含公开字段）"
        assert all("true_effect_bps" not in item for item in data["rumors"])
        assert all("true_effect_bps" not in item for item in data["events"])
    finally:
        server.shutdown()
        server.server_close()


def test_state_includes_market_regime() -> None:
    server, base = start_server()
    try:
        for _ in range(5):
            post_json(base + "/api/step", {})
        regime = get_json(base + "/api/state")["regime"]
        assert regime["trend"] in {"上涨", "下跌", "震荡", "未知"}
        assert isinstance(regime["labels"], list)
    finally:
        server.shutdown()
        server.server_close()


def test_typical_facts_endpoint() -> None:
    server, base = start_server()
    try:
        for _ in range(10):
            post_json(base + "/api/step", {})
        data = get_json(base + "/api/facts?market=CN&stock=AAA")
        assert data["ok"] is True
        assert "kurtosis" in data["facts"]
        assert data["days"] >= 1
    finally:
        server.shutdown()
        server.server_close()


def test_order_types_and_fok_refund() -> None:
    server, base = start_server()
    try:
        market = post_json(base + "/api/order", {"side": "buy", "qty": 100, "price": 10_000,
                                                 "order_type": "market"})
        assert market["ok"] is True
        before = get_json(base + "/api/state")["account"]["cash"]
        fok = post_json(base + "/api/order", {"side": "buy", "qty": 10_000, "price": 9_000,
                                              "order_type": "fok"})
        assert fok["ok"] is False, "盘口没有卖的，FOK 必须拒单"
        after = get_json(base + "/api/state")["account"]["cash"]
        assert after == before, "拒单必须把钱退回来"
    finally:
        server.shutdown()
        server.server_close()


def test_terminal_accepts_sell_stop_order() -> None:
    server, base = start_server()
    try:
        result = post_json(base + "/api/order", {"side": "sell", "qty": 100, "price": 9_000,
                                                 "order_type": "stop"})
        assert result["ok"] is True
        buy_stop = post_json(base + "/api/order", {"side": "buy", "qty": 100, "price": 10_500,
                                                  "order_type": "stop"})
        assert buy_stop["ok"] is True
    finally:
        server.shutdown()
        server.server_close()


def test_rejection_messages_are_specific() -> None:
    server, base = start_server()
    try:
        odd = post_json(base + "/api/order", {"side": "buy", "qty": 150, "price": 10_000})
        assert "整数倍" in odd["message"]
        band = post_json(base + "/api/order", {"side": "buy", "qty": 100, "price": 20_000})
        assert "涨跌幅" in band["message"]
        cash = post_json(base + "/api/order", {"side": "buy", "qty": 1_000_000, "price": 10_000})
        assert "资金不足" in cash["message"]
        shares = post_json(base + "/api/order", {"side": "sell", "qty": 999_900, "price": 10_000})
        assert "证券不足" in shares["message"]
    finally:
        server.shutdown()
        server.server_close()


def test_state_exposes_price_band() -> None:
    server, base = start_server()
    try:
        band = get_json(base + "/api/state")["band"]
        assert band and band["low"] < band["high"]
        us = get_json(base + "/api/state?market=US&stock=USX")["band"]
        assert us is None, "美股没有涨跌幅限制"
    finally:
        server.shutdown()
        server.server_close()


def test_state_reports_session_kind() -> None:
    server, base = start_server()
    try:
        session = get_json(base + "/api/state")["session"]
        assert session in {"trading", "holiday"}
    finally:
        server.shutdown()
        server.server_close()


def test_auction_days_keep_ledger_balanced() -> None:
    from gfms.server.app import Terminal

    terminal = Terminal(days=30)
    for _ in range(10):
        terminal.step()
    for world in terminal.cn.worlds.values():
        world.ledger.assert_invariants()
        assert world.currency_total() == 0
    terminal.us.ledger.assert_invariants()


def test_scenario_endpoint_runs_named_scenario() -> None:
    server, base = start_server()
    try:
        data = get_json(base + "/api/scenario?key=rate_hike&seed=1")
        assert data["ok"] is True
        assert data["name"] and data["questions"]
        bad = get_json(base + "/api/scenario?key=no_such")
        assert bad["ok"] is False and bad["catalog"]
    finally:
        server.shutdown()
        server.server_close()


def test_news_for_date_endpoint() -> None:
    server, base = start_server()
    try:
        for _ in range(25):
            post_json(base + "/api/step", {})
        date_str = get_json(base + "/api/state")["date"]
        data = get_json(base + f"/api/news?market=CN&stock=AAA&date={date_str}")
        assert data["ok"] is True
        assert isinstance(data["items"], list)
    finally:
        server.shutdown()
        server.server_close()


def test_player_can_buy_bonds() -> None:
    server, base = start_server()
    try:
        before = get_json(base + "/api/state")["bond"]
        result = post_json(base + "/api/bond", {"market": "CN", "stock": "AAA", "qty": 100})
        assert result["ok"] is True
        after = get_json(base + "/api/state")["bond"]
        assert after["held"] == before["held"] + 100
        assert after["value"] > before["value"]
    finally:
        server.shutdown()
        server.server_close()


def test_admin_session_boundaries_endpoint() -> None:
    server, base = start_server()
    try:
        data = get_json(base + "/api/admin/sessions")
        assert data["ok"] is True
        assert data["boundaries"][0]["time"] == "09:30"
        assert data["intraday"] is False
        assert "分段" in data["note"]
    finally:
        server.shutdown()
        server.server_close()


def test_news_duplicate_rate_endpoint() -> None:
    server, base = start_server()
    try:
        for _ in range(40):
            post_json(base + "/api/step", {})
        data = get_json(base + "/api/news/stats?market=CN&stock=AAA")
        assert data["ok"] is True
        assert 0.0 <= data["duplicate_rate"] <= 1.0
        assert data["unique"] <= data["total"]
    finally:
        server.shutdown()
        server.server_close()


def test_event_frequency_endpoint() -> None:
    server, base = start_server()
    try:
        for _ in range(80):
            post_json(base + "/api/step", {})
        data = get_json(base + "/api/events/stats?market=CN&stock=AAA")
        assert data["ok"] is True
        assert data["total"] >= 0
        assert 0.0 <= data["low_level_share"] <= 1.0
    finally:
        server.shutdown()
        server.server_close()


def test_long_session_with_allocator_and_auction_is_stable() -> None:
    from gfms.server.app import Terminal

    terminal = Terminal(days=120)
    for _ in range(60):
        terminal.step()
    stats = terminal.event_stats("CN", "AAA")
    assert stats["total"] >= 1
    for world in terminal.cn.worlds.values():
        world.ledger.assert_invariants()


def test_index_composition_endpoint() -> None:
    server, base = start_server()
    try:
        data = get_json(base + "/api/index")
        assert data["ok"] is True
        assert len(data["members"]) == 8
        assert sum(item["weight_bp"] for item in data["members"]) == 10_000
    finally:
        server.shutdown()
        server.server_close()


def test_market_breadth_endpoint() -> None:
    server, base = start_server()
    try:
        for _ in range(8):
            post_json(base + "/api/step", {})
        data = get_json(base + "/api/breadth?market=CN")
        assert data["ok"] is True
        total = data["advances"] + data["declines"] + data["unchanged"]
        assert total == 8
        assert -1.0 <= data["breadth"] <= 1.0
    finally:
        server.shutdown()
        server.server_close()


def test_risk_panel_endpoint() -> None:
    server, base = start_server()
    try:
        for _ in range(25):
            post_json(base + "/api/step", {})
        data = get_json(base + "/api/risk?window=20")
        assert data["ok"] is True
        assert len(data["volatility_bps"]) == 8
        assert len(data["correlations"]) == 28
    finally:
        server.shutdown()
        server.server_close()


def test_step_during_intraday_closes_the_day_once() -> None:
    """盘中（刚开过盘）点「推进交易日」应把当天走完到收盘，天数只 +1。"""
    server, base = start_server()
    try:
        post_json(base + "/api/admin/boundary", {"boundary": "morning"})
        assert get_json(base + "/api/state")["day"] == 0
        assert get_json(base + "/api/admin/sessions")["intraday"] is True

        stepped = post_json(base + "/api/step", {})
        assert stepped["ok"] is True
        assert get_json(base + "/api/state")["day"] == 1          # 只前进一天
        assert get_json(base + "/api/admin/sessions")["intraday"] is False
    finally:
        server.shutdown()
        server.server_close()


def test_intraday_boundaries_advance_terminal_only_at_close() -> None:
    server, base = start_server()
    try:
        morning = post_json(base + "/api/admin/boundary", {"boundary": "morning"})
        assert morning["ok"] is True and morning["finished"] is False
        assert get_json(base + "/api/state")["day"] == 0

        # 盘中点「推进交易日」不该被一巴掌打回来，它应当把这一天走完到收盘、
        # 天数 +1（只结算一次）。单独一条测试覆盖，见 test_step_...。

        post_json(base + "/api/admin/boundary", {"boundary": "afternoon"})
        close = post_json(base + "/api/admin/boundary", {"boundary": "close"})
        assert close["ok"] is True and close["finished"] is True
        assert get_json(base + "/api/state")["day"] == 1

        sessions = get_json(base + "/api/admin/sessions")
        assert sessions["intraday"] is False
    finally:
        server.shutdown()
        server.server_close()


def test_gold_endpoint_and_state_expose_model_price() -> None:
    server, base = start_server()
    try:
        post_json(base + "/api/step", {})
        state = get_json(base + "/api/state")
        assert state["gold"]["is_model_price"] is True
        assert state["gold"]["price"] > 0
        data = get_json(base + "/api/gold")
        assert data["ok"] is True
        assert data["is_model_price"] is True
        assert {item["channel"] for item in data["factors"]} == {"实际利率", "预期差", "避险需求"}
    finally:
        server.shutdown()
        server.server_close()


def test_pause_blocks_step_and_jump_forward_advances_days() -> None:
    server, base = start_server()
    try:
        post_json(base + "/api/admin/time", {"action": "pause"})
        blocked = post_json(base + "/api/step", {})
        assert blocked["ok"] is False and "暂停" in blocked["message"]

        jumped = post_json(base + "/api/admin/time", {"action": "jump", "days": 5})
        assert jumped["ok"] is True
        assert jumped["day"] == 5
        assert get_json(base + "/api/state")["day"] == 5

        post_json(base + "/api/admin/time", {"action": "resume"})
        assert post_json(base + "/api/step", {})["ok"] is True
        assert get_json(base + "/api/state")["day"] == 6
    finally:
        server.shutdown()
        server.server_close()


def test_bars_support_multiple_periods_and_adjustment() -> None:
    server, base = start_server()
    try:
        for _ in range(3):
            post_json(base + "/api/step", {})
        for period in ("1m", "5m", "15m", "60m", "day"):
            data = get_json(base + f"/api/bars?market=CN&stock=AAA&period={period}")
            assert data["ok"] is True, period
            assert isinstance(data["bars"], list)
        raw = get_json(base + "/api/bars?market=CN&stock=AAA&period=day&adjust=none")
        backward = get_json(base + "/api/bars?market=CN&stock=AAA&period=day&adjust=backward")
        assert len(raw["bars"]) == len(backward["bars"])
        assert backward["bars"] and backward["bars"][-1]["close"] > 0
    finally:
        server.shutdown()
        server.server_close()


def test_classroom_scenarios_and_run() -> None:
    server, base = start_server()
    try:
        scenarios = get_json(base + "/api/classroom/scenarios")
        assert scenarios["ok"] is True and len(scenarios["scenarios"]) >= 12
        result = post_json(base + "/api/classroom/run",
                           {"seed": 7, "days": 30, "students": ["学生甲", "学生乙"]})
        assert result["ok"] is True
        assert len(result["students"]) == 2
        for row in result["students"]:
            assert "risk_adjusted" in row and 0 <= row["luck_percentile"] <= 100
        with urllib.request.urlopen(base + "/teacher", timeout=10) as response:
            assert "教师控制台" in response.read().decode("utf-8")
    finally:
        server.shutdown()
        server.server_close()


def test_auth_roles_gate_reveal_and_admin() -> None:
    import urllib.error

    from gfms.server.auth import Role

    server = create_server(port=0, seed=20_261_202, auth=True, crowd_size=50)
    terminal = server.RequestHandlerClass.terminal
    terminal.users.add_user("teacher1", "pass1234", Role.TEACHER)
    terminal.users.add_user("admin1", "pass1234", Role.ADMIN)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        def login(name: str) -> str:
            data = post_json(base + "/api/login", {"name": name, "password": "pass1234"})
            assert data["ok"] is True
            return data["token"]

        def get(path: str, token: str | None):
            request = urllib.request.Request(base + path)
            if token:
                request.add_header("X-Auth-Token", token)
            with urllib.request.urlopen(request, timeout=10) as response:
                return json.loads(response.read().decode("utf-8"))

        teacher = login("teacher1")
        admin = login("admin1")
        assert get("/api/reveal", teacher)["ok"] is True
        assert get("/api/reveal", admin)["ok"] is True

        for path, token in (("/api/reveal", None), ("/api/admin/status", teacher)):
            try:
                get(path, token)
                raise AssertionError("应当被拒绝：" + path)
            except urllib.error.HTTPError as exc:
                assert exc.code == 403
        status = get("/api/admin/status", admin)
        assert "markets" in status and "paused" in status
    finally:
        server.shutdown()
        server.server_close()


def test_search_and_economic_calendar_endpoints() -> None:
    server, base = start_server()
    try:
        hits = get_json(base + "/api/search?q=AAA")
        assert hits["ok"] is True and hits["hits"]
        assert hits["hits"][0]["stock"] == "AAA"

        from urllib.parse import quote
        industry = get_json(base + "/api/search?q=" + quote("科技"))
        assert industry["ok"] is True and industry["hits"]

        calendar = get_json(base + "/api/calendar?market=CN&days=10")
        assert calendar["ok"] is True
        assert calendar["phases"]
        assert {item["phase"] for item in calendar["phases"]} & {
            "pre_open", "open_auction", "continuous", "lunch", "close_auction", "post_close"
        }
        assert isinstance(calendar["upcoming"], list)
    finally:
        server.shutdown()
        server.server_close()


def test_classroom_export_returns_csv() -> None:
    server, base = start_server()
    try:
        data = post_json(base + "/api/classroom/export",
                         {"seed": 9, "days": 20, "students": ["学生甲", "学生乙"]})
        assert data["ok"] is True
        assert data["filename"].endswith(".csv")
        lines = data["content"].strip().splitlines()
        assert lines[0].startswith("学生")
        assert len(lines) == 3
    finally:
        server.shutdown()
        server.server_close()


def test_policy_action_moves_rate_and_bond_with_audit() -> None:
    server, base = start_server()
    try:
        post_json(base + "/api/tick", {"minutes": 1})
        before = get_json(base + "/api/state")
        result = post_json(base + "/api/admin/policy",
                           {"market": "CN", "stock": "AAA", "action": "raise", "bps": 50})
        assert result["ok"] is True
        policy = result["rows"][0]["policy_rate"]
        bond = result["rows"][0]["bond_yield"]
        assert policy[1] == policy[0] + 50
        assert bond[1] >= bond[0]
        status = get_json(base + "/api/admin/status")
        assert any(item["kind"] == "policy" for item in status["audit"])
    finally:
        server.shutdown()
        server.server_close()


def test_event_injection_is_bounded_by_prototype_range() -> None:
    server, base = start_server()
    try:
        light = post_json(base + "/api/admin/inject",
                          {"market": "CN", "stock": "AAA", "prototype": "supply_shock",
                           "severity": "light"})
        heavy = post_json(base + "/api/admin/inject",
                          {"market": "CN", "stock": "AAA", "prototype": "supply_shock",
                           "severity": "heavy"})
        assert light["ok"] and heavy["ok"]
        assert abs(heavy["effect_bps"]) >= abs(light["effect_bps"])
        assert light["range"][0] <= light["effect_bps"] <= light["range"][1]
        clamped = post_json(base + "/api/admin/inject",
                            {"market": "CN", "stock": "AAA", "prototype": "supply_shock",
                             "effect_bps": -99999})
        assert clamped["ok"] is True
        assert clamped["effect_bps"] >= clamped["range"][0]
        assert "钳制" in clamped["message"]
    finally:
        server.shutdown()
        server.server_close()


def test_policy_scope_all_and_crisis_injection_hits_every_market() -> None:
    server, base = start_server()
    try:
        before = [get_json(base + f"/api/admin/overview?market={name}")["policy_rate_bps"]
                  for name in ("CN", "US", "JP", "EU")]
        result = post_json(base + "/api/admin/policy",
                           {"market": "CN", "action": "raise", "bps": 25, "scope": "all"})
        assert result["ok"] is True and len(result["rows"]) == 4
        after = [get_json(base + f"/api/admin/overview?market={name}")["policy_rate_bps"]
                 for name in ("CN", "US", "JP", "EU")]
        assert all(a > b for a, b in zip(after, before))

        injected = post_json(base + "/api/admin/inject",
                             {"market": "CN", "stock": "AAA",
                              "prototype": "global_financial_crisis",
                              "severity": "extreme", "scope": "all", "days": 2})
        assert injected["ok"] is True
        assert "共 30 只股票" in injected["message"]
        terminal = server.RequestHandlerClass.terminal
        active = sum(1 for link in terminal.multi.markets.values() if link.market.events.active)
        assert active == 30
    finally:
        server.shutdown()
        server.server_close()


def test_tick_advances_intraday_and_rolls_days() -> None:
    server, base = start_server()
    try:
        first = post_json(base + "/api/tick", {"minutes": 120})
        assert first["ok"] is True and first["day"] == 0
        post_json(base + "/api/tick", {"minutes": 240})
        post_json(base + "/api/tick", {"minutes": 240})
        state = get_json(base + "/api/state")
        assert state["day"] >= 1
        assert state["totals"]["currency"] == 0
        assert state["totals"]["securities"] == 0
    finally:
        server.shutdown()
        server.server_close()


def test_admin_can_add_player_capital_through_ledger() -> None:
    server, base = start_server()
    try:
        before = get_json(base + "/api/state")["account"]["cash"]
        result = post_json(base + "/api/admin/capital", {"market": "CN", "amount": 50_000_000})
        assert result["ok"] is True
        after = get_json(base + "/api/state")["account"]["cash"]
        assert after == before + 50_000_000
        state = get_json(base + "/api/state")
        assert state["totals"]["currency"] == 0
        status = get_json(base + "/api/admin/status")
        assert any(item["kind"] == "capital" for item in status["audit"])
    finally:
        server.shutdown()
        server.server_close()


def test_industry_sensitivity_scales_same_event_differently() -> None:
    server, base = start_server()
    try:
        result = post_json(base + "/api/admin/inject",
                           {"market": "CN", "stock": "AAA", "prototype": "supply_shock",
                            "severity": "heavy", "scope": "market", "days": 2})
        assert result["ok"] is True
        terminal = server.RequestHandlerClass.terminal
        effects = {}
        for stock in ("AAA", "CCC"):
            world = terminal.multi.markets[f"CN:{stock}"].market
            effects[stock] = abs(world.events.active[-1].effect_bps)
        # 能源（CCC）对供给冲击的敏感度高于科技（AAA）
        assert effects["CCC"] > effects["AAA"]
    finally:
        server.shutdown()
        server.server_close()


def test_stock_names_and_search_by_name() -> None:
    from urllib.parse import quote

    server, base = start_server()
    try:
        state = get_json(base + "/api/state")
        assert state["stock_names"]["AAA"] == "星河芯片"
        hits = get_json(base + "/api/search?q=" + quote("芯片"))
        assert hits["ok"] is True and hits["hits"]
        assert hits["hits"][0]["name"] == "星河芯片"
    finally:
        server.shutdown()
        server.server_close()


def test_policy_hike_reprices_fundamentals_immediately() -> None:
    server, base = start_server()
    try:
        post_json(base + "/api/step", {})
        terminal = server.RequestHandlerClass.terminal
        world = terminal.cn.worlds["AAA"]
        before = world.agent("agent:001").fundamental
        result = post_json(base + "/api/admin/policy",
                           {"market": "CN", "action": "raise", "bps": 100})
        assert result["ok"] is True
        assert world.agent("agent:001").fundamental < before
        assert world.book.last_price() is not None
        assert result["rows"][0]["price"][0] is not None
    finally:
        server.shutdown()
        server.server_close()


def test_health_endpoint_reports_ledger_invariants() -> None:
    server, base = start_server()
    try:
        post_json(base + "/api/tick", {"minutes": 60})
        data = get_json(base + "/api/health")
        assert data["ok"] is True
        assert data["currency_total"] == 0
        assert data["securities_total"] == 0
        assert data["markets"] == 30
    finally:
        server.shutdown()
        server.server_close()


def test_export_trades_returns_csv() -> None:
    server, base = start_server()
    try:
        for _ in range(3):
            post_json(base + "/api/step", {})
        data = get_json(base + "/api/export/trades?market=CN&stock=AAA")
        assert data["ok"] is True
        assert data["content"].splitlines()[0].startswith("trade_id")
        assert data["count"] >= 1
    finally:
        server.shutdown()
        server.server_close()


def test_company_detail_returns_links_and_financials() -> None:
    server, base = start_server()
    try:
        data = get_json(base + "/api/company?market=CN&stock=AAA")
        assert data["ok"] is True
        assert data["name"]
        assert len(data["reports"]) == 4
        assert all("eps" in row and "revenue" in row for row in data["reports"])
        first = data["reports"][-1]
        again = get_json(base + "/api/company?market=CN&stock=AAA")["reports"][-1]
        assert first == again
    finally:
        server.shutdown()
        server.server_close()


def test_second_and_month_bars_are_consistent() -> None:
    server, base = start_server()
    try:
        for _ in range(2):
            post_json(base + "/api/tick", {"seconds": 3600})
        seconds = get_json(base + "/api/bars?market=CN&stock=AAA&period=1s")["bars"]
        assert seconds, "秒级 K 线应有数据"
        month = get_json(base + "/api/bars?market=CN&stock=AAA&period=month")["bars"]
        assert month
        bar = month[-1]
        assert bar["high"] >= max(bar["open"], bar["close"])
        assert bar["low"] <= min(bar["open"], bar["close"])
        all_bars = get_json(base + "/api/bars?market=CN&stock=AAA&period=all")["bars"]
        assert all_bars
    finally:
        server.shutdown()
        server.server_close()
