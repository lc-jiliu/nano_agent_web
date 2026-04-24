from __future__ import annotations

import base64
import json
import os
from dataclasses import asdict
from urllib.parse import urlencode

import httpx

from .identity import AgentIdentity
from .ledger import BudgetLedger
from .payments import PaymentGateway
from .tracer import Tracer
from .types import MicroUSDC, PaymentQuote, ToolSpec


class PricedCallResult(dict):
    data: object
    price: MicroUSDC
    tx_hash: str


class PricedClient:
    def __init__(
        self,
        base_url: str,
        gateway: PaymentGateway,
        ledger: BudgetLedger,
        tracer: Tracer,
        identity: AgentIdentity,
    ):
        self.base_url = base_url.rstrip("/")
        self.gateway = gateway
        self.ledger = ledger
        self.tracer = tracer
        self.identity = identity

    async def call(self, tool_id: str, body: object | None = None, query: dict[str, str] | None = None) -> PricedCallResult:
        spec = TOOL_CATALOG.get(tool_id)
        url = self._build_url(tool_id, query)
        headers = {
            "Content-Type": "application/json",
            "X-Agent-Id": self.identity.agent_id,
            "X-Agent-Wallet": self.identity.wallet,
        }

        # Real Circle Gateway / x402 provider path. If an external endpoint is
        # configured and live Gateway mode is enabled, delegate the whole HTTP
        # payment flow to the Node bridge / GatewayClient. The agent loop does
        # not change: it still calls PricedClient.call(tool_id).
        if spec and spec.endpoint and os.environ.get("CIRCLE_GATEWAY_LIVE", "false").lower() in {"1", "true", "yes"}:
            paid_resource = await self.gateway.pay_resource(
                service_id=tool_id,
                url=url,
                method="POST" if body is not None else "GET",
                body=body,
                expected_price=spec.price,
                pay_to=getattr(spec, "pay_to", None),
            )
            proof = paid_resource["proof"]
            amount = proof.amount or spec.price
            entry = self.ledger.debit(tool_id, amount, proof.tx_hash)
            self.identity.note_success(amount_spent=amount)
            self.tracer.log(
                {
                    "kind": "payment",
                    "service_id": tool_id,
                    "amount": amount,
                    "tx_hash": proof.tx_hash,
                    "remaining_after": entry.balance_after,
                    "settlement_mode": "circle_gateway_live",
                    "ts": __import__("time").time_ns() // 1_000_000,
                }
            )
            return PricedCallResult(data=paid_resource.get("data"), price=amount, tx_hash=proof.tx_hash)

        async with httpx.AsyncClient(timeout=30.0) as client:
            probe = await client.request("POST" if body is not None else "GET", url, headers=headers, json=body)
            if probe.status_code != 402:
                raise RuntimeError(f"Expected 402 Payment Required, got {probe.status_code}")
            quote = PaymentQuote(**probe.json()["quote"])
            proof = await self.gateway.pay(quote)
            encoded = base64.b64encode(json.dumps(asdict(proof)).encode()).decode()
            paid = await client.request(
                "POST" if body is not None else "GET",
                url,
                headers={**headers, "X-PAYMENT": encoded},
                json=body,
            )
            if paid.status_code >= 400:
                raise RuntimeError(f"Paid request failed: {paid.status_code} {paid.text}")
            payload = paid.json()
        entry = self.ledger.debit(payload["service_id"], quote.price, payload["tx_hash"])
        self.identity.note_success(amount_spent=quote.price)
        self.tracer.log(
            {
                "kind": "payment",
                "service_id": payload["service_id"],
                "amount": quote.price,
                "tx_hash": payload["tx_hash"],
                "remaining_after": entry.balance_after,
                "ts": __import__("time").time_ns() // 1_000_000,
            }
        )
        return PricedCallResult(data=payload["data"], price=quote.price, tx_hash=payload["tx_hash"])

    def _build_url(self, tool_id: str, query: dict[str, str] | None = None) -> str:
        spec = TOOL_CATALOG.get(tool_id)
        if spec and spec.endpoint:
            url = spec.endpoint
        else:
            url = f"{self.base_url}/tools/{tool_id}"
        if query:
            url += ("&" if "?" in url else "?") + urlencode(query)
        return url


def _load_external_specs() -> dict[str, ToolSpec]:
    raw = os.environ.get("EXTERNAL_TOOL_ENDPOINTS_JSON", "").strip()
    if not raw:
        return {}
    payload = json.loads(raw)
    out: dict[str, ToolSpec] = {}
    for tool_id, item in payload.items():
        out[tool_id] = ToolSpec(
            id=tool_id,
            description=item.get("description", f"External priced endpoint for {tool_id}"),
            price=int(item["price"]),
            endpoint=item["endpoint"],
        )
    return out


TOOL_CATALOG: dict[str, ToolSpec] = {
    "search": ToolSpec("search", "Web search with 3 snippets", 2_000),
    "data.market": ToolSpec("data.market", "Real-time market snapshot", 1_000),
    "data.fact": ToolSpec("data.fact", "Cheap fact lookup", 500),
    "code.run": ToolSpec("code.run", "Sandboxed code execution", 1_500),
    "verify.claim": ToolSpec("verify.claim", "Independent fact verification", 3_000),
    "agent.research": ToolSpec("agent.research", "Delegate a research subtask to another paid agent", 1_500),
}
TOOL_CATALOG.update(_load_external_specs())
