"""A price as an operator types it and as it is kept, apart from :mod:`.prices` so the audit log can import it."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation

from web_router_gateway.admin.errors import AdminCode, AdminError

MAX_PRICE_USD = 1000
STEP = Decimal("1e-10")
"""The finest price kept; one this size survives the library's floats exactly."""
# What was sent is never repeated: a mistyped value could be a pasted secret.
MSG_BAD_PRICE = f"a price is 0 to {MAX_PRICE_USD} US dollars with at most 10 decimal places, such as 0.004"


def kept_price(usd: str) -> str:
    """``usd`` as it is stored, in full: ``0.0040`` is ``0.004``."""
    try:
        amount = Decimal(usd.replace("_", "?"))  # Decimal skips underscores: 0_004 would be 4
        if 0 <= amount <= MAX_PRICE_USD and amount == (kept := amount.quantize(STEP)):
            return f"{abs(kept).normalize():f}"  # abs: minus zero is zero
    except InvalidOperation:  # not a number, or NaN, which has no order
        pass
    raise AdminError(AdminCode.INVALID_REQUEST, MSG_BAD_PRICE)
