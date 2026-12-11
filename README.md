# Agent Economy

A budget-aware AI agent that thinks, acts, **earns**, and **spends** — dynamically adjusting reasoning depth, model tier, tool usage, and agent delegation against a USDC-like wallet.  It is the first step towards an economic model where autonomous AI agents act on behalf of people, businesses, or other agents—discovering services, negotiating or executing agreements, and spending or receiving money within set budgets and permissions. They run multi-step workflows and transact directly with one another at machine speed with strong guardrails.

The project is built around the **Nano Payments on Arc / Circle Gateway Nanopayments** story: every useful action can be represented as a priced service call. Local runs use a deterministic payment simulator; configured external x402 providers can be paid through Circle Gateway using the Node bridge.

---

## What this demonstrates

Most agents treat cost as an afterthought. This agent treats cost as a control surface.

At each step, the agent decides:

1. **How much to reason** — nano / small / large model tier.
2. **What to buy** — data, verification, or another agent.
3. **Whether the value justifies the spend** — proceed, downgrade, or skip.

```text
per_step_budget = remaining / steps_left_estimate
go if price <= per_step_budget * tolerance
otherwise: downgrade → retry → skip
```

The demo also includes a small **agent economy**:

```text
Main Agent
   ├─ pays → agent.research
   │           ├─ earns revenue
   │           ├─ pays → data.market
   │           ├─ pays → data.fact
   │           └─ pays → llm.nano
   │
   └─ earns → task.reward
```

---

## Architecture

```text
┌─────────────────────────────────────────────────────────────┐
│  Orchestrator  (plan → gather → verify → synth → polish)    │
└─────────────────────────────────────────────────────────────┘
        │                          │                    │
        ▼                          ▼                    ▼
┌──────────────┐        ┌────────────────────┐   ┌──────────────┐
│ PolicyRouter │        │ PaymentGateway     │   │ Tracer       │
│ tier + spend │◄──────►│ Mock / Circle      │──►│ JSONL +      │
│ + fallback   │        │ Gateway bridge     │   │ dashboard    │
└──────────────┘        └────────────────────┘   └──────────────┘
        │                          │
        ▼                          ▼
┌──────────────┐        ┌────────────────────┐
│ ModelRouter  │        │ PricedClient       │
│ nano / small │        │ 402 → pay → retry  │
│ / large tier │        │ or GatewayClient   │
└──────────────┘        └────────────────────┘
                                   │
                                   ▼
                         ┌────────────────────┐
                         │  Tool Server       │
                         │  + Agent Endpoints │
                         └─────────┬──────────┘
                                   │
                ┌──────────────────┴──────────────────┐
                ▼                                     ▼
      ┌────────────────────┐              ┌────────────────────┐
      │ data.market / fact │              │ agent.research     │
      │ priced tools       │              │ (sub-agent)        │
      └─────────┬──────────┘              └─────────┬──────────┘
                │                                     │
                ▼                                     ▼
        ┌──────────────┐                     ┌────────────────────┐
        │ External     │                     │ Sub-agent Ledger   │
        │ x402 provider│                     │ earns + spends     │
        └──────────────┘                     └─────────┬──────────┘
                                                      │
                                                      ▼
                                             ┌────────────────────┐
                                             │ Internal Spend     │
                                             │ data + LLM calls   │
                                             └────────────────────┘
```

---

## End-to-end request path

### Local demo path

```text
orchestrator.py
  decides to use a service
      ↓
tools.py / PricedClient
      ↓
server.py returns 402 quote
      ↓
PaymentGateway.pay()
      ↓
retry with X-PAYMENT proof
      ↓
server verifies proof
      ↓
ledger debited / credited
      ↓
trace + dashboard updated
```

### Live Circle Gateway external provider path

```text
orchestrator.py
  calls same PricedClient.call(tool_id)
      ↓
TOOL_CATALOG resolves tool_id to external x402 URL
      ↓
CircleNanopaymentsGateway.pay_resource()
      ↓
scripts/circle_gateway_bridge.mjs
      ↓
@circle-fin/x402-batching GatewayClient.pay(url)
      ↓
GatewayClient performs:
  request → 402 → EIP-3009/Gateway signature → retry with PAYMENT-SIGNATURE
      ↓
external provider returns paid data
      ↓
Python ledger records payment and dashboard shows live Gateway settlement reference
```

This keeps the agent loop unchanged. Switching a tool from local mock to real x402 provider is configuration-only.

---

## Current implementation status

