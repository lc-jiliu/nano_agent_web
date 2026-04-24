from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

from .ledger import BudgetLedger
from .types import Decision, MicroUSDC, ModelTier, USDC

TOLERANCE = 1.75
RESERVATION_FOR_SYNTH = USDC(0.02)


@dataclass(frozen=True)
class PolicyContext:
    steps_taken: int
    steps_remaining_estimate: int
    phase: str
    model_tier_candidate: ModelTier | None = None


class LearnedPolicyState:
    def __init__(self, path: str | None = None):
        self.path = Path(path or os.environ.get("POLICY_STATE_PATH", "traces/policy_state.json"))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.values: dict[str, dict[str, float]] = self._load()

    def _load(self) -> dict[str, dict[str, float]]:
        if not self.path.exists():
            return {}
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            return {}

    def save(self) -> None:
        self.path.write_text(json.dumps(self.values, indent=2, sort_keys=True), encoding="utf-8")

    def multiplier(self, action: str, phase: str) -> float:
        row = self.values.get(f"{phase}:{action}")
        if not row or row.get("n", 0) < 3:
            return 1.0
        avg = row["reward"] / max(1.0, row["n"])
        return max(0.7, min(2.2, avg))

    def observe(self, action: str, phase: str, realized_value: float) -> None:
        key = f"{phase}:{action}"
        row = self.values.setdefault(key, {"reward": 0.0, "n": 0.0})
        row["reward"] += float(realized_value)
        row["n"] += 1.0
        self.save()


class PolicyRouter:
    def __init__(self, ledger: BudgetLedger, mode: str | None = None, learned_state: LearnedPolicyState | None = None):
        self.ledger = ledger
        self.mode = (mode or os.environ.get("POLICY_MODE", "heuristic")).lower()
        self.learned_state = learned_state or LearnedPolicyState()

    def evaluate(self, action: str, price: MicroUSDC, ctx: PolicyContext) -> Decision:
        remaining = self.ledger.remaining()
        steps_left = max(1, ctx.steps_remaining_estimate)
        per_step = remaining // steps_left
        reserves = ctx.phase in {"plan", "gather"}
        effective_budget = remaining - RESERVATION_FOR_SYNTH if reserves else remaining
        multiplier = self.learned_state.multiplier(action, ctx.phase) if self.mode == "learned" else 1.0

        base = dict(
            action=action,
            price=price,
            remaining_before=remaining,
            per_step_budget=per_step,
        )
        if price > effective_budget:
            return Decision(go=False, reason="skipped_over_budget", notes=f"mode={self.mode}", **base)
        if price <= int(per_step * TOLERANCE * multiplier):
            return Decision(go=True, reason="within_budget", notes=f"mode={self.mode}; multiplier={multiplier:.2f}", **base)
        return Decision(
            go=False,
            reason="skipped_low_value",
            notes=f"mode={self.mode}; price {price} > perStep×tol×m {int(per_step * TOLERANCE * multiplier)}",
            **base,
        )

    def observe(self, action: str, phase: str, realized_value: float) -> None:
        if self.mode == "learned":
            self.learned_state.observe(action, phase, realized_value)

    def pick_tier(self, phase: str) -> ModelTier:
        remaining = self.ledger.remaining()
        if phase == "synth":
            if remaining >= USDC(0.02):
                return "large"
            if remaining >= USDC(0.005):
                return "small"
            return "nano"
        if phase in {"plan", "polish"}:
            return "small" if remaining >= USDC(0.02) else "nano"
        return "nano"

    def downgrade(self, tier: ModelTier) -> ModelTier | None:
        if tier == "large":
            return "small"
        if tier == "small":
            return "nano"
        return None
