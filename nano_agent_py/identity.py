from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from time import time
from typing import Deque


@dataclass
class AgentIdentity:
    agent_id: str
    wallet: str
    reputation: float = 50.0
    allowed_providers: set[str] = field(default_factory=set)
    request_times: Deque[float] = field(default_factory=deque)
    successful_calls: int = 0
    failed_calls: int = 0
    total_spend: int = 0
    total_earned: int = 0
    labels: set[str] = field(default_factory=set)

    def can_call(self, provider_id: str, rate_limit_rpm: int) -> tuple[bool, str | None]:
        now = time()
        while self.request_times and now - self.request_times[0] > 60:
            self.request_times.popleft()
        if len(self.request_times) >= rate_limit_rpm:
            return False, "rate_limited"
        if self.allowed_providers and provider_id not in self.allowed_providers:
            return False, "provider_not_whitelisted"
        return True, None

    def note_request(self) -> None:
        self.request_times.append(time())

    def note_success(self, amount_spent: int = 0, amount_earned: int = 0) -> None:
        self.successful_calls += 1
        self.total_spend += amount_spent
        self.total_earned += amount_earned
        self.reputation = min(99.0, self.reputation + 0.5)

    def note_failure(self) -> None:
        self.failed_calls += 1
        self.reputation = max(1.0, self.reputation - 1.0)

    def snapshot(self) -> dict[str, object]:
        return {
            "agent_id": self.agent_id,
            "wallet": self.wallet,
            "reputation": round(self.reputation, 2),
            "successful_calls": self.successful_calls,
            "failed_calls": self.failed_calls,
            "total_spend": self.total_spend,
            "total_earned": self.total_earned,
            "labels": sorted(self.labels),
            "allowed_providers": sorted(self.allowed_providers),
        }
