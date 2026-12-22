**`governance_events(sink)`** (experimental, in `web_router.governance`) sends `sink` a `GovernanceEvent` for every
candidate an attempt hook or a budget decided on, and for how each call ended, a refusal before any backend included. An
event holds ids, codes and counts only, never a query, a URL, content or a hook's reason.
