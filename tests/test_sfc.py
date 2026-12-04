from gfms.core.sfc import SECTORS, SfcEconomy


def test_initial_balance_sheet_balances() -> None:
    economy = SfcEconomy()
    economy.initialise()
    assert economy.check() == []


def test_lending_creates_money_and_repayment_destroys_it() -> None:
    economy = SfcEconomy()
    economy.initialise()
    before = economy.money_created - economy.money_destroyed
    economy.lend("banks", "firms", 5_000)
    assert economy.check() == []
    assert economy.money_created - economy.money_destroyed == before + 5_000
    economy.repay("banks", "firms", 2_000)
    assert economy.check() == []
    assert economy.money_created - economy.money_destroyed == before + 3_000


def test_payment_moves_deposits_without_creating_money() -> None:
    economy = SfcEconomy()
    economy.initialise()
    created = economy.money_created - economy.money_destroyed
    moved = economy.pay("firms", "households", 400)
    assert moved == 400
    assert economy.money_created - economy.money_destroyed == created
    assert economy.check() == []


def test_flow_matrix_records_both_sides() -> None:
    economy = SfcEconomy()
    economy.initialise()
    economy.lend("banks", "firms", 100)
    economy.pay("firms", "households", 50)
    matrix = economy.flow_matrix()
    pairs = {(item["from"], item["to"]) for item in matrix}
    assert ("banks", "firms") in pairs and ("firms", "households") in pairs
    assert {item["sector"] for item in economy.summary()["sectors"]} == set(SECTORS)


def test_over_repayment_is_clamped() -> None:
    economy = SfcEconomy()
    economy.initialise()
    economy.lend("banks", "firms", 100)
    assert economy.repay("banks", "firms", 500) == 100
    assert economy.sheets["firms"].liabilities["loans"] == 0
    assert economy.check() == []


def test_world_runs_sfc_without_imbalance_for_two_months() -> None:
    from datetime import date

    from gfms.core import ruleset as rs
    from gfms.core.calendar import TradingCalendar
    from gfms.lab.market import MarketWorld

    calendar = TradingCalendar("Asia/Shanghai", rs.CN.sessions, frozenset(), frozenset({2026}))
    world = MarketWorld(22, ruleset=rs.CN, calendar=calendar, start_date=date(2026, 3, 2),
                        agent_count=4, extra_lev=0, extra_alloc=0)
    world.run_days(60)
    assert world.sfc.check() == []
    assert world.sfc.money_created > 0
    pairs = {(payer, payee) for payer, payee in world.sfc.flows}
    assert ("firms", "households") in pairs
    assert ("households", "firms") in pairs
