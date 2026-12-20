"""The REST data plane: ``POST /v1/search``, ``/v1/extract`` and ``/v1/answer`` over the paid-call pipeline.

:func:`build_data_app` returns the data listener's app; its ``extra_routes`` is the mount point for routes other
modules own. :data:`ERRORS` is the Gateway's error registry, which every transport answers with, and
:func:`failure_of` turns any exception into the status, code and body a transport sends.
"""

from __future__ import annotations

from web_router_gateway.api.app import build_data_app
from web_router_gateway.api.openapi import openapi_document
from web_router_gateway.api.registry import ERRORS, ApiCode, ApiError, ErrorSpec, Failure, failure_of

__all__ = ["ERRORS", "ApiCode", "ApiError", "ErrorSpec", "Failure", "build_data_app", "failure_of", "openapi_document"]
