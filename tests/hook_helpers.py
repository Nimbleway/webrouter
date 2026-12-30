"""A policy hook in a few lines, no service behind it: what the generic hook tests run."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from web_router.exceptions_policy import PolicyError
from web_router.hooks import PolicyCall


@dataclass
class Refuser:
    """Refuses any call, or response, whose text holds ``word``; drops each such item of a ``results`` list."""

    word: str = "secret"
    fail_open: bool = False
    calls: list[PolicyCall] = field(default_factory=list)

    async def before_call(self, call: PolicyCall) -> None:
        self.calls.append(call)
        if self.word in str(call.data):
            raise PolicyError(f"{self.word} in the call")

    async def after_call(self, call: PolicyCall, response: dict[str, Any]) -> dict[str, Any] | None:
        rest = {key: value for key, value in response.items() if key != "results"}
        if self.word in str(rest):
            raise PolicyError(f"{self.word} in the response")
        items = response.get("results") or []
        kept = [item for item in items if self.word not in str(item)]
        return None if kept == items else {**response, "results": kept}
