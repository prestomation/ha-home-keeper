"""Deprecated input forms: 1 warning per form per Home Assistant run.

Each entry of ``DEPRECATIONS`` is an input form that still works, with the text that
names the form that replaces it. A later release removes the old form. To remove one,
search for its key: the key names every place that still accepts the form.

The set of warned keys lives for the Python process. An entry reload does not import
this module again, so a form warns 1 time for each start of Home Assistant, however
often an automation calls it.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any, Final

_LOGGER = logging.getLogger(__package__)

# The 1-link fields of the consumable link (#493). The ``parts`` list replaces them.
SERVICE_SINGLE_CONSUMABLE_LINK: Final = "service_set_task_consumable_single_link"
WS_SINGLE_CONSUMABLE_LINK: Final = "ws_set_task_consumable_single_link"

# The on/off key of a profile filter. ``buy_tasks`` with 3 choices replaces it.
FILTER_EXCLUDE_SHOPPING: Final = "profile_filter_exclude_shopping"

# The 2 options of the shopping list. The profile "Shopping" replaces them.
OPTIONS_SHOPPING_LIST: Final = "options_shopping_list"

# A profiles list from before the profile "Shopping" existed. It keeps the profile.
OPTIONS_PROFILES_WITHOUT_SHOPPING: Final = "options_profiles_without_shopping"

DEPRECATIONS: Final[dict[str, str]] = {
    SERVICE_SINGLE_CONSUMABLE_LINK: (
        "The asset_id, part_id and quantity fields of home_keeper.set_task_consumable "
        "are deprecated and will be removed in a later release. Send the `parts` list "
        "instead, for 1 part or more. Send `parts: []` to clear the links."
    ),
    WS_SINGLE_CONSUMABLE_LINK: (
        "The asset_id, part_id and quantity fields of the home_keeper/"
        "set_task_consumable websocket command are deprecated and will be removed in "
        "a later release. Send the `parts` list instead. Send `parts: []` to clear "
        "the links."
    ),
    FILTER_EXCLUDE_SHOPPING: (
        "The exclude_shopping key in the filter of a Home Keeper profile is deprecated "
        "and will be removed in a later release. Send `buy_tasks` instead: `include`, "
        "`exclude` or `only`."
    ),
    OPTIONS_SHOPPING_LIST: (
        "The shopping_list_entity and shopping_line_style options of Home Keeper are "
        "deprecated and will be removed in a later release. Send `profiles` instead: "
        "set the list and the text style in the `sync` block of a profile."
    ),
    OPTIONS_PROFILES_WITHOUT_SHOPPING: (
        "Home Keeper got a `profiles` list without the profile Shopping, and kept that "
        "profile. This is deprecated: a later release deletes the profile. To keep it, "
        "add it to the list. To delete it, send "
        '`shopping_list_entity: ""` in the same call.'
    ),
}

_warned: set[str] = set()


def warn_once(key: str) -> bool:
    """Log the warning of the deprecated form *key*, the first time only.

    Returns True when this call logged it. Raises ``KeyError`` for a key that is not
    in ``DEPRECATIONS``, so a typo cannot pass in silence.
    """
    message = DEPRECATIONS[key]
    if key in _warned:
        return False
    _warned.add(key)
    # Equivalent to warning(message): no text in DEPRECATIONS holds a "%".
    _LOGGER.warning("%s", message)  # pragma: no mutate
    return True


def warn_single_consumable_link(data: Mapping[str, Any], key: str) -> bool:
    """Warn once when a consumable-link call does not send the ``parts`` list.

    Every call without ``parts`` uses the old form: ``asset_id`` and ``part_id`` set a
    list of 1, and a call with neither clears the links.
    """
    if "parts" in data:
        return False
    return warn_once(key)


def warn_exclude_shopping(updates: Mapping[str, Any]) -> bool:
    """Warn once when a ``set_options`` call sends the old buy key with no new one.

    A caller that reads the profiles and sends them back sends both keys, and is quiet.
    """
    sent = updates.get("profiles")
    for profile in sent if isinstance(sent, (list, tuple)) else ():
        filt = profile.get("filter") if isinstance(profile, Mapping) else None
        if (
            isinstance(filt, Mapping)
            and "exclude_shopping" in filt
            and "buy_tasks" not in filt
        ):
            return warn_once(FILTER_EXCLUDE_SHOPPING)
    return False


def warn_shopping_options(updates: Mapping[str, Any]) -> bool:
    """Warn once when a ``set_options`` call sets the shopping list the old way.

    A caller that sends the profiles too knows the new form, and is quiet.
    """
    if "profiles" in updates or not (
        "shopping_list_entity" in updates or "shopping_line_style" in updates
    ):
        return False
    return warn_once(OPTIONS_SHOPPING_LIST)
