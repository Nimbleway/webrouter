"""The error reattaching to a job raises when its backend cannot look a run up by id.

Listed in the tree of :mod:`web_router.exceptions`, which does not import it.
"""

from __future__ import annotations

from web_router.constants_reattach import MSG_REATTACH_UNSUPPORTED
from web_router.exceptions import WebRouterError
from web_router.types_vendor import NamesVendor


class ReattachUnsupportedError(NamesVendor, WebRouterError):
    """A backend cannot pick up a run started earlier from its job id alone.

    Raised before any request is sent, so nothing is started or billed. Not a
    :class:`~web_router.ProviderError`: the backend did not fail, it has no
    way to look the run up, and ``auto`` never takes this as a reason to try
    another member.
    """

    def __init__(self, provider: str, job_id: str, reason: str) -> None:
        self.provider = provider
        self.job_id = job_id
        super().__init__(MSG_REATTACH_UNSUPPORTED.format(provider=provider, job_id=job_id, reason=reason))
