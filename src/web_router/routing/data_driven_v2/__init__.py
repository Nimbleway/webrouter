"""Data-driven router v2 (proposed DDRM 0.2.0): every method, with provider and tier chosen within the budget left.

Opt in with ``AsyncWebRouter(router=DataDrivenRouterV2())``. :mod:`.tool_choice` picks the method from the request
text (the tool table, a browse rule and a search-vs-research model, no model call); :mod:`.router` then picks the
provider and tier from the provider table: the best measured quality whose cost fits the budget left. The tables live
in ``data/data_driven_v2/``.
"""

from web_router.routing.data_driven_v2.router import DataDrivenRouterV2

__all__ = ["DataDrivenRouterV2"]
