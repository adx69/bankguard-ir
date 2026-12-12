"""One budget per run. It is shared by retries and fallback and is never reset."""

import time
from collections.abc import Callable
from dataclasses import dataclass, field

from ..core.settings import load_config


class BudgetExceeded(RuntimeError):
    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind


@dataclass(frozen=True)
class Limits:
    model_calls: int
    bundles: int
    tool_calls: int
    deadline_seconds: float
    fallback_reserve_seconds: float
    model_call_timeout_seconds: float

    @classmethod
    def default(cls) -> "Limits":
        cfg = load_config("contracts")["limits"]
        return cls(**{k: cfg[k] for k in cls.__dataclass_fields__})


@dataclass
class Budget:
    limits: Limits = field(default_factory=Limits.default)
    clock: Callable[[], float] = time.monotonic
    model_calls: int = 0
    tool_calls: int = 0
    bundles: list[str] = field(default_factory=list)
    started: float = field(init=False)

    def __post_init__(self) -> None:
        self.started = self.clock()

    @property
    def elapsed(self) -> float:
        return self.clock() - self.started

    @property
    def remaining(self) -> float:
        return self.limits.deadline_seconds - self.elapsed

    def expired(self) -> bool:
        return self.remaining <= 0

    def can_open_bundle(self) -> bool:
        return len(self.bundles) < self.limits.bundles and not self.expired()

    def open_bundle(self, bundle: str) -> None:
        if bundle in self.bundles:
            raise BudgetExceeded("bundle_repeated", f"{bundle} was already collected in this run")
        if len(self.bundles) >= self.limits.bundles:
            raise BudgetExceeded("bundles", f"Limit of {self.limits.bundles} evidence bundles reached")
        self.bundles.append(bundle)

    def spend_tool_call(self) -> None:
        if self.expired():
            raise BudgetExceeded("deadline", "Investigation deadline reached")
        if self.tool_calls >= self.limits.tool_calls:
            raise BudgetExceeded("tool_calls", f"Limit of {self.limits.tool_calls} tool calls reached")
        self.tool_calls += 1

    def spend_model_call(self) -> float:
        """Count the call before it is made and return the time it may take."""
        if self.model_calls >= self.limits.model_calls:
            raise BudgetExceeded("model_calls", f"Limit of {self.limits.model_calls} model calls reached")
        allowed = min(self.limits.model_call_timeout_seconds, self.remaining - self.limits.fallback_reserve_seconds)
        if allowed <= 0:
            raise BudgetExceeded("deadline", "Not enough time left for a model call and the fallback reserve")
        self.model_calls += 1
        return allowed

    def counters(self) -> dict:
        return {
            "model_calls": self.model_calls, "model_call_limit": self.limits.model_calls,
            "bundles": len(self.bundles), "bundle_limit": self.limits.bundles,
            "tool_calls": self.tool_calls, "tool_call_limit": self.limits.tool_calls,
            "elapsed_ms": round(self.elapsed * 1000, 1), "deadline_ms": round(self.limits.deadline_seconds * 1000),
        }
