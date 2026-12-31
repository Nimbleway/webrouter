"""Which routers decide on this machine, and the routers a routing profile is made of.

Local routers -- optimize_for, its older names, rules and the data-driven plugin -- decide without the network.
Every other router, an installed plugin the Gateway does not know included, is taken to ask a decider over the network,
and so is a router name an application registered itself, even one the library builds a local router under.
A network router runs only when its options declare what one decision costs; a price above zero is held on the
call's budget before its decider is asked (:mod:`web_router_gateway.routing`).
"""

from __future__ import annotations

import copy
import re
import sys
from typing import Any, Final, cast

from pydantic import JsonValue

from web_router import WebRouter
from web_router.constants_data_driven import DATA_DRIVEN_ROUTER_NAME
from web_router.constants_decider import LLM_ROUTER_NAME, SYSTEMONE_ROUTER_NAME
from web_router.constants_decider_gemini import GEMINI_ROUTER_NAME
from web_router.constants_fallback import FALLBACK_ROUTER_NAME
from web_router.constants_invoke import ROUTER_COST_ATTR
from web_router.constants_prefer import OPTIMIZE_FOR_ROUTER_NAME, PREFERRED_ROUTER_NAME
from web_router.constants_remote import REMOTE_ROUTER_NAME
from web_router.constants_routing import CHEAPEST_ROUTER_NAME, RULES_ROUTER_NAME
from web_router.exceptions import ConfigurationError
from web_router.routing.fallback import FallbackRouter
from web_router.routing.registry import available_routers, is_builtin, is_plugin
from web_router_gateway.constants import (
    HIDDEN,
    MSG_PROFILE_AUTO,
    MSG_PROFILE_NAME_SPACES,
    MSG_PROFILE_NESTED,
    MSG_PROFILE_NO_SECRET,
    MSG_PROFILE_SECRET_UNUSED,
    MSG_PROFILE_TWO_KEYED,
    MSG_PROFILE_UNASKED,
    MSG_PROFILE_UNBUILT,
    MSG_PROFILE_UNPRICED,
    ROUTED_METHODS,
)
from web_router_gateway.constants_providers import PROFILE_AUTO
from web_router_gateway.routing.priced import PRICED_ROUTER

LOCAL_ROUTERS = frozenset({PROFILE_AUTO, RULES_ROUTER_NAME, CHEAPEST_ROUTER_NAME, PREFERRED_ROUTER_NAME})
LOCAL_ROUTERS |= {OPTIMIZE_FOR_ROUTER_NAME, DATA_DRIVEN_ROUTER_NAME}


def is_local(name: str) -> bool:
    """Whether ``name`` decides on this machine: a local router's name no application registered itself."""
    return name in LOCAL_ROUTERS and not registered(name)


def registered(name: str) -> bool:
    """Whether an application registered a router under ``name`` itself, over any built-in or plugin of that name."""
    return name in available_routers() and not is_builtin(name) and not is_plugin(name)


KEYED_ROUTERS = frozenset({REMOTE_ROUTER_NAME, LLM_ROUTER_NAME, SYSTEMONE_ROUTER_NAME, GEMINI_ROUTER_NAME})
BUILT_IN = LOCAL_ROUTERS | KEYED_ROUTERS | {FALLBACK_ROUTER_NAME}  # a name any other could be a pasted secret
PRICE: Final = ROUTER_COST_ATTR  # the Gateway's own option: taken out before the router is built
NAME: Final = "name"
INNER: Final = "inner"
INNER_CONFIG: Final = "inner_config"
MEMBERS: Final = "routers"
_UNREADABLE = ""  # a member the Gateway cannot read: not local, not keyed, and refused when it is built
_KEY = "api_key"
_HIDDEN_FROM = 6  # a value this long or longer is hidden: a shorter one would hit the reason's own words
_OPTION_SHAPE = re.compile(r"(?=.{1,24}$)[a-z]+(?:_[a-z]+)*")  # an option name stays readable: short snake_case
_PLACEHOLDER = "unused-placeholder"  # a stand-in key to build the router with at load; nothing is sent


def profile_problem(
    profile_id: str, router: str, options: dict[str, JsonValue], *, secret: bool, external: bool
) -> str | None:
    """Why gateway.yaml cannot hold this profile, or ``None``: each is checked once, when the file loads."""
    routers = members(router, options)
    if PROFILE_AUTO in (profile_id, router):
        return MSG_PROFILE_AUTO
    problem = _shape_problem([name for name, _ in routers], secret=secret)
    if problem is None and external and any(not is_local(name) and not priced(price) for name, price in routers):
        problem = MSG_PROFILE_UNPRICED
    if problem is not None:
        return problem
    try:  # attached to a client as each call is, which connects to nothing: a bad router or option fails here
        asked_on = _asked_on(**router_arguments(router, options, _PLACEHOLDER))
    except (ConfigurationError, ValueError, TypeError) as error:  # a plugin's own reason may quote a value bare
        written: JsonValue = options if router in BUILT_IN else list[JsonValue]([router, options])
        return f"{MSG_PROFILE_UNBUILT}: " + _hidden(str(error), written).replace("{", "{{").replace("}", "}}")
    return None if asked_on & ROUTED_METHODS else MSG_PROFILE_UNASKED


def _asked_on(router: str, router_config: dict[str, Any]) -> frozenset[str]:
    """The methods ``router`` is asked on once attached to a client: for a fallback, those a member is asked on too."""
    with WebRouter(use_environment=False, router=router, router_config=router_config) as client:
        asked_on: frozenset[str] = client._route_tools  # built inside the client, so it reads no environment
        built = client._owned_router  # read, not built again: a plugin may use up the options it is given
        if router == FALLBACK_ROUTER_NAME and not registered(router) and isinstance(built, FallbackRouter):
            # its own list may name a method every member skips
            asked_on &= frozenset[str]().union(*(member.tools for member in built._members))
    return asked_on


