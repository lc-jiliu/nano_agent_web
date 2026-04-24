from __future__ import annotations

import json
import urllib.request
from dataclasses import asdict, is_dataclass
from pathlib import Path

from .fmt import c
from .types import TraceEvent, fmt_usdc


class Tracer:
    def __init__(self, path: str, telemetry_url: str | None = None, agent_id: str | None = None):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._decision_counts: dict[str, int] = {}
        self.telemetry_url = telemetry_url.rstrip("/") if telemetry_url else None
        self.agent_id = agent_id or "agent.main"

    def log(self, event: TraceEvent) -> None:
        normalized = self._normalize(event)
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(normalized) + "\n")
        if normalized["kind"] == "decision":
            decision = normalized["decision"]
            key = f"{decision['reason']}:{'go' if decision['go'] else 'skip'}"
            self._decision_counts[key] = self._decision_counts.get(key, 0) + 1
        self._pretty(normalized)
        self._emit_telemetry(normalized)

    def decision_summary(self) -> list[dict[str, str | int]]:
        out = []
        for key, count in self._decision_counts.items():
            reason, outcome = key.split(":", 1)
            out.append({"reason": reason, "outcome": outcome, "count": count})
        return sorted(out, key=lambda x: int(x["count"]), reverse=True)

    def _normalize(self, event: TraceEvent) -> dict:
        if event["kind"] == "decision" and is_dataclass(event["decision"]):
            event = dict(event)
            event["decision"] = asdict(event["decision"])
        return dict(event)

    def _emit_telemetry(self, event: dict) -> None:
        if not self.telemetry_url:
            return
        try:
            req = urllib.request.Request(
                self.telemetry_url + "/telemetry/events",
                data=json.dumps({"agent_id": self.agent_id, "event": event}).encode(),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            urllib.request.urlopen(req, timeout=0.5).read()
        except Exception:
            pass

    def _pretty(self, event: dict) -> None:
        kind = event["kind"]
        if kind == "task_start":
            print(c.bold(c.cyan("\n▶ task  ")), c.white(event["task"]), c.dim(f"(budget {fmt_usdc(event['budget'])})"))
        elif kind == "decision":
            d = event["decision"]
            flag = c.green("●") if d["go"] else c.yellow("○")
            tag = c.dim(f"[{d['reason']}]")
            print("  ", flag, c.cyan(d["action"].ljust(18)), c.dim("price"), fmt_usdc(d["price"]).rjust(11), tag)
        elif kind == "payment":
            print(
                "  ",
                c.magenta("$"),
                c.dim("paid    "),
                fmt_usdc(event["amount"]).rjust(11),
                c.dim("tx"),
                c.gray(event["tx_hash"][:14] + "…"),
                c.dim("remaining"),
                c.white(fmt_usdc(event["remaining_after"])),
            )
        elif kind == "credit":
            print(
                "  ",
                c.green("+"),
                c.dim("earned  "),
                fmt_usdc(event["amount"]).rjust(11),
                c.dim("tx"),
                c.gray(event["tx_hash"][:14] + "…"),
                c.dim("balance"),
                c.white(fmt_usdc(event["balance_after"])),
            )
            if event.get("notes"):
                print("    ", c.dim(str(event["notes"])))
        elif kind == "action_result":
            print("  ", c.blue("⇢"), c.dim(event["action"].ljust(18)), c.white(_truncate(event["summary"], 70)))
        elif kind == "task_end":
            print(
                c.bold(c.green("\n■ done ")),
                c.dim(f"steps={event['steps']}"),
                c.dim(f"spent={fmt_usdc(event['spent'])}"),
                c.dim(f"earned={fmt_usdc(event['earned'])}"),
                c.dim(f"net={fmt_usdc(event['net'])}"),
            )
            print(c.white(event["answer"]))


def _truncate(s: str, n: int) -> str:
    return s if len(s) <= n else s[: n - 1] + "…"
