import pytest

from gfms.core.clock import Clock
from gfms.core.scheduler import Phase, Scheduler


def test_clock_only_moves_forward() -> None:
    clock = Clock(1_000)
    clock.advance_to(2_000)
    with pytest.raises(ValueError):
        clock.advance_to(1_500)


def test_clock_advance_by_is_monotonic() -> None:
    clock = Clock(0)
    clock.advance_by(500)
    assert clock.now_ms == 500
    with pytest.raises(ValueError):
        clock.advance_by(-1)


def test_scheduler_orders_by_time_then_phase_then_entity() -> None:
    scheduler = Scheduler()
    scheduler.schedule(10, Phase.SETTLE, "b", "settle")
    scheduler.schedule(5, Phase.AGENT, "z", "agent")
    scheduler.schedule(10, Phase.NEWS, "a", "news")
    scheduler.schedule(10, Phase.NEWS, "a", "news-again")

    popped = []
    while True:
        event = scheduler.pop_next()
        if event is None:
            break
        popped.append((event.time_ms, int(event.phase), event.entity_key, event.kind))

    assert popped == [
        (5, int(Phase.AGENT), "z", "agent"),
        (10, int(Phase.NEWS), "a", "news"),
        (10, int(Phase.NEWS), "a", "news-again"),
        (10, int(Phase.SETTLE), "b", "settle"),
    ]


def test_scheduler_respects_due_time() -> None:
    scheduler = Scheduler()
    scheduler.schedule(100, Phase.ORDER, "a", "x")
    assert scheduler.pop_due(99) is None
    assert scheduler.pop_due(100) is not None


def test_scheduler_cancel_removes_event() -> None:
    scheduler = Scheduler()
    event_id = scheduler.schedule(10, Phase.ORDER, "a", "x")
    assert scheduler.cancel(event_id)
    assert scheduler.pop_next() is None
