"""Shared voluptuous validators for the services and websocket commands.

``finite_float`` accepts any finite number and refuses NaN and both infinities. Use it
in place of ``vol.Range`` with infinite bounds. The schema library (probatio) compiles
a schema to generated code after a warm-up count of calls. That code writes the name
bare ``inf`` for an infinite bound, so each later call fails with a
``NameError`` until Home Assistant restarts. A plain function has no such constant.
"""

from __future__ import annotations

import math
from typing import Any

import voluptuous as vol


def finite_float(value: Any) -> float:
    """Return ``value`` as a float, and refuse NaN and the infinities.

    The text "nan" and "inf" pass ``vol.Coerce(float)``, so the check is here.
    """
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise vol.CoerceInvalid("expected float") from None
    # The messages are the ones that ``vol.Range`` gave with open infinite bounds.
    if not number > -math.inf:
        raise vol.RangeInvalid("value must be higher than -inf")
    if not number < math.inf:
        raise vol.RangeInvalid("value must be lower than inf")
    return number
