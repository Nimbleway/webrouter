"""The vendor catalog's endpoint models: one named call, its inputs, and how its entry was checked.

Apart from :mod:`web_router.vendors.schema`, which re-exports every model
here, so the file format's top-level model stays small.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field, field_validator, model_validator

from web_router.constants_vendors import (
    MSG_VENDOR_CATALOG_BODY_ON_GET,
    MSG_VENDOR_CATALOG_PATH_PARAM,
    MSG_VENDOR_CATALOG_PATH_UNUSED,
    VENDOR_ENDPOINT_ID_PATTERN,
    VENDOR_ENDPOINT_TIMEOUT_MAX,
)
from web_router.vendors.schema_auth import oauth_literal
from web_router.vendors.schema_base import EndpointKind, HttpMethod, ParamLocation, ParamType, _Strict, placeholders


class VendorParam(_Strict):
    """One input an endpoint takes, and where on the request it goes."""

    location: ParamLocation = Field(alias="in")
    type: ParamType = "string"
    required: bool = False
    description: str = ""
    example: Any = None
    enum: list[Any] | None = None
    wire_name: str | None = Field(
        default=None,
        description="The name the vendor uses, when it is not a valid Python identifier (e.g. 'filter[query]').",
    )
    style: Literal["json"] | None = Field(
        default=None,
        description="'json': a list or object in the query goes as one JSON value, not as repeated keys.",
    )
    nest: str | None = Field(
        default=None,
        pattern=r"^[A-Za-z_][A-Za-z0-9_]*$",
        description="A body input sent inside this top-level object of the JSON body, e.g. 'input' for "
        "{input: {tool: ...}}, so a constant inside a nested object is still enforced.",
    )


class VendorVerification(_Strict):
    """How an endpoint's entry was checked. ``live`` beats ``docs``."""

    docs: str | None = Field(default=None, description="The vendor documentation page the entry was written from.")
    live: str | None = Field(default=None, description="ISO date a live call matched the entry.")

    @model_validator(mode="after")
    def _some(self) -> VendorVerification:
        if not (self.docs or self.live):
            raise ValueError("verified needs 'docs' (a URL) or 'live' (a date)")
        return self


class VendorInputGroup(_Strict):
    """One supported combination of mutually exclusive endpoint inputs."""

    required: list[str] = Field(min_length=1)
    optional: list[str] = Field(default_factory=list)


class VendorEndpoint(_Strict):
    """One named call on a vendor's API."""

    id: str = Field(pattern=VENDOR_ENDPOINT_ID_PATTERN)
    name: str = Field(min_length=1, description="What the call does, as a short action phrase.")
    summary: str = ""
    kind: EndpointKind = Field(description="'write' when the call changes anything on the vendor's side.")
    method: HttpMethod
    path: str = Field(description="Relative to base_url, with {placeholders} for path parameters.")
    params: dict[str, VendorParam] = Field(default_factory=dict)
    required_any: list[str] | None = Field(
        default=None, min_length=2, description="Declared input names, at least one of which must be supplied."
    )
    required_one: list[str] | None = Field(
        default=None, min_length=2, description="Declared input names, exactly one of which must be supplied."
    )
    input_groups: list[VendorInputGroup] | None = Field(
        default=None, min_length=2, description="Alternative input groups. Supply one complete group."
    )
    default_accept: str | None = Field(
        default=None, description="Accept header for this endpoint when the caller does not supply one."
    )
    body_type: Literal["json", "form"] = "json"
    body_array: bool = Field(
        default=False, description="Send the body fields as a one-item JSON array, for APIs that take a list of tasks."
    )
    notes: list[str] = Field(default_factory=list, description="What a caller gets wrong without being told.")
    job: str | None = Field(
        default=None,
        description="The vendor-neutral job this call does ('ads.campaigns.performance'), for finding peers.",
    )
    host: str | None = Field(
        default=None, description="One of the vendor's named `hosts`, when this call is not on base_url."
    )
    credentials: list[str] | None = Field(
        default=None,
        description="The credentials this call needs, when not every one the vendor requires (an API-key check).",
    )
    oauth_scope: str | None = Field(
        default=None, description="Override the vendor's OAuth scope. An empty string omits scope from the request."
    )
    timeout: float | None = Field(
        default=None,
        gt=0,
        le=VENDOR_ENDPOINT_TIMEOUT_MAX,
        description="Seconds this call may take, when its vendor documents a slower answer than the router's "
        "default timeout allows. A router built with a longer timeout keeps its own.",
    )
    docs_url: str
    verified: VendorVerification
    example_response: Any = None

    @field_validator("oauth_scope")
    @classmethod
    def _literal_scope(cls, value: str | None) -> str | None:
        return oauth_literal(value, "oauth_scope")

    @model_validator(mode="after")
    def _selector_group(self) -> VendorEndpoint:
        if self.required_any and self.required_one:
            raise ValueError(f"endpoint {self.id!r}: use either required_any or required_one")
        field = "required_one" if self.required_one else "required_any"
        alternatives = self.required_one or self.required_any
        if alternatives and (len(set(alternatives)) != len(alternatives) or set(alternatives) - self.params.keys()):
            raise ValueError(f"endpoint {self.id!r}: {field} must name distinct declared inputs")
        return self

    @model_validator(mode="after")
    def _input_groups(self) -> VendorEndpoint:
        for group in self.input_groups or ():
            names = group.required + group.optional
            if len(set(names)) != len(names) or set(names) - self.params.keys():
                raise ValueError(f"endpoint {self.id!r}: input groups must name distinct declared inputs")
        return self

    @model_validator(mode="after")
    def _consistent(self) -> VendorEndpoint:
        in_path = placeholders(self.path)
        declared = {self._wire(name, param) for name, param in self.params.items() if param.location == "path"}
        for name in in_path - declared:
            raise ValueError(MSG_VENDOR_CATALOG_PATH_PARAM.format(endpoint=self.id, name=name))
        for name in declared - in_path:
            raise ValueError(MSG_VENDOR_CATALOG_PATH_UNUSED.format(endpoint=self.id, name=name))
        has_body = any(param.location == "body" for param in self.params.values())
        if has_body and self.method == "GET":
            raise ValueError(MSG_VENDOR_CATALOG_BODY_ON_GET.format(endpoint=self.id, method=self.method))
        if not self.path.startswith("/"):
            raise ValueError(f"endpoint {self.id!r}: path must start with '/'")
        nests = {param.nest for param in self.params.values() if param.nest}
        for name, param in self.params.items():
            if param.nest and param.location != "body":
                raise ValueError(f"endpoint {self.id!r}: {name!r} has nest but is not a body input")
            if param.nest and self.body_type != "json":
                raise ValueError(f"endpoint {self.id!r}: {name!r} has nest but the body is not JSON")
            if param.location == "body" and not param.nest and self._wire(name, param) in nests:
                raise ValueError(f"endpoint {self.id!r}: body input {name!r} clashes with a nest of the same name")
        return self

    @staticmethod
    def _wire(name: str, param: VendorParam) -> str:
        return param.wire_name or name

    @property
    def vendor(self) -> str:
        return self.id.split(".", 1)[0]

    @property
    def writes(self) -> bool:
        return self.kind == "write"
