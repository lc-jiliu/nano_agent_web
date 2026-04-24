from __future__ import annotations

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

import argparse
import asyncio
import os
from pathlib import Path
from time import time

import httpx

from .fmt import c, table
from .identity import AgentIdentity
from .ledger import BudgetLedger
from .llm import ModelRouter
from .orchestrator import AgentDeps, run_task
from .payments import gateway_from_env
from .policy import PolicyRouter
from .tools import PricedClient
from .tracer import Tracer
from .types import USDC, fmt_usdc



def _settlement_label() -> str:
    gateway = os.environ.get("PAYMENT_GATEWAY", "mock").lower()
    circle_mode = os.environ.get("CIRCLE_PAYMENT_MODE", "dry_run").lower()
    live = os.environ.get("CIRCLE_LIVE_SETTLEMENT", "false").lower() in {"1", "true", "yes"}
    if gateway == "circle" and circle_mode == "gateway_bridge" and live:
        return "onchain txs"
    if gateway == "circle":
        return "economic actions (Circle/Arc-ready)"
    return "economic actions (mock)"


def _settlement_value_label() -> str:
    gateway = os.environ.get("PAYMENT_GATEWAY", "mock").lower()
    circle_mode = os.environ.get("CIRCLE_PAYMENT_MODE", "dry_run").lower()
    live = os.environ.get("CIRCLE_LIVE_SETTLEMENT", "false").lower() in {"1", "true", "yes"}
    if gateway == "circle" and circle_mode == "gateway_bridge" and live:
        return "total settled value"
    if gateway == "circle":
        return "dry-run settled value"
    return "mock settled value"


def _tx_count_label() -> str:
    return _settlement_label().ljust(28)


def _parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser()
    p.add_argument("--budget", type=float, default=0.25)
    p.add_argument("--task", default="Summarize USDC on Arc: market, adoption, integrations, tradeoffs.")
    return p.parse_args()


