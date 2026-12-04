from gfms.content.validate import trial_run, validate_pack, validate_prototype
from gfms.core.events import EventPrototype
from gfms.lab.market import COMPANY_PROTOTYPES, EVENT_PROTOTYPES, EXTRA_PROTOTYPES, INDUSTRY_PROTOTYPES, REGION_PROTOTYPES


def test_builtin_pack_is_valid() -> None:
    assert validate_pack(EVENT_PROTOTYPES) == []


def test_scope_specific_packs_are_valid() -> None:
    assert validate_pack(INDUSTRY_PROTOTYPES) == []
    assert validate_pack(COMPANY_PROTOTYPES) == []
    assert validate_pack(REGION_PROTOTYPES) == []
    assert validate_pack(EXTRA_PROTOTYPES) == []


def test_invalid_prototype_is_reported() -> None:
    bad = EventPrototype("bad", "test", 9, 100, seasonal=(1, 2), duration_days=(3, 1),
                         effect_bps=(200, -200), text_key="missing")
    errors = validate_prototype(bad)
    assert any("等级" in item for item in errors)
    assert any("持续天数" in item for item in errors)
    assert any("效果区间" in item for item in errors)
    assert any("季节乘数" in item for item in errors)
    assert any("文本键" in item for item in errors)


def test_every_builtin_prototype_trial_runs() -> None:
    for prototype in EVENT_PROTOTYPES + EXTRA_PROTOTYPES:
        result = trial_run(prototype, days=10)
        assert result["runs"] is True
        assert result["currency_total"] == 0
        assert result["securities_total"] == 0