def _hidden(reason: str, written: JsonValue) -> str:
    """``reason`` without any long value ``written`` holds, or any key not shaped like an option: a pasted secret.

    A key or value is taken out quoted, and bare too once it is long enough not to hit the reason's own words.
    """
    keys, values = _parts(written)
    for key in sorted(keys, key=len, reverse=True):  # keys first: a value hidden inside a key would leave the rest
        reason = reason.replace(repr(key), HIDDEN)
        reason = reason.replace(key, HIDDEN) if len(key) >= _HIDDEN_FROM else reason
    for value in sorted(values, key=lambda one: len(str(one)), reverse=True):  # longest first, for the same reason
        quoted = repr(HIDDEN) if isinstance(value, str) else HIDDEN  # repr() escapes a backslash and some quotes
        reason = reason.replace(repr(value), quoted).replace(str(value), HIDDEN)
    return reason


def _parts(written: JsonValue) -> tuple[set[str], set[str | int | float]]:
    """The keys not shaped like an option, and the long values, anywhere in ``written``."""
    keys: set[str] = set()
    values: set[str | int | float] = set()
    if isinstance(written, dict):
        keys |= {key for key in written if not _OPTION_SHAPE.fullmatch(key)}
    if isinstance(written, dict | list):
        for inner in written.values() if isinstance(written, dict) else written:
            more_keys, more_values = _parts(inner)
            keys, values = keys | more_keys, values | more_values
    elif isinstance(written, (str, int, float)) and len(str(written)) >= _HIDDEN_FROM:
        values.add(written)
    return keys, values


def _shape_problem(names: list[str], *, secret: bool) -> str | None:
    """What is wrong with the routers a profile names, whatever the switch: one key, for one decider."""
    keyed = [name for name in names if name in KEYED_ROUTERS]
    if any(name != name.strip() for name in names):
        return MSG_PROFILE_NAME_SPACES
    if FALLBACK_ROUTER_NAME in names and not registered(FALLBACK_ROUTER_NAME):
        return MSG_PROFILE_NESTED
    if len(keyed) > 1:
        return MSG_PROFILE_TWO_KEYED
    if keyed and not secret:
        return MSG_PROFILE_NO_SECRET
    if secret and not keyed:
        return MSG_PROFILE_SECRET_UNUSED
    return None


def router_arguments(router: str, options: dict[str, JsonValue], secret: str | None) -> dict[str, Any]:
    """``router`` and ``router_config``, the network decider given ``secret`` and each priced one held first.

    A network router whose ``decision_cost_usd`` is above zero is built inside :data:`PRICED_ROUTER`.
    """
    config: dict[str, Any] = copy.deepcopy(options)
    price = config.pop(PRICE, None)
    if router in KEYED_ROUTERS:
        config[_KEY] = secret
    elif router == FALLBACK_ROUTER_NAME and not registered(router) and isinstance(config.get(MEMBERS), list):
        config[MEMBERS] = [_keyed_member(member, secret) for member in config[MEMBERS]]
    if not _held(router, price):
        return {"router": router, "router_config": config}
    return {"router": PRICED_ROUTER, "router_config": {INNER: router, INNER_CONFIG: config, PRICE: price}}


def members(router: str, options: dict[str, JsonValue]) -> list[tuple[str, JsonValue]]:
    """Each router the profile runs, with the price its options declare: itself, or a fallback's members."""
    if router != FALLBACK_ROUTER_NAME or registered(router):
        return [(router, options.get(PRICE))]
    listed = options.get(MEMBERS)
    if not isinstance(listed, list):
        return [(_UNREADABLE, None)]
    return [_member(one) for one in listed]


def priced(price: JsonValue) -> bool:
    """Whether ``price`` declares what a decision costs: a finite number, 0 or more, not a flag or a string."""
    return isinstance(price, int | float) and not isinstance(price, bool) and 0 <= price <= sys.float_info.max


def _held(router: JsonValue, price: JsonValue) -> bool:
    """Whether ``router`` asks a decider for a price: a network router priced above zero.

    The library's own ``fallback`` is not one, as each member is held apart; one an application registered is.
    """
    if not isinstance(router, str) or is_local(router):
        return False
    network = router != FALLBACK_ROUTER_NAME or registered(router)
    return network and priced(price) and cast(float, price) > 0


def _member(member: JsonValue) -> tuple[str, JsonValue]:
    if isinstance(member, str):
        return member, None
    if isinstance(member, dict) and isinstance(member.get(NAME), str):
        return str(member[NAME]), member.get(PRICE)
    return _UNREADABLE, None


def _keyed_member(member: Any, secret: str | None) -> Any:
    """A fallback member given the key when it is a network decider that takes one, and held first when priced."""
    if isinstance(member, str) and member in KEYED_ROUTERS:
        return {NAME: member, _KEY: secret}
    if not isinstance(member, dict):
        return member
    built = {name: value for name, value in member.items() if name not in (NAME, PRICE)}
    built = {**built, _KEY: secret} if member.get(NAME) in KEYED_ROUTERS else built
    if not _held(member.get(NAME), member.get(PRICE)):
        return {NAME: member.get(NAME), **built}
    return {NAME: PRICED_ROUTER, INNER: member.get(NAME), INNER_CONFIG: built, PRICE: member.get(PRICE)}
