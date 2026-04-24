from __future__ import annotations

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

import asyncio
import base64
import hashlib
import json
import os
from collections import deque
from dataclasses import asdict
from time import time
from typing import Any

import uvicorn
from fastapi import FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse

from .identity import AgentIdentity
from .ledger import BudgetLedger
from .payments import gateway_from_env, new_nonce
from .types import PaymentProof, PaymentQuote, USDC, fmt_usdc

PORT = int(os.environ.get("PORT", "4402"))
TOOL_PAY_TO = "0xSERVER00000000000000000000000000000000"
PROVIDER_ID = "tool.server"
gateway = gateway_from_env("server", verifier=True)
app = FastAPI(title="nano-agent tool server")

research_gateway = gateway_from_env("agent.research")
research_ledger = BudgetLedger(0, owner="agent.research", address=research_gateway.payer())
research_identity = AgentIdentity(
    agent_id="agent.research",
    wallet=research_ledger.address,
    allowed_providers={PROVIDER_ID, "inference.provider"},
)
identities: dict[str, AgentIdentity] = {research_identity.agent_id: research_identity}
telemetry_events: deque[dict[str, Any]] = deque(maxlen=300)
service_events: deque[dict[str, Any]] = deque(maxlen=300)


@app.on_event("startup")
async def _startup_banner() -> None:
    gateway_name = os.environ.get("PAYMENT_GATEWAY", "mock")
    circle_mode = os.environ.get("CIRCLE_PAYMENT_MODE", "dry_run")
    settlement = "live" if os.environ.get("CIRCLE_LIVE_SETTLEMENT", "false").lower() in {"1", "true", "yes"} else "dry-run/onchain-ready"
    print(f"Payment gateway: {gateway_name} ({circle_mode} mode, {settlement})")
    print(f"Research wallet: {research_ledger.address}")


DASHBOARD_HTML = """
<!doctype html>
<html>
<head>
<meta charset='utf-8'/>
<title>nano-agent dashboard</title>
<style>
body { font-family: Arial, sans-serif; margin: 20px; background: #0b1020; color: #e8ecf2; }
.card { background: #121933; padding: 16px; border-radius: 12px; margin-bottom: 16px; }
pre { white-space: pre-wrap; font-size: 12px; }
.grid { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; }
.small { color: #9db2d1; }
</style>
</head>
<body>
<h1>nano-agent dashboard</h1>
<div class='grid'>
  <div class='card'><h3>Economy</h3><pre id='economy'></pre></div>
  <div class='card'><h3>Identities</h3><pre id='identities'></pre></div>
</div>
<div class='grid'>
  <div class='card'><h3>Transactions / Delegation</h3><pre id='services'></pre></div>
  <div class='card'><h3>Decision Reasons</h3><pre id='telemetry'></pre></div>
</div>
<script>
async function tick() {
  const r = await fetch('/dashboard/state');
  const data = await r.json();
  document.getElementById('economy').textContent = JSON.stringify(data.economy, null, 2);
  document.getElementById('identities').textContent = JSON.stringify(data.identities, null, 2);
  document.getElementById('services').textContent = JSON.stringify(data.service_events.slice(-20), null, 2);
  document.getElementById('telemetry').textContent = JSON.stringify(data.telemetry.slice(-20), null, 2);
}
setInterval(tick, 1000); tick();
</script>
</body>
</html>
"""


def _ms() -> int:
    return int(time() * 1000)


def _tx(seed: str) -> str:
    return "0x" + hashlib.sha256(f"{seed}:{time_ns()}".encode()).hexdigest()


def time_ns() -> int:
    return __import__("time").time_ns()


def _get_identity(agent_id: str, wallet: str | None = None) -> AgentIdentity:
    identity = identities.get(agent_id)
    if not identity:
        identity = AgentIdentity(agent_id=agent_id, wallet=wallet or agent_id, allowed_providers={PROVIDER_ID, "agent.research"})
        identities[agent_id] = identity
    elif wallet and identity.wallet != wallet:
        identity.wallet = wallet
    return identity


def _record_service_event(kind: str, **payload: Any) -> None:
    service_events.append({"kind": kind, "ts": _ms(), **payload})


def _settle_internal_spend(service_id: str, amount: int, pay_to: str) -> str:
    tx_hash = _tx(f"{service_id}:{amount}:{pay_to}")
    research_ledger.debit(service_id, amount, tx_hash)
    research_identity.note_success(amount_spent=amount)
    _record_service_event("subagent_spend", service_id=service_id, amount=amount, tx_hash=tx_hash)
    return tx_hash


