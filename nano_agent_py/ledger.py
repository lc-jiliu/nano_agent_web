from __future__ import annotations

from dataclasses import dataclass
from time import time
from typing import Literal

from .types import MicroUSDC, fmt_usdc


@dataclass(frozen=True)
class LedgerEntry:
    ts: int
    direction: Literal["debit", "credit"]
    service_id: str
    amount: MicroUSDC
    tx_hash: str
    balance_after: MicroUSDC


class BudgetLedger:
    def __init__(self, starting_balance: MicroUSDC, owner: str | None = None, address: str | None = None):
        self._starting = starting_balance
        self._balance = starting_balance
        self._entries: list[LedgerEntry] = []
        self.owner = owner or "wallet"
        self.address = address or self.owner

    def starting_balance(self) -> MicroUSDC:
        return self._starting

    def remaining(self) -> MicroUSDC:
        return self._balance

    def spent(self) -> MicroUSDC:
        return sum(e.amount for e in self._entries if e.direction == "debit")

    def earned(self) -> MicroUSDC:
        return sum(e.amount for e in self._entries if e.direction == "credit")

    def net(self) -> MicroUSDC:
        return self.earned() - self.spent()

    def tx_count(self) -> int:
        return len(self._entries)

    def can_afford(self, amount: MicroUSDC) -> bool:
        return self._balance >= amount

    def debit(self, service_id: str, amount: MicroUSDC, tx_hash: str) -> LedgerEntry:
        if amount > self._balance:
            raise ValueError(
                f"Insufficient balance: need {fmt_usdc(amount)}, have {fmt_usdc(self._balance)}"
            )
        self._balance -= amount
        entry = LedgerEntry(
            ts=int(time() * 1000),
            direction="debit",
            service_id=service_id,
            amount=amount,
            tx_hash=tx_hash,
            balance_after=self._balance,
        )
        self._entries.append(entry)
        return entry

    def credit(self, service_id: str, amount: MicroUSDC, tx_hash: str) -> LedgerEntry:
        self._balance += amount
        entry = LedgerEntry(
            ts=int(time() * 1000),
            direction="credit",
            service_id=service_id,
            amount=amount,
            tx_hash=tx_hash,
            balance_after=self._balance,
        )
        self._entries.append(entry)
        return entry

    def history(self) -> tuple[LedgerEntry, ...]:
        return tuple(self._entries)