| Capability | Status |
|---|---|
| Budget-aware reasoning / spend policy | Implemented |
| Local 402 → pay → retry demo server | Implemented |
| Agent earns task.reward | Implemented |
| Agent-to-agent payment loop | Implemented locally |
| Separate main/sub-agent wallets | Implemented |
| Trace UI dashboard | Implemented |
| Identity + reputation | Implemented locally |
| Learned policy hook | Implemented |
| External x402 provider configuration | Implemented |
| Circle Gateway live buyer path | Implemented through Node bridge for external resources |
| Circle Gateway seller middleware inside Python local server | Not implemented; local server uses demo protocol |

Important distinction: Circle Gateway live settlement is used for **real external x402-compatible endpoints** through `GatewayClient.pay(url)`. The local FastAPI demo server remains a deterministic demo provider unless you replace it with a Circle Gateway seller endpoint or point tools to an external provider.

---

## Quickstart: local runnable demo

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

Terminal 1:

```bash
python -m nano_agent_py.server
```

Terminal 2:

```bash
python -m nano_agent_py.demo --budget 0.25
```

Dashboard:

```text
http://127.0.0.1:4402/dashboard
```

Economy endpoints:

```bash
curl http://127.0.0.1:4402/economy
curl http://127.0.0.1:4402/identities
```

---

## Circle Gateway live external-provider setup

Install Node dependencies:

```bash
npm install
```

Set `.env`:

```env
PAYMENT_GATEWAY=circle
CIRCLE_PAYMENT_MODE=gateway_bridge
CIRCLE_GATEWAY_BRIDGE_CMD="node scripts/circle_gateway_bridge.mjs"

# Enable only when you have a real x402-compatible external endpoint.
CIRCLE_GATEWAY_LIVE=true

# GatewayClient signing key. Do not commit.
PRIVATE_KEY=0x...

ARC_NETWORK=arcTestnet
ARC_CHAIN_ID=5042002
ARC_RPC_URL=https://rpc.testnet.arc.network
ARC_USDC_ADDRESS=0x3600000000000000000000000000000000000000

CIRCLE_WALLET_ADDRESS=0x...
AGENT_RESEARCH_WALLET_ADDRESS=0x...

EXTERNAL_TOOL_ENDPOINTS_JSON={"data.market":{"price":1000,"endpoint":"https://provider.example/premium-data","description":"real x402 market data"}}
```

Then run the same Python demo. The agent loop still calls `data.market`; the client pays the configured external x402 resource through the Circle Gateway bridge.

Optional safety flags:

```env
CIRCLE_GATEWAY_CHECK_SUPPORT=true
CIRCLE_GATEWAY_AUTO_DEPOSIT_USDC=1
CIRCLE_GATEWAY_REQUIRE_LIVE=true
```

Notes:

- `PRIVATE_KEY` is required by the Circle Gateway SDK for signing payment authorizations.
- `CIRCLE_API_KEY` / `CIRCLE_ENTITY_SECRET` / Circle Wallet IDs are useful for wallet provisioning workflows, but the Gateway buyer quickstart uses an EVM private key for live x402 payment authorization.
- The local FastAPI demo server does not become a Circle Gateway seller automatically. For true local live settlement, run a Node/Express seller using `createGatewayMiddleware` or replace `/tools/*` with a provider that supports Gateway x402.

---

## Test the bridge

Dry-run bridge smoke test:

```bash
echo '{"op":"pay_resource","service_id":"data.market","url":"https://example.com","expected_price":1000,"wallet":{"address":"0x63fec7bb91423a2a4068177063bbdf2a6ccbcd31"}}' \
  | node scripts/circle_gateway_bridge.mjs
```

Live external resource test:

```bash
echo '{"op":"pay_resource","service_id":"data.market","url":"https://your-x402-provider.example/premium-data","expected_price":1000}' \
  | CIRCLE_GATEWAY_LIVE=true PRIVATE_KEY=0x... node scripts/circle_gateway_bridge.mjs
```

---

## Margin story

```text
77 economic actions

Ethereum L1 at $2 gas/action: 77 × $2 = $154
Arc / Gateway sub-cent settlement: about $0.04 of actual service value
```

The business model only works when transaction overhead is far below action value.

---

## File map

| File | Role |
|---|---|
| `nano_agent_py/orchestrator.py` | Main agent loop |
| `nano_agent_py/policy.py` | Heuristic + learned spending policy |
| `nano_agent_py/payments.py` | Mock + Circle Gateway adapter |
| `nano_agent_py/tools.py` | Priced client and external endpoint routing |
| `nano_agent_py/server.py` | Local priced tool / sub-agent server + dashboard |
| `nano_agent_py/identity.py` | Local identity, whitelist, reputation |
| `scripts/circle_gateway_bridge.mjs` | Node bridge to Circle Gateway SDK |
| `tests/test_end_to_end.py` | Local end-to-end test |

---

## One-line takeaway

This turns AI from a fixed-cost black box into a budget-aware economic system where agents can decide what to buy, who to pay, when to delegate, and how to stay profitable.
