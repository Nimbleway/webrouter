"""Basis-to-citations mapping shared by Parallel's research and answer providers."""

from __future__ import annotations

from typing import Any

from web_router.types import Citation

_MAPPED_BASIS_FIELDS = frozenset({"field", "citations"})
_MAPPED_CITATION_FIELDS = frozenset({"url", "title", "excerpts"})


def _citations_from_basis(
    basis: list[dict[str, Any]], *, whole_field: str | None = None, basis_extra: frozenset[str] | None = None
) -> list[Citation]:
    """Flatten Parallel's per-field basis into one citation per cited source.

    Each basis entry says which output field it supports and why; what it
    carries besides belongs to the whole entry rather than to any one source,
    so every citation drawn from it carries it in ``extra`` -- every unmapped
    key, or only ``basis_extra``. An entry for ``whole_field`` backs the whole
    output, so its citations have ``field=None``. Empty excerpts are dropped.
    """
    return [
        Citation(
            url=cited.get("url", ""),
            title=cited.get("title") or "",
            snippet="\n\n".join(excerpt for excerpt in cited.get("excerpts") or [] if excerpt),
            field=None if entry.get("field") == whole_field else entry.get("field"),
            extra={
                **{
                    key: value
                    for key, value in entry.items()
                    if key not in _MAPPED_BASIS_FIELDS
                    and (basis_extra is None or (key in basis_extra and value is not None))
                },
                **{key: value for key, value in cited.items() if key not in _MAPPED_CITATION_FIELDS},
            },
        )
        for entry in basis
        for cited in entry.get("citations") or []
    ]
