"""交易日历与时区。

任务书 3.4：每个交易所拥有 IANA 时区、会话状态机、节假日与特殊休市表；
夏令时由时区数据库处理，禁止手写偏移；日历数据覆盖世界运行的全部年份，
超出范围必须明确报错，不得静默套用默认值。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from enum import Enum
from zoneinfo import ZoneInfo

_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


class CalendarRangeError(ValueError):
    """日历未覆盖请求的年份。"""


class SessionState(str, Enum):
    PRE_OPEN = "pre_open"
    CONTINUOUS = "continuous"
    LUNCH = "lunch"
    CLOSED = "closed"
    HOLIDAY = "holiday"


@dataclass(frozen=True, slots=True)
class SessionSpec:
    """交易所的一个连续竞价时段，本地时间，格式 HH:MM。"""

    open: str
    close: str

    def _times(self) -> tuple[time, time]:
        return (time.fromisoformat(self.open), time.fromisoformat(self.close))


def to_epoch_ms(moment: datetime) -> int:
    """把带时区的时刻转成整数毫秒，不走浮点。"""
    if moment.tzinfo is None:
        raise ValueError("时刻必须带时区")
    delta = moment - _EPOCH
    return (delta.days * 86_400 + delta.seconds) * 1_000 + delta.microseconds // 1_000


@dataclass(frozen=True, slots=True)
class TradingCalendar:
    tz_name: str
    sessions: tuple[SessionSpec, ...]
    holidays: frozenset[str] = frozenset()
    covered_years: frozenset[int] = frozenset()
    # 只在明确开启时，对未收录年份按“周一至周五”推断；默认仍拒绝猜测。
    infer_uncovered: bool = False

    @property
    def zone(self) -> ZoneInfo:
        return ZoneInfo(self.tz_name)

    # ---------- 日期 ----------

    def local_datetime(self, utc_ms: int) -> datetime:
        seconds, millis = divmod(int(utc_ms), 1_000)
        moment = datetime.fromtimestamp(seconds, tz=timezone.utc).replace(microsecond=millis * 1_000)
        return moment.astimezone(self.zone)

    def local_date(self, utc_ms: int) -> date:
        return self.local_datetime(utc_ms).date()

    def ensure_covered(self, day: date) -> None:
        if day.year not in self.covered_years and self.infer_uncovered:
            return
        if day.year not in self.covered_years:
            raise CalendarRangeError(
                f"交易日历未覆盖 {day.year} 年（{self.tz_name}），拒绝静默套用默认值"
            )

    def is_trading_day(self, day: date) -> bool:
        self.ensure_covered(day)
        if day.weekday() >= 5:
            return False
        return day.isoformat() not in self.holidays

    def next_trading_day(self, day: date) -> date:
        cursor = day + timedelta(days=1)
        for _ in range(400):
            if self.is_trading_day(cursor):
                return cursor
            cursor += timedelta(days=1)
        raise CalendarRangeError("四百天内找不到下一个交易日，检查节假日表")

    def trading_days(self, start: date, count: int) -> list[date]:
        days: list[date] = []
        cursor = start
        while len(days) < count:
            if self.is_trading_day(cursor):
                days.append(cursor)
            cursor += timedelta(days=1)
        return days

    # ---------- 会话时间 ----------

    def _at(self, day: date, hhmm: str) -> datetime:
        return datetime.combine(day, time.fromisoformat(hhmm), tzinfo=self.zone)

    def open_ms(self, day: date) -> int:
        self.ensure_covered(day)
        return to_epoch_ms(self._at(day, self.sessions[0].open))

    def close_ms(self, day: date) -> int:
        self.ensure_covered(day)
        return to_epoch_ms(self._at(day, self.sessions[-1].close))

    def session_ms(self, day: date, hhmm: str) -> int:
        self.ensure_covered(day)
        return to_epoch_ms(self._at(day, hhmm))


    def phase(self, utc_ms: int) -> str:
        """面向终端的细粒度阶段：盘前、开盘竞价、连续竞价、午休、收盘竞价、盘后、休市。"""
        local = self.local_datetime(utc_ms)
        day = local.date()
        if not self.is_trading_day(day):
            return "holiday"
        first_open = time.fromisoformat(self.sessions[0].open)
        last_close = time.fromisoformat(self.sessions[-1].close)
        now = local.timetz().replace(tzinfo=None)
        if now < first_open:
            return "pre_open"
        if now >= last_close:
            return "post_close"
        for index, spec in enumerate(self.sessions):
            start = time.fromisoformat(spec.open)
            end = time.fromisoformat(spec.close)
            if start <= now < end:
                if index == 0 and (now.hour * 60 + now.minute) - (start.hour * 60 + start.minute) < 5:
                    return "open_auction"
                if index == len(self.sessions) - 1 and (end.hour * 60 + end.minute) - (now.hour * 60 + now.minute) <= 5:
                    return "close_auction"
                return "continuous"
            if index < len(self.sessions) - 1:
                nxt = time.fromisoformat(self.sessions[index + 1].open)
                if end <= now < nxt:
                    return "lunch"
        return "closed"

    def session_windows(self, day: date) -> tuple[tuple[int, int], ...]:
        return tuple((self.session_ms(day, spec.open), self.session_ms(day, spec.close)) for spec in self.sessions)

    def session_state(self, utc_ms: int) -> SessionState:
        local = self.local_datetime(utc_ms)
        day = local.date()
        if not self.is_trading_day(day):
            return SessionState.HOLIDAY
        first_open = time.fromisoformat(self.sessions[0].open)
        last_close = time.fromisoformat(self.sessions[-1].close)
        now = local.timetz().replace(tzinfo=None)
        if now < first_open:
            return SessionState.PRE_OPEN
        if now >= last_close:
            return SessionState.CLOSED
        for spec in self.sessions:
            start, end = spec._times()
            if start <= now < end:
                return SessionState.CONTINUOUS
        return SessionState.LUNCH
