"""生成可离线打开的进度预览页：docs/preview/index.html。

数据来自真实运行的四市场世界（A 股、美式、日本、欧洲规则集），不使用演示假数据。
"""

from __future__ import annotations

import sys
import time
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from gfms.content.holidays import HOLIDAYS_2026
from gfms.content.limitations import LIMITATIONS
from gfms.core import ruleset as rs  # noqa: E402
from gfms.core.bars import index_levels  # noqa: E402
from gfms.core.calendar import TradingCalendar  # noqa: E402
from gfms.lab.market import MarketWorld  # noqa: E402
from gfms.lab.multi import MultiMarket
from gfms.lab.stockmarket import StockMarket  # noqa: E402

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

SEED = 20_261_202
DAYS = 60
OUT = ROOT / "docs" / "preview" / "index.html"

MARKETS = (
    ("CN", rs.CN, "Asia/Shanghai", "#4cc9f0"),
    ("US", rs.US, "America/New_York", "#f59e0b"),
    ("JP", rs.JP, "Asia/Tokyo", "#a78bfa"),
    ("EU", rs.EU, "Europe/London", "#22c55e"),
)


def build_worlds() -> tuple[MultiMarket, dict[str, list[int]], dict[str, MarketWorld]]:
    multi = MultiMarket()
    worlds: dict[str, MarketWorld] = {}
    for index, (key, ruleset, tz, _) in enumerate(MARKETS):
        calendar = TradingCalendar(tz, ruleset.sessions, HOLIDAYS_2026.get(key, frozenset()), frozenset({2026}))
        world = MarketWorld(
            SEED + index,
            ruleset=ruleset,
            calendar=calendar,
            start_date=date(2026, 3, 2),
            agent_count=10,
            total_shares=2_000_000,
            shares_per_agent=100_000,
            cash_per_agent=1_000_000_000,
        )
        worlds[key] = world
        multi.add(key, world)
    multi.markets["CN"].linkages = {"US": 3_000, "EU": 2_000}
    multi.markets["US"].linkages = {"CN": 3_000, "EU": 4_000}
    multi.markets["EU"].linkages = {"US": 4_000, "CN": 1_000}
    multi.markets["JP"].linkages = {"US": 2_000, "CN": 2_000}

    primary = worlds["CN"]
    for day in primary.calendar.trading_days(primary.start_date, DAYS):
        multi.run_day(day)

    series = {key: index_levels(world.closes) for key, world in worlds.items()}
    series["ALL"] = multi.composite_index()
    return multi, series, worlds


def build_stock_market() -> dict[str, list[int]]:
    calendar = TradingCalendar("Asia/Shanghai", rs.CN.sessions, HOLIDAYS_2026["CN"], frozenset({2026}))
    market = StockMarket(
        SEED + 100,
        ruleset=rs.CN,
        calendar=calendar,
        start_date=date(2026, 3, 2),
        stocks=("AAA", "BBB", "CCC"),
        agent_count=8,
    )
    for day in market.worlds["AAA"].trading_dates(DAYS):
        market.run_day(day)
    return {stock: index_levels(world.closes) for stock, world in market.worlds.items()}


def multi_chart(
    series: dict[str, list[int]],
    width: int = 860,
    height: int = 300,
    colors: dict[str, str] | None = None,
) -> str:
    pad_x, pad_y = 48, 28
    values = [value for points in series.values() for value in points]
    low, high = min(values), max(values)
    span = max(1, high - low)
    parts = []
    palette = colors or ({key: color for key, _, _, color in MARKETS} | {"ALL": "#e2e8f0"})
    for key in series:
        points = series[key]
        color = palette.get(key, "#94a3b8")
        coords = []
        for index, value in enumerate(points):
            x = pad_x + (width - 2 * pad_x) * index / max(1, len(points) - 1)
            y = height - pad_y - (height - 2 * pad_y) * (value - low) / span
            coords.append(f"{x:.1f},{y:.1f}")
        stroke = 2.8 if key == "ALL" else 1.8
        parts.append(f'<polyline points="{" ".join(coords)}" fill="none" stroke="{color}" stroke-width="{stroke}"/>')
    legend_items = [(key, palette.get(key, "#94a3b8")) for key in series]
    legend = "".join(
        f'<rect x="{pad_x + i * 104}" y="8" width="10" height="10" fill="{color}"/>'
        f'<text x="{pad_x + i * 104 + 16}" y="17" fill="#94a3b8" font-size="12">{key}</text>'
        for i, (key, color) in enumerate(legend_items)
    )
    return f"""
<svg viewBox="0 0 {width} {height}" role="img" aria-label="四市场指数曲线" preserveAspectRatio="none">
  <line x1="{pad_x}" y1="{height - pad_y}" x2="{width - pad_x}" y2="{height - pad_y}" stroke="#243049"/>
  <line x1="{pad_x}" y1="{pad_y + 16}" x2="{pad_x}" y2="{height - pad_y}" stroke="#243049"/>
  {legend}
  {''.join(parts)}
  <text x="{pad_x - 8}" y="{pad_y + 20}" fill="#64748b" font-size="11" text-anchor="end">{high}</text>
  <text x="{pad_x - 8}" y="{height - pad_y}" fill="#64748b" font-size="11" text-anchor="end">{low}</text>
  <text x="{pad_x}" y="{height - 8}" fill="#64748b" font-size="11">第 1 个交易日</text>
  <text x="{width - pad_x}" y="{height - 8}" fill="#64748b" font-size="11" text-anchor="end">第 {DAYS} 个交易日</text>
</svg>"""


