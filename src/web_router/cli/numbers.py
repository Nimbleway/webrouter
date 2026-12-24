"""The numbers a flag takes, each refused by the parser, before anything is sent, when it is out of range."""

from __future__ import annotations

import argparse
import math

from web_router.constants_cli import MSG_BAD_AGE, MSG_BAD_NUMBER, MSG_NEGATIVE, MSG_NOT_POSITIVE


def count(text: str) -> int:
    """A count or a position: refused here rather than forwarded to a vendor."""
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(MSG_BAD_NUMBER.format(kind="int", value=text)) from None
    if value < 0:
        raise argparse.ArgumentTypeError(MSG_NEGATIVE.format(value=value))
    return value


def wait_s(text: str) -> float:
    """A wait in seconds: finite and above 0. research and browse would start a billed run on any other."""
    value = _float(text)
    if not (math.isfinite(value) and value > 0):
        raise argparse.ArgumentTypeError(MSG_NOT_POSITIVE.format(value=text))
    return value


def age_s(text: str) -> float:
    """An age in seconds: finite and 0 or more; 0 asks for a live call."""
    value = _float(text)
    if not (math.isfinite(value) and value >= 0):
        raise argparse.ArgumentTypeError(MSG_BAD_AGE.format(value=text))
    return value


def _float(text: str) -> float:
    try:
        return float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(MSG_BAD_NUMBER.format(kind="float", value=text)) from None
