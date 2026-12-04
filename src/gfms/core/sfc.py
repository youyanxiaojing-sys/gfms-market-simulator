"""存量—流量一致（SFC-lite）的六部门账簿。

任务书 5.2：家庭、非金融企业、银行、政府、央行、国外六个部门各有资产负债表，
每笔流量既有来源又有去向，部门资产负债表加总必须平衡。

实现约定：每个部门记录资产与负债（都为正数），每类金融工具在全经济体范围内
「持有方的资产总额 = 发行方的负债总额」。所有金额是整数最小单位。
"""

from __future__ import annotations

from dataclasses import dataclass, field

SECTORS = ("households", "firms", "banks", "government", "central_bank", "foreign")
SECTOR_LABELS = {
    "households": "家庭",
    "firms": "非金融企业",
    "banks": "银行",
    "government": "政府",
    "central_bank": "央行",
    "foreign": "国外",
}
INSTRUMENTS = ("deposits", "loans", "bonds", "reserves", "equity")


@dataclass(slots=True)
class BalanceSheet:
    assets: dict[str, int] = field(default_factory=lambda: {name: 0 for name in INSTRUMENTS})
    liabilities: dict[str, int] = field(default_factory=lambda: {name: 0 for name in INSTRUMENTS})

    def net_worth(self) -> int:
        return sum(self.assets.values()) - sum(self.liabilities.values())


@dataclass(slots=True)
class SfcEconomy:
    sheets: dict[str, BalanceSheet] = field(
        default_factory=lambda: {name: BalanceSheet() for name in SECTORS}
    )
    flows: dict[tuple[str, str], int] = field(default_factory=dict)
    money_created: int = 0
    money_destroyed: int = 0

    # ---------- 记账原语 ----------

    def _book(self, sector: str, instrument: str, side: str, amount: int) -> None:
        """记账：金额可正可负，但余额不允许为负，防止账面出现无解释的窟窿。"""
        if amount == 0:
            raise ValueError("记账金额不能为零")
        sheet = self.sheets[sector]
        bucket = sheet.assets if side == "asset" else sheet.liabilities
        updated = bucket[instrument] + amount
        if updated < 0:
            raise ValueError(f"{sector} 的 {instrument} 余额会变成负数")
        bucket[instrument] = updated

    def lend(self, bank: str, borrower: str, amount: int) -> None:
        """银行放贷同时创造贷款与存款：资产与负债一起长出来。"""
        if amount <= 0:
            return
        self._book(bank, "loans", "asset", amount)
        self._book(borrower, "loans", "liability", amount)
        self._book(borrower, "deposits", "asset", amount)
        self._book(bank, "deposits", "liability", amount)
        self.money_created += amount
        self._flow(bank, borrower, amount)

    def repay(self, bank: str, borrower: str, amount: int) -> int:
        """还款销毁贷款与存款，最多还到没有负债为止。"""
        owed = self.sheets[borrower].liabilities["loans"]
        amount = max(0, min(amount, owed))
        if amount == 0:
            return 0
        self._book(bank, "loans", "asset", -amount)
        self._book(borrower, "loans", "liability", -amount)
        self._book(borrower, "deposits", "asset", -amount)
        self._book(bank, "deposits", "liability", -amount)
        self.money_destroyed += amount
        self._flow(borrower, bank, amount)
        return amount

    def pay(self, payer: str, payee: str, amount: int, instrument: str = "deposits") -> int:
        """部门间支付：付款方存款减少，收款方存款增加，不创造货币。"""
        if amount <= 0:
            return 0
        available = self.sheets[payer].assets[instrument]
        amount = min(amount, available)
        if amount == 0:
            return 0
        self._book(payer, instrument, "asset", -amount)
        self._book(payee, instrument, "asset", amount)
        self._flow(payer, payee, amount)
        return amount

    def issue_bonds(self, issuer: str, holder: str, amount: int) -> None:
        if amount <= 0:
            return
        self._book(holder, "bonds", "asset", amount)
        self._book(issuer, "bonds", "liability", amount)
        self._book(issuer, "deposits", "asset", amount)
        self._book(holder, "deposits", "liability", amount)
        self._flow(holder, issuer, amount)

    def initialise(self, scale: int = 1_000_000_000) -> None:
        """创世：给各部门一笔初始存款与对央行的债权，账面自洽。"""
        if self.sheets["households"].assets["deposits"]:
            return
        self._book("households", "deposits", "asset", scale * 3)
        self._book("firms", "deposits", "asset", scale)
        self._book("government", "deposits", "asset", scale)
        self._book("foreign", "deposits", "asset", scale)
        self._book("banks", "deposits", "liability", scale * 6)
        self._book("banks", "reserves", "asset", scale)
        self._book("central_bank", "reserves", "liability", scale)
        self._book("banks", "bonds", "asset", scale)
        self._book("government", "bonds", "liability", scale)

    def _flow(self, payer: str, payee: str, amount: int) -> None:
        key = (payer, payee)
        self.flows[key] = self.flows.get(key, 0) + amount

    # ---------- 校验与分析 ----------

    def check(self) -> list[str]:
        """两类检查：每个工具在全经济体平衡；部门资产减负债之和为零。"""
        problems: list[str] = []
        for instrument in INSTRUMENTS:
            held = sum(sheet.assets[instrument] for sheet in self.sheets.values())
            issued = sum(sheet.liabilities[instrument] for sheet in self.sheets.values())
            if held != issued:
                problems.append(f"{instrument} 不平衡：持有 {held} 发行 {issued}")
        total_assets = sum(sheet.assets[instrument] for sheet in self.sheets.values()
                           for instrument in INSTRUMENTS)
        total_liabilities = sum(sheet.liabilities[instrument] for sheet in self.sheets.values()
                                for instrument in INSTRUMENTS)
        if total_assets != total_liabilities:
            problems.append(f"部门合计不平衡：资产 {total_assets} 负债 {total_liabilities}")
        return problems

    def flow_matrix(self) -> list[dict[str, int | str]]:
        return [
            {"from": payer, "to": payee, "amount": amount}
            for (payer, payee), amount in sorted(self.flows.items())
        ]

    def summary(self) -> dict[str, object]:
        return {
            "sectors": [
                {
                    "sector": name,
                    "label": SECTOR_LABELS[name],
                    "assets": dict(self.sheets[name].assets),
                    "liabilities": dict(self.sheets[name].liabilities),
                    "net_worth": self.sheets[name].net_worth(),
                }
                for name in SECTORS
            ],
            "money_created": self.money_created,
            "money_destroyed": self.money_destroyed,
            "flows": self.flow_matrix(),
            "problems": self.check(),
        }
