"""A deterministic, offline fake web vendor for tests: scripted steps, an exact call ledger, no network, no secrets.

See README.md beside this file for how to use it.
"""

from tests.fixtures.fake_provider.ledger import KEYLESS, UNKNOWN, Call, Ledger, Step
from tests.fixtures.fake_provider.live_data import SOURCE
from tests.fixtures.fake_provider.vendor import Accept, FakeJob, FakeVendor

__all__ = ["KEYLESS", "SOURCE", "UNKNOWN", "Accept", "Call", "FakeJob", "FakeVendor", "Ledger", "Step"]
