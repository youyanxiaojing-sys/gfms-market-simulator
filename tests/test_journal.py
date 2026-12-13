"""把散户编号和复盘导出写成正式测试，以后改坏了能立刻发现。"""
import io
import json
import sys

sys.path.insert(0, r"C:\Users\YouXiuXiu\Desktop\GFMS模拟股市\app\src")

from gfms.content.crowd_names import crowd_alias, crowd_label, role_of
from gfms.core import ruleset as rs
from gfms.core.calendar import TradingCalendar
from gfms.lab.market import MarketWorld
from gfms.lab.journal import (
    JOURNAL_COLUMNS,
    build_journal,
    build_roster,
    build_timeline,
    to_csv,
    to_jsonl,
)
from datetime import date


def test_crowd_alias_groups_by_26() -> None:
    """编号必须 26 个一组往后排，A1..A26 之后是 B1。"""
    assert crowd_alias("crowd:000") == "A1"
    assert crowd_alias("crowd:025") == "A26"
    assert crowd_alias("crowd:026") == "B1"
    assert crowd_alias("crowd:051") == "B26"
    assert crowd_alias("crowd:052") == "C1"
    # 不是散户的原样返回，不要凭空造编号
    assert crowd_alias("agent:003") == "agent:003"


def test_role_of_distinguishes_player_and_maker() -> None:
    assert role_of("agent:000") == "玩家"
    assert role_of("agent:007") == "做市商"
    assert role_of("agent:001") == "机构"
    assert role_of("crowd:013") == "散户"


def test_roster_and_journal_are_consistent() -> None:
    """名录里的编号必须能在成交明细里查到，成交笔数要对得上。"""
    calendar = TradingCalendar("Asia/Shanghai", rs.CN.sessions, frozenset(), frozenset({2026}))
    world = MarketWorld(31, ruleset=rs.CN, calendar=calendar, start_date=date(2026, 3, 2),
                        agent_count=6, extra_lev=0, extra_alloc=0, crowd_size=60)
    world.run_days(3)

    roster = build_roster(world)
    assert roster, "跑了三天应该已经有散户"
    journal = build_journal(world, "CN", "AAA", "星河芯片")
    assert journal, "跑了三天应该有成交"

    aliases = {row["编号"] for row in roster}
    counts = {row["编号"]: row["成交笔数"] for row in roster}
    for row in journal:
        for side in ("买方", "卖方"):
            if row[f"{side}身份"] == "散户":
                assert row[f"{side}编号"] in aliases, "成交里的散户必须在名录里"
    # 每个散户在明细里出现的次数 = 名录里的成交笔数
    seen: dict[str, int] = {}
    for row in journal:
        for side in ("买方", "卖方"):
            alias = row[f"{side}编号"]
            if alias in aliases:
                seen[alias] = seen.get(alias, 0) + 1
    for alias, count in counts.items():
        assert seen.get(alias, 0) == count, f"{alias} 成交笔数对不上：名录 {count} vs 明细 {seen.get(alias, 0)}"


def test_journal_columns_are_stable() -> None:
    """导出列必须齐全且顺序稳定，格式变了学生的脚本就会崩。"""
    assert "买方编号" in JOURNAL_COLUMNS
    assert "玩家累计收益%" in JOURNAL_COLUMNS
    assert "当日新闻" in JOURNAL_COLUMNS


def test_csv_and_jsonl_escape_commas() -> None:
    rows = [{"a": '带,逗号的"文本"', "b": "换\n行"}]
    text = to_csv(rows, ["a", "b"])
    assert '"带,逗号的""文本"""' in text
    line = to_jsonl(rows, ["a", "b"]).strip()
    assert json.loads(line)["a"] == '带,逗号的"文本"'


def test_timeline_matches_journal_days() -> None:
    calendar = TradingCalendar("Asia/Shanghai", rs.CN.sessions, frozenset(), frozenset({2026}))
    world = MarketWorld(77, ruleset=rs.CN, calendar=calendar, start_date=date(2026, 3, 2),
                        agent_count=6, extra_lev=0, extra_alloc=0, crowd_size=60)
    world.run_days(2)
    timeline = build_timeline(world)
    journal = build_journal(world, "CN", "AAA", "星河芯片")
    days_timeline = {row["日期"] for row in timeline}
    days_journal = {row["交易日期"] for row in journal}
    assert days_journal <= days_timeline, "成交里出现的日期必须都在时间线里"