async def _agent_research(query: dict[str, str], body: dict[str, Any] | None) -> dict[str, Any]:
    task = (body or {}).get("task", query.get("q", ""))
    focus = (body or {}).get("focus", "subtask")

    market_tx = _settle_internal_spend("data.market", USDC(0.0005), TOOL_PAY_TO)
    await asyncio.sleep(0.01)
    fact_tx = _settle_internal_spend("data.fact", USDC(0.0002), TOOL_PAY_TO)
    await asyncio.sleep(0.01)
    think_tx = _settle_internal_spend("llm.nano", USDC(0.0001), "0xINFERENCE00000000000000000000000000000000")

    return {
        "agent": "agent.research",
        "provider_wallet": research_ledger.address,
        "task": task,
        "focus": focus,
        "summary": f"Delegated agent researched '{focus}' for '{task}' using paid data + nano inference.",
        "sources": [
            {"tool": "data.market", "tx_hash": market_tx, "price": fmt_usdc(USDC(0.0005))},
            {"tool": "data.fact", "tx_hash": fact_tx, "price": fmt_usdc(USDC(0.0002))},
            {"tool": "llm.nano", "tx_hash": think_tx, "price": fmt_usdc(USDC(0.0001))},
        ],
        "economics": {
            "earned": fmt_usdc(research_ledger.earned()),
            "spent": fmt_usdc(research_ledger.spent()),
            "net": fmt_usdc(research_ledger.net()),
            "balance": fmt_usdc(research_ledger.remaining()),
        },
    }


ROUTES: dict[str, dict[str, Any]] = {
    "search": {
        "price": USDC(0.002),
        "description": "Web search, top-3 snippets",
        "pay_to": TOOL_PAY_TO,
        "provider_id": PROVIDER_ID,
        "rate_limit_rpm": 2000,
        "handler": lambda q, body: {
            "query": q.get("q", ""),
            "results": [
                {"title": "Arc stablecoin-native L1 overview", "url": "https://arc.network"},
                {"title": "Circle Nanopayments docs", "url": "https://developers.circle.com"},
                {"title": "x402 payment standard", "url": "https://x402.org"},
            ],
        },
    },
    "data.market": {
        "price": USDC(0.001),
        "description": "Real-time market snapshot (AIsa-style priced data)",
        "pay_to": TOOL_PAY_TO,
        "provider_id": PROVIDER_ID,
        "rate_limit_rpm": 2000,
        "handler": lambda q, body: {"ts": _ms(), "symbol": "USDC/USD", "price": 1.0, "volume_24h": 5_812_440_000},
    },
    "data.fact": {
        "price": USDC(0.0005),
        "description": "Cheap fact-lookup endpoint",
        "pay_to": TOOL_PAY_TO,
        "provider_id": PROVIDER_ID,
        "rate_limit_rpm": 2000,
        "handler": lambda q, body: {"key": q.get("k", ""), "value": "deterministic-fact-stub"},
    },
    "code.run": {
        "price": USDC(0.0015),
        "description": "Sandboxed code execution (stub)",
        "pay_to": TOOL_PAY_TO,
        "provider_id": PROVIDER_ID,
        "rate_limit_rpm": 2000,
        "handler": lambda q, body: {"code": (body or {}).get("code", ""), "result": "ok", "stdout": ""},
    },
    "verify.claim": {
        "price": USDC(0.003),
        "description": "Independent fact verification",
        "pay_to": TOOL_PAY_TO,
        "provider_id": PROVIDER_ID,
        "rate_limit_rpm": 2000,
        "handler": lambda q, body: {"claim": (body or {}).get("claim", ""), "verdict": "supported", "confidence": 0.87},
    },
    "agent.research": {
        "price": USDC(0.0015),
        "description": "Delegate a subtask to another agent that earns revenue and pays its own inputs",
        "pay_to": research_ledger.address,
        "provider_id": research_identity.agent_id,
        "rate_limit_rpm": 2000,
        "handler": _agent_research,
    },
}


@app.get("/")
async def root() -> HTMLResponse:
    return HTMLResponse(DASHBOARD_HTML)


@app.get("/dashboard")
async def dashboard() -> HTMLResponse:
    return HTMLResponse(DASHBOARD_HTML)


@app.get("/dashboard/state")
async def dashboard_state() -> dict[str, Any]:
    return {
        "economy": await economy(),
        "identities": [ident.snapshot() for ident in identities.values()],
        "telemetry": list(telemetry_events),
        "service_events": list(service_events),
    }


