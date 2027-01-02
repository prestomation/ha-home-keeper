"""Values that the entities share while the coordinator updates them.

1 update of the coordinator writes the state of each entity, 1 after the other, in the
same step of the event loop. Some values need a full walk over the tasks, and Home
Assistant or more than 1 entity reads them more than once. Here, the first read in an
update makes the value, and the other reads get the same one.

No value stays after the update, because the store changes the tasks in place. A read
outside an update always makes the value again.

Pure: this module imports nothing from Home Assistant.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any, TypeVar

_T = TypeVar("_T")


class PassMemo:
    """Keeps each value from its first read to the end of the update."""

    def __init__(self) -> None:
        self._values: dict[str, Any] | None = None

    @contextmanager
    def during_pass(self) -> Iterator[None]:
        """Share the values made in this block.

        An update can start in another one, after a change of the tasks. So the inner
        one starts with no values, and the outer one goes on with none.
        """
        nested = self._values is not None
        self._values = {}
        try:
            yield
        finally:
            self._values = {} if nested else None

    def once(self, key: str, make: Callable[[], _T]) -> _T:
        """The value for *key*: from this update if it is there, else from *make*."""
        if self._values is None:
            return make()
        if key not in self._values:
            self._values[key] = make()
        value: _T = self._values[key]
        return value
