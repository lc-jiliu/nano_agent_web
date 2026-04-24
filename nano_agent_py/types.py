from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, TypedDict, Union

MicroUSDC = int
ModelTier = Literal["nano", "small", "large"]
DecisionReason = Literal[
    "within_budget",
    "downgraded_tier",
    "skipped_low_value",
    "skipped_over_budget",
    "forced_fallback",
]


def USDC(dollars: float) -> MicroUSDC:
    return round(dollars * 1_000_000)


def fmt_usdc(u: MicroUSDC) -> str:
    return f"${u / 1_000_000:.6f}"


@dataclass(frozen=True)
class ToolSpec:
    id: str
    description: str
    price: MicroUSDC
    endpoint: str | None = None


@dataclass(frozen=True)
class PaymentQuote:
    service_id: str
    price: MicroUSDC
    pay_to: str
    nonce: str
    currency: Literal["USDC"]
    chain: Literal["arc-testnet", "arc-mainnet", "mock"]
    expires_at: int


@dataclass(frozen=True)
class PaymentProof:
    service_id: str
    nonce: str
    amount: MicroUSDC
    tx_hash: str
    payer: str
    pay_to: str
    signature: str
    settled_at: int
    settlement_mode: str = "demo"


@dataclass(frozen=True)
class Decision:
    action: str
    price: MicroUSDC
    go: bool
    reason: DecisionReason
    remaining_before: MicroUSDC
    per_step_budget: MicroUSDC
    notes: str | None = None


class TaskStartEvent(TypedDict):
    kind: Literal["task_start"]
    task: str
    budget: MicroUSDC
    ts: int


class DecisionEvent(TypedDict):
    kind: Literal["decision"]
    decision: dict
    ts: int


class PaymentEvent(TypedDict):
    kind: Literal["payment"]
    service_id: str
    amount: MicroUSDC
    tx_hash: str
    remaining_after: MicroUSDC
    ts: int


class CreditEvent(TypedDict):
    kind: Literal["credit"]
    service_id: str
    amount: MicroUSDC
    tx_hash: str
    balance_after: MicroUSDC
    ts: int


class ActionResultEvent(TypedDict):
    kind: Literal["action_result"]
    action: str
    summary: str
    ts: int


class TaskEndEvent(TypedDict):
    kind: Literal["task_end"]
    answer: str
    spent: MicroUSDC
    earned: MicroUSDC
    net: MicroUSDC
    steps: int
    ts: int


TraceEvent = Union[TaskStartEvent, DecisionEvent, PaymentEvent, CreditEvent, ActionResultEvent, TaskEndEvent]