def gate_text(name: str) -> tuple[str, str]:
    path = ROOT / "docs" / "evidence" / name
    if not path.exists():
        return ("未生成", "warn")
    text = path.read_text(encoding="utf-8")
    if "失败项：无" in text:
        return ("通过", "ok")
    return ("有失败项", "bad")


def main() -> int:
    multi, series, worlds = build_worlds()
    stock_series = build_stock_market()
    primary = worlds["CN"]
    total_trades = sum(len(world.trades) for world in worlds.values())
    total_volume = sum(sum(t.qty for t in world.trades) for world in worlds.values())
    total_fees = primary.fee_balance()
    last_index = series["CN"][-1] if series["CN"] else 0
    change_bp = (last_index - 1_000) * 100 // 1_000 if last_index else 0

    phase0_state, phase0_class = gate_text("phase0-gate.txt")
    phase1_state, phase1_class = gate_text("phase1-gate.txt")

    seen: set[tuple[int, str]] = set()
    news = []
    for world in worlds.values():
        for item in world.news:
            key = (item.publish_day, item.text)
            if key not in seen:
                seen.add(key)
                news.append((item.publish_day, item.text, item.source.value, item.credibility_bps))
    news.sort(key=lambda item: (-item[0], item[1]))
    news = news[:6]
    news_rows = "".join(
        f'<div class="row"><span>{text}</span><span class="muted">{source} · {(credit / 100):.0f}%</span></div>'
        for _, text, source, credit in news
    ) or '<div class="muted">这段时间没有事件披露</div>'

    generated = time.strftime("%Y-%m-%d %H:%M:%S")

    page = f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>GFMS 进度预览</title>