async def _run() -> None:
    args = _parse_args()
    budget_usd = args.budget
    task = args.task
    server_url = os.environ.get("TOOL_SERVER_URL", "http://127.0.0.1:4402")
    trace_path = Path("traces") / f"{int(time() * 1000)}.jsonl"

    gateway = gateway_from_env("agent.main")
    identity = AgentIdentity(
        agent_id="agent.main",
        wallet=gateway.payer(),
        allowed_providers={"tool.server", "agent.research"},
        labels={"buyer", "delegate"},
    )
    tracer = Tracer(str(trace_path), telemetry_url=server_url, agent_id=identity.agent_id)
    ledger = BudgetLedger(USDC(budget_usd), owner="agent.main", address=gateway.payer())
    client = PricedClient(server_url, gateway, ledger, tracer, identity)
    models = ModelRouter(gateway, ledger, tracer, identity)
    policy = PolicyRouter(ledger)

    print(c.bold("\nnano-agent — budget-aware agentic loop"))
    print(c.dim(f"  wallet   {gateway.payer()}"))
    print(c.dim(f"  budget   {fmt_usdc(USDC(budget_usd))}"))
    print(c.dim(f"  server   {server_url}"))
    print(c.dim(f"  trace    {trace_path}"))
    print(c.dim(f"  policy   {policy.mode}"))
    print(c.dim(f"  payment  {os.environ.get('PAYMENT_GATEWAY', 'mock')} / {os.environ.get('CIRCLE_PAYMENT_MODE', 'n/a')}"))

    answer = await run_task(task, AgentDeps(ledger=ledger, policy=policy, client=client, models=models, tracer=tracer))

    history = ledger.history()
    spent = ledger.spent()
    earned = ledger.earned()
    tx_count = len(history)
    debit_entries = [e for e in history if e.direction == "debit"]
    by_service: dict[str, dict[str, int]] = {}
    for e in history:
        acc = by_service.setdefault(e.service_id, {"count": 0, "total": 0})
        acc["count"] += 1
        acc["total"] += e.amount

    rows = [
        [svc, vals["count"], fmt_usdc(vals["total"]), fmt_usdc(vals["total"] // vals["count"])]
        for svc, vals in sorted(by_service.items(), key=lambda item: item[1]["total"], reverse=True)
    ]
    print("\n" + c.bold("wallet activity by service"))
    print(table(["service", "calls", "total", "avg"], rows))

    decisions = tracer.decision_summary()
    d_rows = [[str(d["reason"]), str(d["outcome"]), int(d["count"])] for d in decisions]
    print("\n" + c.bold("decisions"))
    print(table(["reason", "outcome", "count"], d_rows))

    print(c.bold("\ntotals"))
    print(f"  {_tx_count_label()} {c.white(str(tx_count))}")
    print(f"  total spent                  {c.white(fmt_usdc(spent))}")
    print(f"  total earned                 {c.green(fmt_usdc(earned))}")
    print(f"  net margin                   {c.white(fmt_usdc(ledger.net()))}")
    print(f"  balance                      {c.white(fmt_usdc(ledger.remaining()))}")
    print(f"  avg spend/action             {c.white(fmt_usdc(spent // max(1, len(debit_entries))))}")
    task_reward = next((e.amount for e in history if e.service_id == "task.reward"), 0)
    if task_reward:
        print(c.dim(f"  task.reward is an assumed external customer payment: {fmt_usdc(task_reward)}"))
    verify_spend = sum(e.amount for e in debit_entries if e.service_id == "verify.claim")
    if spent:
        pct = (verify_spend / spent) * 100
        print(c.dim(f"  verification spend            {fmt_usdc(verify_spend)} ({pct:.1f}% of spend)"))

    print(c.bold("\nfinal answer"))
    print("  " + answer)

    async with httpx.AsyncClient(timeout=10.0) as http:
        economy = (await http.get(f"{server_url}/economy")).json()
        identities = (await http.get(f"{server_url}/identities")).json()
        dashboard = f"{server_url}/dashboard"
    agent_rows = [
        ["agent.main", ledger.address[:12] + "…", fmt_usdc(ledger.earned()), fmt_usdc(ledger.spent()), fmt_usdc(ledger.net()), fmt_usdc(ledger.remaining()), "local"],
    ]
    agent_rows.extend(
        [a["id"], a["wallet"][:12] + "…", fmt_usdc(a["earned"]), fmt_usdc(a["spent"]), fmt_usdc(a["net"]), fmt_usdc(a["balance"]), a["reputation"]]
        for a in economy["agents"]
    )
    print("\n" + c.bold("agent economy"))
    print(table(["agent", "wallet", "earned", "spent", "net", "balance", "rep"], agent_rows))

    identity_rows = [
        [a["agent_id"], a["wallet"][:12] + "…", a["reputation"], a["successful_calls"], a["failed_calls"]]
        for a in identities["agents"]
    ]
    print("\n" + c.bold("agent identities"))
    print(table(["agent", "wallet", "rep", "success", "fail"], identity_rows))
    research_wallets = [a["wallet"] for a in economy["agents"] if a["id"] == "agent.research"]
    if research_wallets and research_wallets[0].lower() == ledger.address.lower():
        print(c.yellow("  warning: agent.main and agent.research share a wallet; set AGENT_RESEARCH_WALLET_ADDRESS or CIRCLE_SECOND_WALLET_ADDRESS."))

    eth_gas_hypothetical = tx_count * 2_000_000
    print(c.bold("\nmargin story"))
    print(f"  same {tx_count} {_settlement_label()} on Ethereum at $2 gas: {c.red(fmt_usdc(eth_gas_hypothetical))} in gas")
    print(f"  on Arc (sub-cent fees): {c.green(fmt_usdc(spent))} {_settlement_value_label()}")
    if os.environ.get("CIRCLE_LIVE_SETTLEMENT", "false").lower() not in {"1", "true", "yes"}:
        print(c.dim("  note: local run is onchain-ready/dry-run unless CIRCLE_LIVE_SETTLEMENT=true and the bridge submits real payments."))
    print(c.dim("  → the business model only exists because of Arc."))
    print(c.dim(f"  dashboard {dashboard}"))


def main() -> None:
    asyncio.run(_run())


if __name__ == "__main__":
    main()
