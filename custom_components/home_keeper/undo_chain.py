"""The values that a completion replaced, kept right when an older entry goes.

A completion resets a value: the start of a meter, or the date that a part was last
replaced. Its log entry keeps the value from before it, so an undo can put it back.
The entries make a chain, because each one replaced the value of the entry before it.

When the user deletes or moves an entry in the middle, the entry after it still keeps
the value of the entry that is gone. The functions here close the chain again, so that
"undo all of them" always gives the state of "never done", in any order.

Pure: this module knows no task, no part and no Home Assistant.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any


@dataclass
class Link:
    """1 entry that reset the value: when, from what, and to what.

    *at* is a moment, or a tuple that starts with one. It gives the order of the links.
    """

    at: Any
    before: Any
    after: Any


def remove(links: Iterable[Link], removed: Link) -> None:
    """Close the chain after *removed* went. *links* are the entries that stay.

    Only the next entry changes, and only when it replaced the value of *removed*. A
    different value there is one that the user set between the 2 entries, so it stays.
    """
    later = [link for link in links if link.at > removed.at]
    if later:
        following = min(later, key=lambda link: link.at)
        if following.before == removed.after:
            following.before = removed.before


def correct(links: Iterable[Link], at: Any, old: Any, new: Any) -> None:
    """Close the chain after the entry at *at* set *new* and not *old*.

    Only the next entry changes, by the same rule as :func:`remove`.
    """
    remove(links, Link(at=at, before=new, after=old))


def move(links: Iterable[Link], old: Link, new: Link, current: Any) -> Any:
    """Close the chain after the entry *old* became *new*, and return the value of now.

    *links* are the other entries, and *current* is the value before the move. A move
    that keeps the order changes only what the next entry replaced. Any other move is an
    undo at the old time and a completion at the new one, so *new* gets its own
    ``before``.
    """
    chain = sorted(links, key=lambda link: link.at)
    was = sum(link.at < old.at for link in chain)
    place = sum(link.at < new.at for link in chain)
    value = new.after if was == place else old.before
    if was < len(chain):
        if chain[was].before == old.after:
            chain[was].before = value
    elif current == old.after:
        current = value
    if was == place:
        return current
    if place < len(chain):
        new.before, chain[place].before = chain[place].before, new.after
        return current
    new.before = current
    return new.after
