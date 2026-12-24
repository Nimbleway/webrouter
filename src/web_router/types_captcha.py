"""Which CAPTCHA solver a ``local`` browser loads, and with whose key.

A leaf: it imports nothing of ours, so any module may import it.
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, SecretStr

CaptchaSolverName = Literal["capsolver"]
"""The solvers whose browser extension the ``local`` provider can load."""


def site_list(value: Any) -> Any:
    """A comma-separated string as its entries, so that one host given alone is not read letter by letter."""
    if not isinstance(value, str):
        return value
    return value.split(",") if value.strip() else ()


def unset_if_empty(value: Any) -> Any:
    """An empty string as ``None``, before ``Path`` turns it into the working folder."""
    return None if value == "" else value


class CaptchaSolver(BaseModel):
    """The solver extension a ``local`` browser loads for ``solve_captchas=True``.

    It runs on ``sites`` only, because a page it runs on can read the key. So
    can any page on a CAPTCHA vendor's host, such as ``google.com``, whose
    frames it works in. Those frames cannot see which site embeds them: once a
    named site has been opened, reCAPTCHA and hCaptcha on other sites are
    solved too, and billed, for the rest of the session.

    A field left unset is read from the solver's own environment variable, unless
    the router was built with ``use_environment=False``. The key is the caller's
    own: the solver bills it directly.
    """

    # A mistyped field name would otherwise print the key it was given beside the error.
    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    name: CaptchaSolverName = "capsolver"
    api_key: SecretStr | None = Field(default=None, description="The caller's key for the solver.")
    sites: Annotated[tuple[str, ...], BeforeValidator(site_list)] = Field(
        default=(),
        description="The hosts to solve on, each exact, such as 'example.com', 'localhost' or an IP address. "
        "'*.example.com' is that host and its subdomains.",
    )
    extension_path: Annotated[Path | None, BeforeValidator(unset_if_empty)] = Field(
        default=None, description="The solver's extension on this machine: an unpacked folder, or a .zip."
    )
