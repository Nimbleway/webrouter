"""The Nimble endpoints WebRouter calls, grouped the way the providers name them: ``extract.templates.run`` and so on.

Each method hands its fields to the client's ``request``, which sends a POST's
fields as the JSON body and a GET's as the query. The same classes serve the
sync and the async client: ``_R`` is what that client's ``request`` returns, a
decoded body or an awaitable of one. Besides its fields a call may carry
``extra_headers``, ``extra_query``, ``extra_body`` and ``timeout``, which the
client reads as options rather than fields.
"""

from __future__ import annotations

from typing import Any, Generic, Protocol, TypeVar
from urllib.parse import quote

from web_router.constants_nimble import (
    NIMBLE_PATH_AGENT_RUN,
    NIMBLE_PATH_AGENT_RUN_RESULT,
    NIMBLE_PATH_AGENT_RUNS,
    NIMBLE_PATH_EXTRACT,
    NIMBLE_PATH_TEMPLATE,
    NIMBLE_PATH_TEMPLATE_RUN,
    NIMBLE_PATH_TEMPLATES,
)

_R = TypeVar("_R", covariant=True)


class Send(Protocol[_R]):
    """A client's ``request``: one call to ``path``, its fields and options in ``params``."""

    def __call__(self, method: str, path: str, params: dict[str, Any]) -> _R: ...


def _path(template: str, **ids: str) -> str:
    """``template`` with each id filled in, escaped; an empty id is refused before any request goes out."""
    for name, value in ids.items():
        if not value:
            raise ValueError(f"Expected a non-empty value for `{name}` but received {value!r}")
    return template.format(**{name: quote(value, safe="") for name, value in ids.items()})


class Templates(Generic[_R]):
    """Extract Templates: list them, describe one, run one."""

    def __init__(self, send: Send[_R]) -> None:
        self._send = send

    def run(self, **params: Any) -> _R:
        return self._send("POST", NIMBLE_PATH_TEMPLATE_RUN, params)

    def list(self, **params: Any) -> _R:
        return self._send("GET", NIMBLE_PATH_TEMPLATES, params)

    def get(self, name: str, **options: Any) -> _R:
        return self._send("GET", _path(NIMBLE_PATH_TEMPLATE, name=name), options)


class Extract(Generic[_R]):
    """The Extract API: one page by URL, or through a template."""

    def __init__(self, send: Send[_R]) -> None:
        self._send = send
        self.templates = Templates(send)

    def run(self, **params: Any) -> _R:
        return self._send("POST", NIMBLE_PATH_EXTRACT, params)


class Runs(Generic[_R]):
    """One Web Search Agent run: where it stands, and its output once it has one."""

    def __init__(self, send: Send[_R]) -> None:
        self._send = send

    def get(self, run_id: str, *, agent_id: str, **options: Any) -> _R:
        return self._send("GET", _path(NIMBLE_PATH_AGENT_RUN, agent_id=agent_id, run_id=run_id), options)

    def result(self, run_id: str, *, agent_id: str, **options: Any) -> _R:
        path = _path(NIMBLE_PATH_AGENT_RUN_RESULT, agent_id=agent_id, run_id=run_id)
        return self._send("GET", path, options)


class Agents(Generic[_R]):
    """The Web Search Agent: start a run, then read it through ``runs``."""

    def __init__(self, send: Send[_R]) -> None:
        self._send = send
        self.runs = Runs(send)

    def run(self, **params: Any) -> _R:
        return self._send("POST", NIMBLE_PATH_AGENT_RUNS, params)
