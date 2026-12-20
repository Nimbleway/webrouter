"""The key badges on the generated Data APIs pages: whether a vendor, and each of its endpoints, needs a key.

A vendor's key can be optional while some of its endpoints cannot be called without it, so a vendor says "Key for
some calls" and those endpoints name the variable they need.
"""

from __future__ import annotations

from scripts.data_api_mdx import code, literal
from scripts.vendors import default_credential_names, endpoint_keys, needs_key, some_calls_need_key
from web_router.vendors.schema import Vendor, VendorEndpoint, placeholders


def _required(vendor: Vendor) -> list[str]:
    """The variables the vendor's badge names, once each: several credentials can read one variable."""
    return list(dict.fromkeys(default_credential_names(vendor)))


def key_badge(vendor: Vendor) -> str:
    """A vendor page's key badge: none needed, optional, needed by some calls, or needed (naming the variables)."""
    if not vendor.auth.credentials:
        return f'<span className="wc-badge wc-badge-free">{literal("No key needed")}</span>'
    if some_calls_need_key(vendor):
        return f'<span className="wc-badge">{literal("Key for some calls")}</span>'
    if not needs_key(vendor):
        return f'<span className="wc-badge">{literal("Key optional")}</span>'
    names = literal(", ").join(code(name) for name in _required(vendor))
    label = "Default key " if any(item.when and not item.optional for item in vendor.auth.inject) else "Needs "
    return f'<span className="wc-badge wc-badge-key">{literal(label)}{names}</span>'


def credential_requirement(vendor: Vendor, credential: str) -> str:
    """The setup table labels a key by the settings that require it."""
    if vendor.auth.credentials[credential].required:
        return "required"
    conditions = [
        " and ".join(f"`{vendor.settings[name].env[0]}={value}`" for name, value in item.when.items())
        for item in vendor.auth.inject
        if item.when and not item.optional and credential in placeholders(item.value)
    ]
    return "required when " + " or ".join(conditions) if conditions else "some calls"


def endpoint_key_badge(vendor: Vendor, endpoint: VendorEndpoint) -> str:
    """A badge on an endpoint whose keys are not the ones its vendor's badge names: a key the vendor leaves
    optional, a different key, or only some of the vendor's keys."""
    keys = list(dict.fromkeys(endpoint_keys(vendor, endpoint)))
    if set(keys) == set(_required(vendor)):
        keys = []
    names = literal(", ").join(code(name) for name in keys)
    return f'<span className="wc-badge wc-badge-key">{literal("Needs ")}{names}</span>' if keys else ""