@app.post("/telemetry/events")
async def telemetry_ingest(payload: dict[str, Any]) -> dict[str, Any]:
    telemetry_events.append({"ts": _ms(), **payload})
    return {"ok": True}


@app.get("/catalog")
async def catalog() -> dict[str, Any]:
    return {
        "currency": "USDC",
        "chain": os.environ.get("CHAIN", "mock"),
        "tools": [
            {
                "id": tool_id,
                "price": route["price"],
                "price_usdc": fmt_usdc(route["price"]),
                "description": route["description"],
                "pay_to": route["pay_to"],
                "provider_id": route["provider_id"],
            }
            for tool_id, route in ROUTES.items()
        ],
    }


@app.get("/economy")
async def economy() -> dict[str, Any]:
    return {
        "agents": [
            {
                "id": "agent.research",
                "wallet": research_ledger.address,
                "earned": research_ledger.earned(),
                "spent": research_ledger.spent(),
                "net": research_ledger.net(),
                "balance": research_ledger.remaining(),
                "tx_count": research_ledger.tx_count(),
                "reputation": round(research_identity.reputation, 2),
            }
        ]
    }


@app.get("/identities")
async def list_identities() -> dict[str, Any]:
    return {"agents": [ident.snapshot() for ident in identities.values()]}


@app.api_route("/tools/{tool_id}", methods=["GET", "POST"])
async def tools(tool_id: str, request: Request, x_payment: str | None = Header(default=None), x_agent_id: str | None = Header(default=None), x_agent_wallet: str | None = Header(default=None)) -> Response:
    route = ROUTES.get(tool_id)
    if not route:
        raise HTTPException(status_code=404, detail={"error": "unknown_tool"})

    body = None
    if request.method == "POST":
        try:
            body = await request.json()
        except Exception:
            body = None

    caller = _get_identity(x_agent_id or "anonymous", x_agent_wallet)
    allowed, reason = caller.can_call(route["provider_id"], route["rate_limit_rpm"])
    if not allowed:
        caller.note_failure()
        raise HTTPException(status_code=429 if reason == "rate_limited" else 403, detail={"error": reason})
    caller.note_request()

    if not x_payment:
        return _quote_402(route["price"], tool_id, route["pay_to"])

    proof = _decode_proof(x_payment)
    if not proof:
        caller.note_failure()
        return _quote_402(route["price"], tool_id, route["pay_to"], reason="invalid_proof")
    ok = await gateway.verify(proof, route["price"])
    if not ok:
        caller.note_failure()
        return _quote_402(route["price"], tool_id, route["pay_to"], reason="rejected_proof")

    if tool_id.startswith("agent."):
        research_ledger.credit(tool_id, route["price"], proof.tx_hash)
        research_identity.note_success(amount_earned=route["price"])
        _record_service_event("delegation", caller=caller.agent_id, callee=tool_id, amount=route["price"], tx_hash=proof.tx_hash)
    else:
        _record_service_event("tool_payment", caller=caller.agent_id, service_id=tool_id, amount=route["price"], tx_hash=proof.tx_hash)

    handler = route["handler"]
    data = handler(dict(request.query_params), body)
    if asyncio.iscoroutine(data):
        data = await data
    caller.note_success(amount_spent=route["price"])

    return JSONResponse(
        content={
            "service_id": tool_id,
            "price_paid": route["price"],
            "tx_hash": proof.tx_hash,
            "data": data,
            "pay_to": route["pay_to"],
        },
        headers={"X-PAYMENT-TX": proof.tx_hash, "X-PAYMENT-SETTLED-AT": str(proof.settled_at)},
    )


def _quote_402(price: int, service_id: str, pay_to: str, reason: str = "payment_required") -> JSONResponse:
    quote = PaymentQuote(
        service_id=service_id,
        price=price,
        pay_to=pay_to,
        nonce=new_nonce(),
        currency="USDC",
        chain=os.environ.get("CHAIN", "mock"),
        expires_at=_ms() + 60_000,
    )
    return JSONResponse(
        status_code=402,
        content={"error": reason, "quote": asdict(quote)},
        headers={"WWW-Authenticate": f'x402 realm="{service_id}"'},
    )


def _decode_proof(header: str) -> PaymentProof | None:
    try:
        raw = base64.b64decode(header.encode()).decode()
        return PaymentProof(**json.loads(raw))
    except Exception:
        return None


def main() -> None:
    uvicorn.run("nano_agent_py.server:app", host="127.0.0.1", port=PORT, reload=False)


if __name__ == "__main__":
    main()
