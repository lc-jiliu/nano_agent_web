from __future__ import annotations

import os
import secrets
from dataclasses import dataclass
from time import time

from .identity import AgentIdentity
from .ledger import BudgetLedger
from .payments import PaymentGateway, new_nonce
from .tracer import Tracer
from .types import MicroUSDC, ModelTier, PaymentQuote, USDC

TIER_PRICE: dict[ModelTier, MicroUSDC] = {
    "nano": USDC(0.0002),
    "small": USDC(0.001),
    "large": USDC(0.008),
}

TIER_MODEL: dict[ModelTier, str] = {
    "nano": "claude-haiku-4-5-20251001",
    "small": "claude-sonnet-4-6",
    "large": "claude-opus-4-6",
}

INFERENCE_PROVIDER = "0xINFERENCE00000000000000000000000000000000"


@dataclass(frozen=True)
class LLMResult:
    text: str
    tier: ModelTier
    price: MicroUSDC
    tx_hash: str


class ModelRouter:
    def __init__(self, gateway: PaymentGateway, ledger: BudgetLedger, tracer: Tracer, identity: AgentIdentity):
        self.gateway = gateway
        self.ledger = ledger
        self.tracer = tracer
        self.identity = identity

    def price_of(self, tier: ModelTier) -> MicroUSDC:
        return TIER_PRICE[tier]

    async def call(self, tier: ModelTier, prompt: str) -> LLMResult:
        price = TIER_PRICE[tier]
        quote = PaymentQuote(
            service_id=f"llm.{tier}",
            price=price,
            pay_to=INFERENCE_PROVIDER,
            nonce=new_nonce(),
            currency="USDC",
            chain=os.environ.get("CHAIN", "mock"),
            expires_at=int(time() * 1000) + 60_000,
        )
        proof = await self.gateway.pay(quote)
        entry = self.ledger.debit(quote.service_id, price, proof.tx_hash)
        self.identity.note_success(amount_spent=price)
        self.tracer.log(
            {
                "kind": "payment",
                "service_id": quote.service_id,
                "amount": price,
                "tx_hash": proof.tx_hash,
                "remaining_after": entry.balance_after,
                "ts": int(time() * 1000),
            }
        )
        text = await self._infer(tier, prompt)
        return LLMResult(text=text, tier=tier, price=price, tx_hash=proof.tx_hash)

    async def _infer(self, tier: ModelTier, prompt: str) -> str:
        api_key = os.environ.get("ANTHROPIC_API_KEY")
        if api_key:
            try:
                import anthropic  # type: ignore

                client = anthropic.Anthropic(api_key=api_key)
                res = client.messages.create(
                    model=TIER_MODEL[tier],
                    max_tokens=800 if tier == "large" else 400 if tier == "small" else 150,
                    messages=[{"role": "user", "content": prompt}],
                )
                block = res.content[0] if res.content else None
                if block and getattr(block, "type", None) == "text":
                    return block.text
            except Exception:
                pass
        return _mock_infer(tier, prompt)


def _mock_infer(tier: ModelTier, prompt: str) -> str:
    h = _hash(prompt)
    if prompt.startswith("Polish:"):
        return f"[polish:{tier}] tightened phrasing of prior synthesis (hash={h[:8]})"
    if prompt.startswith("Synthesize"):
        body = {
            "large": "comprehensive synthesis drawing on gathered facts, searches, and verified claims; addresses each sub-question with supporting evidence",
            "small": "balanced summary of the main points with one supporting detail per claim",
            "nano": "short direct answer — only the headline points",
        }[tier]
        return f"[synth:{tier}] {body} (hash={h[:8]})"
    if prompt.startswith("Plan "):
        return f"[plan:{tier}] gather facts, run searches, verify key claims if budget allows"
    detail = {
        "large": "careful deliberation with multiple considerations",
        "small": "concise direct response",
        "nano": "nano-tier short answer",
    }[tier]
    return f"[{tier}] {detail} (hash={h[:8]})"


def _hash(s: str) -> str:
    h = 0
    for ch in s:
        h = (h * 31 + ord(ch)) & 0xFFFFFFFF
    return format(h, "08x") + secrets.token_hex(2)
