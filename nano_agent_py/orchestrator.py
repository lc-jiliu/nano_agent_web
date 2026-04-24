from __future__ import annotations

import json
import random
from dataclasses import dataclass
from time import time

from .ledger import BudgetLedger
from .llm import ModelRouter
from .policy import PolicyContext, PolicyRouter
from .tools import PricedClient, TOOL_CATALOG
from .tracer import Tracer
from .types import Decision, ModelTier, USDC

MAX_GATHER_STEPS = 400


@dataclass(frozen=True)
class AgentDeps:
    ledger: BudgetLedger
    policy: PolicyRouter
    client: PricedClient
    models: ModelRouter
    tracer: Tracer


async def run_task(task: str, deps: AgentDeps) -> str:
    ledger, policy, client, models, tracer = (
        deps.ledger,
        deps.policy,
        deps.client,
        deps.models,
        deps.tracer,
    )
    tracer.log({"kind": "task_start", "task": task, "budget": ledger.remaining(), "ts": _ms()})

    steps_taken = 0
    facts: list[str] = []
    searches: list[str] = []

    tier = policy.pick_tier("plan")
    d = _decide(policy, f"llm.{tier}", models.price_of(tier), "plan", steps_taken, 40)
    _emit_decision(tracer, d)
    if d.go:
        r = await models.call(tier, f"Plan research for: {task}")
        policy.observe(f"llm.{tier}", "plan", 1.0)
        steps_taken += 1
        tracer.log({"kind": "action_result", "action": f"llm.{tier}", "summary": r.text, "ts": _ms()})

    delegated_once = False
    for i in range(MAX_GATHER_STEPS):
        if ledger.remaining() <= USDC(0.02):
            break
        plan_tier: ModelTier = "nano"
        plan_dec = _decide(policy, f"llm.{plan_tier}", models.price_of(plan_tier), "gather", steps_taken, _estimate_remaining(ledger, steps_taken))
        _emit_decision(tracer, plan_dec)
        if not plan_dec.go:
            break
        await models.call(plan_tier, f"Next datum to fetch for: {task}")
        policy.observe(f"llm.{plan_tier}", "gather", 0.6)
        steps_taken += 1

        tool = _pick_gather_tool(ledger, delegated_once)
        if not tool:
            break
        tool_dec = _decide(policy, f"tool.{tool}", TOOL_CATALOG[tool].price, "gather", steps_taken, _estimate_remaining(ledger, steps_taken))
        _emit_decision(tracer, tool_dec)
        if not tool_dec.go:
            cheap = "data.fact"
            cheap_dec = _decide(policy, f"tool.{cheap}", TOOL_CATALOG[cheap].price, "gather", steps_taken, _estimate_remaining(ledger, steps_taken))
            _emit_decision(tracer, cheap_dec)
            if not cheap_dec.go:
                break
            r = await client.call(cheap, query={"k": f"fact-{i}"})
            policy.observe(f"tool.{cheap}", "gather", 0.7)
            steps_taken += 1
            facts.append(_summarize(r["data"]))
            continue

        if tool == "search":
            r = await client.call("search", query={"q": f"{task} detail {i}"})
            policy.observe("tool.search", "gather", 1.1)
            searches.append(_summarize(r["data"]))
        elif tool == "data.market":
            r = await client.call("data.market")
            policy.observe("tool.data.market", "gather", 0.9)
            facts.append(_summarize(r["data"]))
        elif tool == "agent.research":
            r = await client.call("agent.research", body={"task": task, "focus": f"subproblem-{i}"})
            policy.observe("tool.agent.research", "gather", 1.4)
            delegated_once = True
            facts.append("delegated:" + _summarize(r["data"]))
        else:
            r = await client.call("data.fact", query={"k": f"fact-{i}"})
            policy.observe("tool.data.fact", "gather", 0.7)
            facts.append(_summarize(r["data"]))
        steps_taken += 1

    verify_target = min(3, ledger.remaining() // USDC(0.004))
    for i in range(verify_target):
        price = TOOL_CATALOG["verify.claim"].price
        d = _decide(policy, "tool.verify.claim", price, "verify", steps_taken, 4)
        _emit_decision(tracer, d)
        if not d.go:
            break
        r = await client.call("verify.claim", body={"claim": f"claim-{i}"})
        policy.observe("tool.verify.claim", "verify", 1.2)
        steps_taken += 1
        facts.append("verified:" + _summarize(r["data"]))

    answer = "(no synthesis — budget exhausted)"
    tier = policy.pick_tier("synth")
    while tier and not ledger.can_afford(models.price_of(tier)):
        lower = policy.downgrade(tier)
        if not lower:
            tier = "nano"
            break
        tier = lower
    d = _decide(policy, f"llm.{tier}", models.price_of(tier), "synth", steps_taken, 2)
    _emit_decision(tracer, d)
    if d.go:
        r = await models.call(
            tier,
            f'Synthesize answer to "{task}" from {len(facts)} facts and {len(searches)} searches.',
        )
        policy.observe(f"llm.{tier}", "synth", 2.0)
        steps_taken += 1
        answer = r.text
        tracer.log({"kind": "action_result", "action": f"llm.{tier}", "summary": answer, "ts": _ms()})

    polished_answer: str | None = None
    if ledger.remaining() >= models.price_of("nano"):
        tier = policy.pick_tier("polish")
        if ledger.can_afford(models.price_of(tier)):
            d = _decide(policy, f"llm.{tier}", models.price_of(tier), "polish", steps_taken, 1)
            _emit_decision(tracer, d)
            if d.go:
                r = await models.call(tier, f"Polish: {answer[:200]}")
                policy.observe(f"llm.{tier}", "polish", 0.8)
                steps_taken += 1
                polished_answer = r.text

    final_answer = f"{answer}\n  ↳ {polished_answer}" if polished_answer else answer
    reward = _task_reward(ledger)
    reward_tx = f"0xreward{_ms():x}{random.randint(0, 65535):04x}"
    reward_entry = ledger.credit("task.reward", reward, reward_tx)
    tracer.log({
        "kind": "credit",
        "service_id": "task.reward",
        "amount": reward,
        "tx_hash": reward_tx,
        "balance_after": reward_entry.balance_after,
        "notes": "assumed external customer payment: max($0.01, 115% of agent spend)",
        "ts": _ms(),
    })

    tracer.log(
        {
            "kind": "task_end",
            "answer": final_answer,
            "spent": ledger.spent(),
            "earned": ledger.earned(),
            "net": ledger.net(),
            "steps": steps_taken,
            "ts": _ms(),
        }
    )
    return final_answer


def _task_reward(ledger: BudgetLedger) -> int:
    """Synthetic revenue for demo economics.

    In production this would be paid by the task requester. The fixed formula
    makes the margin story reproducible while keeping the economic assumption
    explicit in the CLI output and trace.
    """
    return max(USDC(0.01), int(ledger.spent() * 1.15))


def _decide(policy: PolicyRouter, action: str, price: int, phase: str, steps_taken: int, steps_remaining_estimate: int) -> Decision:
    return policy.evaluate(action, price, PolicyContext(steps_taken=steps_taken, steps_remaining_estimate=steps_remaining_estimate, phase=phase))


def _emit_decision(tracer: Tracer, decision: Decision) -> None:
    tracer.log({"kind": "decision", "decision": decision, "ts": _ms()})


def _estimate_remaining(ledger: BudgetLedger, steps_taken: int) -> int:
    avg_cost = 900
    from_budget = ledger.remaining() // avg_cost
    return max(2, min(50, from_budget + 2 - steps_taken // 10))


def _pick_gather_tool(ledger: BudgetLedger, delegated_once: bool) -> str | None:
    remaining = ledger.remaining()
    if not delegated_once and remaining >= TOOL_CATALOG["agent.research"].price * 4:
        return "agent.research"
    roll = random.random()
    if remaining >= TOOL_CATALOG["search"].price * 6 and roll < 0.18:
        return "search"
    if remaining >= TOOL_CATALOG["data.market"].price * 3 and roll < 0.4:
        return "data.market"
    if remaining >= TOOL_CATALOG["data.fact"].price:
        return "data.fact"
    return None


def _summarize(data: object) -> str:
    s = json.dumps(data)
    return s if len(s) <= 80 else s[:77] + "..."


def _ms() -> int:
    return int(time() * 1000)
