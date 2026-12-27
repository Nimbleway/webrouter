"""Diffbot research, over the search agent.

Talks to the REST endpoint directly: web-router uses a few fields of it,
which an SDK dependency would not simplify. :class:`DiffbotResearchProvider`
runs the search agent. Install with the ``research`` extra. Reads
``DIFFBOT_API_TOKEN`` unless a key is passed explicitly.

Slim by design: no normalized option is mapped.
"""

from __future__ import annotations

import json
import re
from typing import Any, ClassVar

import httpx

from web_router.constants import ENV_DIFFBOT_API_TOKEN, PROVIDER_DIFFBOT
from web_router.constants_diffbot import (
    DIFFBOT_API_KEY_PREFIX,
    DIFFBOT_LLM_BASE_URL,
    DIFFBOT_RESEARCH_MODEL,
    DIFFBOT_RESEARCH_PATH,
    DIFFBOT_RESEARCH_TRUNCATED,
    MSG_DIFFBOT_RESEARCH_CUT,
    MSG_DIFFBOT_RESEARCH_ERROR,
)
from web_router.exceptions import ProviderError
from web_router.providers._http import HttpResearchProvider
from web_router.providers._sse import data_lines
from web_router.providers._utils import build_payload
from web_router.types import Citation, ResearchProgress, ResearchRequest, ResearchResponse

# The heading of the agent's closing source list, `**Sources**`; citations are read from below the last one only.
_SOURCES_HEADING = re.compile(r"^(?:#+ *|\*\*)Sources\b.*$", re.MULTILINE)
# One entry of that list: `1. **[Title](https://url)** · site`, its note on the next line.
_SOURCE = re.compile(r"^(\d+)\. \*\*\[(.*)\]\((\S+)\)\*\*.*\n?(?:[ \t]+(\S.*))?", re.MULTILINE)


class DiffbotResearchProvider(HttpResearchProvider):
    """Runs agentic research on Diffbot's search agent, ``POST /v1/chat/completions``.

    The run happens inside the one request: it is sent streamed, so the
    connection stays alive however long the agent works, and read whole before
    answering. There is no run to poll or cancel afterwards.

    The answer is the agent's markdown as written, closing with its numbered
    source list; each entry of that list becomes a :class:`Citation` whose
    ``field`` is the marker the answer cites it by (``[2]``), the agent's note
    on it in ``extra``. ``raw`` is the stream's events, untouched, the agent's
    ``reasoning_content`` among them.

    No normalized option is mapped: the agent has no effort setting, and
    structured output is unchecked, so ``output_schema`` raises.
    """

    name: ClassVar[str] = PROVIDER_DIFFBOT
    supported_parameters: ClassVar[frozenset[str]] = frozenset()
    resumable: ClassVar[bool] = False

    base_url: ClassVar[str] = DIFFBOT_LLM_BASE_URL
    research_path: ClassVar[str] = DIFFBOT_RESEARCH_PATH
    env_api_key: ClassVar[str] = ENV_DIFFBOT_API_TOKEN
    api_key_prefix: ClassVar[str] = DIFFBOT_API_KEY_PREFIX

    def _start(self, request: ResearchRequest) -> ResearchProgress:
        return self._progress(request, self._post(self.research_path, self._build_payload(request)))

    async def _astart(self, request: ResearchRequest) -> ResearchProgress:
        return self._progress(request, await self._apost(self.research_path, self._build_payload(request)))

    def _build_payload(self, request: ResearchRequest) -> dict[str, Any]:
        payload = build_payload(
            request, model=DIFFBOT_RESEARCH_MODEL, messages=[{"role": "user", "content": request.query}]
        )
        # After provider_options: the reply is read as a stream, so a caller's stream=False would lose the answer.
        return {**payload, "stream": True}

    def _payload(self, response: httpx.Response) -> dict[str, Any]:
        """The stream's events in order, each decoded.

        An event that reports an error raises, and so does a stream that ends
        before a ``finish_reason``: a connection dropped mid-answer is a
        failure, not a short answer.
        """
        self._raise_for_status(response)
        events: list[dict[str, Any]] = []
        for line in data_lines(response.text):
            event = json.loads(line)
            if event.get("error"):
                raise ProviderError(self.name, MSG_DIFFBOT_RESEARCH_ERROR.format(error=event["error"]))
            events.append(event)
            if any(choice.get("finish_reason") for choice in event.get("choices") or []):
                return {"events": events}
        raise ProviderError(self.name, MSG_DIFFBOT_RESEARCH_CUT.format(count=len(events)))

    def _progress(self, request: ResearchRequest, payload: dict[str, Any]) -> ResearchProgress:
        response = self._to_response(request, payload)
        return ResearchProgress(job_id=response.request_id or "", state="completed", response=response)

    def _to_response(self, request: ResearchRequest, payload: dict[str, Any]) -> ResearchResponse:
        events: list[dict[str, Any]] = payload["events"]
        choices = [choice for event in events for choice in event.get("choices") or []]
        answer = "".join((choice.get("delta") or {}).get("content") or "" for choice in choices)
        headings = list(_SOURCES_HEADING.finditer(answer))
        sources = answer[headings[-1].end() :] if headings else ""
        truncated = any(choice.get("finish_reason") == DIFFBOT_RESEARCH_TRUNCATED for choice in choices)
        return ResearchResponse(
            provider=self.name,
            query=request.query,
            answer=answer or None,
            citations=[
                Citation(url=url, title=title, field=f"[{number}]", extra={"note": note} if note else {})
                for number, title, url, note in _SOURCE.findall(sources)
            ],
            outcome="partial" if truncated else "complete",
            request_id=next((event["id"] for event in events if event.get("id")), None),
            raw=events,
        )
