"""The question to the user about a to-do list whose lines are all gone.

Home Keeper cannot tell a person who checked off all of them from a list that lost its
items (``todo_gone.py``). So a repair issue asks. There is 1 issue for each list, also
when both syncs have lines on it. ``repairs.py`` shows the answers.
"""

from __future__ import annotations

import re

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir

from .const import DOMAIN

# The translation key of the repair issue.
ISSUE_TASKS_GONE = "todo_list_tasks_gone"


def gone_issue_id(entity_id: str) -> str:
    """The id of the repair issue about 1 list."""
    return f"{ISSUE_TASKS_GONE}_{entity_id}"


def _plain(text: str) -> str:
    """*text* as 1 line of Markdown that shows as it is."""
    return re.sub(r"([\\`*_\[\]<>~#|])", r"\\\1", " ".join(text.split()))


class GoneQuestions:
    """The open questions of both syncs.

    They are not stored: after a restart, the marks in the bookkeeping of a sync bring a
    question back when a new answer of the list shows the same.
    """

    def __init__(self) -> None:
        # Sync, then list, then bookkeeping key: the name of the task.
        self._asked: dict[str, dict[str, dict[str, str]]] = {}

    def asked(self, sync: str, entity_id: str) -> frozenset[str]:
        """The keys of 1 sync in the question about a list."""
        return frozenset(self._asked.get(sync, {}).get(entity_id, ()))

    @callback
    def async_ask(
        self, hass: HomeAssistant, sync: str, gone: dict[str, dict[str, str]]
    ) -> None:
        """Ask about the lists in *gone*, and take back the old questions of this sync.

        A user can ignore the issue, and then the tasks have no answer. Home Assistant
        hides an ignored issue until it is deleted, so a new task in the question makes
        the issue again. Else check-offs would wait for an answer that nobody can give.
        """
        before = self._asked.get(sync, {})
        self._asked[sync] = gone
        for entity_id in sorted(before.keys() | gone.keys()):
            names = {
                name
                for lists in self._asked.values()
                for name in lists.get(entity_id, {}).values()
            }
            added = gone.get(entity_id, {}).keys() - before.get(entity_id, {}).keys()
            if added or not names:
                ir.async_delete_issue(hass, DOMAIN, gone_issue_id(entity_id))
            if not names:
                continue
            state = hass.states.get(entity_id)
            ir.async_create_issue(
                hass,
                DOMAIN,
                gone_issue_id(entity_id),
                data={"entity_id": entity_id},
                is_fixable=True,
                severity=ir.IssueSeverity.WARNING,
                translation_key=ISSUE_TASKS_GONE,
                translation_placeholders={
                    "list": state.name if state is not None else entity_id,
                    "tasks": "\n".join(f"- {_plain(name)}" for name in sorted(names)),
                },
            )