<style>
  :root {{ --bg:#0b1220; --panel:#121a2b; --line:#1f2b42; --text:#e2e8f0; --muted:#94a3b8; --ok:#22c55e; --warn:#f59e0b; --bad:#ef4444; }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; background:var(--bg); color:var(--text); font-family:"Segoe UI","Microsoft YaHei",system-ui,sans-serif; line-height:1.6; }}
  .wrap {{ max-width:1180px; margin:0 auto; padding:28px 22px 48px; }}
  header {{ display:flex; align-items:baseline; gap:14px; flex-wrap:wrap; margin-bottom:6px; }}
  h1 {{ font-size:24px; margin:0; }}
  .badge {{ font-size:12px; padding:2px 10px; border:1px solid #f59e0b55; color:#fbbf24; border-radius:999px; background:#f59e0b12; }}
  .sub {{ color:var(--muted); font-size:13px; margin-bottom:22px; }}
  .kpis {{ display:grid; grid-template-columns:repeat(4,1fr); gap:12px; margin-bottom:18px; }}
  .card {{ background:var(--panel); border:1px solid var(--line); border-radius:12px; padding:14px 16px; }}
  .card .label {{ color:var(--muted); font-size:12px; }}
  .card .value {{ font-size:22px; font-weight:600; margin-top:2px; }}
  .up {{ color:var(--ok); }} .down {{ color:var(--bad); }}
  .grid {{ display:grid; grid-template-columns:2fr 1fr; gap:14px; margin-bottom:14px; }}
  .panel-title {{ font-size:14px; color:var(--muted); margin:0 0 8px; font-weight:500; }}
  svg {{ width:100%; height:auto; display:block; }}
  .list .row {{ display:flex; justify-content:space-between; gap:12px; font-size:14px; padding:7px 0; border-bottom:1px dashed #1b2438; }}
  .list .row:last-child {{ border-bottom:none; }}
  .muted {{ color:var(--muted); }}
  .ok {{ color:var(--ok); }} .warn {{ color:var(--warn); }} .bad {{ color:var(--bad); }}
  .foot {{ color:var(--muted); font-size:12px; margin-top:18px; }}
  @media (max-width:820px) {{ .kpis {{ grid-template-columns:repeat(2,1fr); }} .grid {{ grid-template-columns:1fr; }} }}
</style>
</head>
<body>
<div class="wrap">
  <header>
    <h1>GFMS 全球金融市场模拟器</h1>
    <span class="badge">模拟世界 · 非投资建议</span>
  </header>
  <div class="sub">四市场无头世界真实运行 · 主种子 {SEED} · {DAYS} 个交易日 · 生成于 {generated}</div>

  <div class="kpis">
    <div class="card"><div class="label">市场 / 代理</div><div class="value">4 <span style="font-size:13px;color:#94a3b8">个市场</span></div></div>
    <div class="card"><div class="label">中国指数（首日=1000）</div><div class="value {'up' if change_bp >= 0 else 'down'}">{last_index} <span style="font-size:13px;color:#94a3b8">{change_bp:+d}</span></div></div>
    <div class="card"><div class="label">四市场成交</div><div class="value">{total_trades:,} <span style="font-size:13px;color:#94a3b8">笔 · {total_volume:,} 单位</span></div></div>
    <div class="card"><div class="label">中国市场费用与税</div><div class="value">{total_fees / 100:,.0f} <span style="font-size:13px;color:#94a3b8">元</span></div></div>
  </div>

  <div class="grid">
    <div class="card">
      <p class="panel-title">四市场归一化指数（各自首日 = 1000）</p>
      {multi_chart(series)}
    </div>
    <div class="card list">
      <p class="panel-title">阶段与门禁</p>
      <div class="row"><span>阶段零 · 地基与骨架</span><span class="ok">完成</span></div>
      <div class="row"><span>阶段一 · 交易内核与日历</span><span class="ok">门禁已过</span></div>
      <div class="row"><span>阶段二 · 代理与典型事实</span><span class="warn">三项接受带通过</span></div>
      <div class="row"><span>阶段三 · 事件与披露</span><span class="warn">首片</span></div>
      <div class="row"><span>阶段五 · 多市场与跨市场</span><span class="warn">首片</span></div>
      <div class="row"><span>A2 撮合差分</span><span class="{phase0_class}">{phase0_state}</span></div>
      <div class="row"><span>A1 / A5 / A6 阶段一门禁</span><span class="{phase1_class}">{phase1_state}</span></div>
    </div>
  </div>

  <div class="grid">
    <div class="card">
      <p class="panel-title">同一市场三只股票（归一指数，共享现金池）</p>
      {multi_chart(stock_series, 860, 260, {"AAA": "#4cc9f0", "BBB": "#f59e0b", "CCC": "#a78bfa"})}
    </div>
    <div class="card list">
      <p class="panel-title">账本自检（每个市场每日收盘执行）</p>
      <div class="row"><span>人民币记账单元余额总和</span><span class="ok">{worlds['CN'].currency_total()}</span></div>
      <div class="row"><span>证券记账单元余额总和</span><span class="ok">{worlds['CN'].security_total()}</span></div>
      <div class="row"><span>中国市场最新价</span><span>{primary.book.last_price() or '-'} 分</span></div>
      <div class="row"><span>中国市场事件条数</span><span>{len(primary.news)}</span></div>
      <div class="row"><span>多股票数量</span><span>{len(stock_series)} 只</span></div>
      <div class="row"><span>政策利率</span><span>{primary.macro.state.policy_rate_bps / 100:.2f}%</span></div>
      <div class="row"><span>债券收益率 / 价格（模型价）</span><span>{primary.bond.yield_bps / 100:.2f}% / {primary.bond.price()}</span></div>
    </div>
    <div class="card list">
      <p class="panel-title">最近事件披露（跨市场汇总）</p>
      {news_rows}
    </div>
  </div>

  <div class="card" style="margin-bottom:14px">
    <p class="panel-title">模型局限（模拟世界）</p>
    <div class="muted" style="font-size:12px;line-height:1.8">{''.join('· ' + item + '<br>' for item in LIMITATIONS)}</div>
  </div>

  <div class="foot">
    本页由 scripts/build_preview.py 生成，数据来自本机真实运行；刷新方式：双击桌面「GFMS 预览」快捷方式。
    交易终端：双击「GFMS 交易终端」。
  </div>
</div>
</body>
</html>"""

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(page, encoding="utf-8")
    print(f"预览已生成：{OUT}")
    print(f"四市场成交 {total_trades} 笔，指数 {last_index}，事件 {sum(len(w.news) for w in worlds.values())} 条")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
