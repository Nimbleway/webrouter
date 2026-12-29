"""The vendor names: what a call, a response and an error say beside their ``provider`` names.

A vendor is any outside company web-router sends a call to, whether it serves
a web tool or a data API. The ``provider`` names came first and keep working;
these are the ones to use in new code. Imports nothing of ours at run time.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Final, Generic, TypedDict, TypeVar

MSG_BOTH_NAMES: Final = "pass {new}= or {old}=, not both: they are two names for one option."

MSG_VENDOR_NEEDED: Final = "pass vendor=, the backend the run was started on."

MSG_UNKNOWN_OPTIONS: Final = "unexpected keyword argument(s): {names}"


_BackendT = TypeVar("_BackendT")


class VendorNames(TypedDict, Generic[_BackendT], total=False):
    """The vendor names every method takes, ``_BackendT`` being the class of a built backend it accepts."""

    vendor: str | _BackendT | None
    """What ``provider`` takes: a name, a vendor mode's id, ``"auto"`` or a built backend."""
    vendor_options: dict[str, Any] | None
    """What ``provider_options`` takes: the vendor's own params, passed on untranslated."""


class NamesVendor:
    """A response or an error that says which vendor it is about, under both names."""

    if TYPE_CHECKING:
        provider: str

    @property
    def vendor(self) -> str:
        """The backend that served or failed the call: the same value as ``provider``."""
        return self.provider


def one_vendor(
    provider: str | _BackendT | None, vendor: str | _BackendT | None, *, name: str = "provider"
) -> str | _BackendT | None:
    """The backend a call names, under either name: ``name``, such as ``extract_provider``, or its vendor form.

    Raises:
        TypeError: for both.
    """
    if vendor is not None and provider is not None:
        raise TypeError(MSG_BOTH_NAMES.format(new=name.replace("provider", "vendor"), old=name))
    return provider if vendor is None else vendor


def vendor_names(
    provider: str | _BackendT | None, provider_options: dict[str, Any] | None, names: VendorNames[_BackendT]
) -> tuple[str | _BackendT | None, dict[str, Any] | None]:
    """A method's provider and options, whichever names they were passed under.

    Raises:
        TypeError: for both names of one option, or a keyword the method does not take.
    """
    unknown = names.keys() - VendorNames.__annotations__.keys()
    if unknown:
        raise TypeError(MSG_UNKNOWN_OPTIONS.format(names=", ".join(sorted(unknown))))
    backend, options = one_vendor(provider, names.get("vendor")), names.get("vendor_options")
    if options is not None and provider_options is not None:
        raise TypeError(MSG_BOTH_NAMES.format(new="vendor_options", old="provider_options"))
    return backend, (provider_options if options is None else options)


def started_on(
    provider: str | _BackendT | None, provider_options: dict[str, Any] | None, names: VendorNames[_BackendT]
) -> tuple[str | _BackendT | None, dict[str, Any] | None]:
    """The backend a run was started on, which reattaching needs, and its options: as :func:`vendor_names`.

    Raises:
        TypeError: for no backend named, or anything :func:`vendor_names` refuses.
    """
    backend, options = vendor_names(provider, provider_options, names)
    if backend is None:
        raise TypeError(MSG_VENDOR_NEEDED)
    return backend, options
