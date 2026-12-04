from datetime import date

from gfms.core import ruleset as rs
from gfms.core.calendar import TradingCalendar
from gfms.core.timecontrol import TimeController
from gfms.lab.market import MarketWorld


def make_world(seed: int) -> MarketWorld:
    calendar = TradingCalendar("Asia/Shanghai", rs.CN.sessions, frozenset(), frozenset({2026}))
    return MarketWorld(seed, ruleset=rs.CN, calendar=calendar, start_date=date(2026, 3, 2), agent_count=4)


def test_pause_speed_and_step_do_not_change_digests() -> None:
    baseline = make_world(seed=99).run_days(12)

    world = make_world(seed=99)
    controller = TimeController(world, world.trading_dates(12), speed=1)

    controller.step()
    controller.pause()
    assert controller.advance(3) == []
    assert controller.executed_days == 1

    controller.step()  # 暂停时单步仍然生效
    controller.resume()
    controller.set_speed(600)
    controller.advance(4)
    controller.jump_to(11)

    assert controller.finished
    assert controller.digests == baseline


def test_jump_forward_runs_every_intermediate_day() -> None:
    world = make_world(seed=5)
    controller = TimeController(world, world.trading_dates(10), speed=60)
    produced = controller.jump_to(4)
    assert len(produced) == 5
    assert controller.executed_days == 5
    assert world.chain.entries[-1][0] == 4


def test_invalid_speed_is_rejected() -> None:
    world = make_world(seed=5)
    controller = TimeController(world, world.trading_dates(2))
    try:
        controller.set_speed(0)
    except ValueError:
        pass
    else:
        raise AssertionError("速度为零应当被拒绝")
