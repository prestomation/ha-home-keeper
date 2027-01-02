"""Doubles shared by the unit suites that drive HA-coupled modules.

Only what genuinely coincides between suites lives here. A fake with one caller
stays in the file that uses it, and a suite that needs an extra attribute or an
extra method subclasses the shared shape rather than widening it — a double
carrying warts for a suite that never touches them is harder to read than two
honest ones.

What that leaves shared, and who shares it:

* :class:`FakeTaskSnapshotStore` — ``get_tasks()`` handing back a *copy*
  (``test_coordinator_purge``, ``test_notifier_blocking``).
* :class:`FakeSyncStore`, :class:`FakeSyncCoordinator`,
  :class:`FakeTodoServices`, :class:`FakeTodoHass` — the harness both to-do
  sync drivers run against (``test_shopping_sync``, ``test_todo_list_sync``).

Deliberately *not* here: ``test_device_heal``'s registry/store doubles (a
device-registry vocabulary nothing else speaks), ``test_todo``'s store (the
entity reads one task at a time and completes without an origin, so it shares no
method with the drivers' store), and the per-suite hass/entry/bus doubles that
have a single caller each.
"""

from __future__ import annotations

import importlib
import types


class FakeTaskSnapshotStore:
    """A task table whose ``get_tasks()`` hands back a **copy**.

    The copy is the contract rather than an incidental detail:
    ``coordinator.py``'s purge deletes tasks while walking what ``get_tasks()``
    returned, which would raise on the live dict.
    """

    def __init__(self, tasks: dict) -> None:
        self._tasks = tasks

    def get_tasks(self) -> dict:
        return dict(self._tasks)


class FakeSyncStore:
    """The slice of ``store.py`` both to-do sync drivers touch.

    Tasks are handed out live here (the drivers only read them) and a completion
    records its origin, which is what proves a tick-off travelled inbound from
    somebody's list rather than from the panel. ``complete_error`` is how a test
    makes Home Keeper refuse a completion, and ``snooze_error`` a snooze.

    Each driver persists its own bookkeeping and reads that of the other one. Both
    share what they learned about the lists. :attr:`writes` counts the real changes.
    """

    def __init__(self, tasks: dict | None = None) -> None:
        self._tasks = tasks or {}
        self.completed: list[tuple[str, str | None]] = []
        self.complete_error: Exception | None = None
        self.snoozed: list[tuple[str, object, str | None]] = []
        self.snooze_error: Exception | None = None
        self.writes = 0
        self._shopping: dict = {}
        self._todo_list_items: dict = {}
        self._todo_lists: dict = {}

    def get_tasks(self) -> dict:
        return self._tasks

    def get_assets(self) -> dict:
        return {}

    def get_shopping_items(self) -> dict:
        return self._shopping

    def get_todo_list_items(self) -> dict:
        return self._todo_list_items

    def get_todo_lists(self) -> dict:
        return self._todo_lists

    async def async_set_shopping_items(self, items, lists) -> bool:
        if items == self._shopping and lists == self._todo_lists:
            return False
        self._shopping, self._todo_lists = items, lists
        self.writes += 1
        return True

    async def async_set_todo_list_items(self, items, lists) -> bool:
        if items == self._todo_list_items and lists == self._todo_lists:
            return False
        self._todo_list_items, self._todo_lists = items, lists
        self.writes += 1
        return True

    async def complete_task(self, task_id, completed_at=None, *, origin=None):
        if self.complete_error is not None:
            raise self.complete_error
        self.completed.append((task_id, origin))
        self.completed_at = completed_at
        self._tasks.pop(task_id, None)
        return {}

    async def snooze_task(self, task_id, until, *, origin=None):
        if self.snooze_error is not None:
            raise self.snooze_error
        self.snoozed.append((task_id, until, origin))
        self._tasks[task_id]["next_due"] = until.isoformat()
        return self._tasks[task_id]


class FakeCallLater:
    """Stands in for ``async_call_later``: keeps each call, and runs it on demand."""

    def __init__(self) -> None:
        self.waiting: list = []
        self.delays: list[float] = []

    def __call__(self, hass, delay, action):
        self.delays.append(delay)
        self.waiting.append(action)
        return lambda: self.waiting.remove(action)

    async def fire(self) -> None:
        waiting, self.waiting = self.waiting, []
        for action in waiting:
            await action(None)


def questions() -> types.ModuleType:
    """``todo_questions.py``, with an issue registry of our own as its ``ir``."""
    module = importlib.import_module("hk.todo_questions")
    if not isinstance(module.ir, FakeIssues):
        module.ir = FakeIssues()
    return module


class FakeSyncCoordinator:
    """The coordinator a to-do sync driver settles through."""

    def __init__(self, store) -> None:
        self.store = store
        self.settles = 0
        self.refreshes = 0
        self.gone_questions = questions().GoneQuestions()

    async def async_settle_buy_tasks(self) -> None:
        self.settles += 1
        # A store that keeps real completions also loses the reminder that was bought.
        getattr(self.store, "retire_bought", lambda: None)()

    async def async_request_refresh(self) -> None:
        self.refreshes += 1


class FakeTodoServices:
    """Records ``todo.*`` calls and answers ``get_items`` from canned lists."""

    def __init__(self, lists):
        self._lists = lists
        self.calls: list[tuple[str, dict]] = []
        # Reads are counted separately from writes: "did this pass touch a to-do
        # list at all" is its own claim, and a test that only watched writes
        # would pass whether or not the read gate worked.
        self.reads: list[str] = []
        self.fail: set[str] = set()
        self.get_items_error: Exception | None = None
        # Each list that was asked for a new answer. *on_refresh* is what its entity
        # does then. It gives ``False`` when the update failed with no error.
        self.refreshes: list[str] = []
        self.on_refresh = lambda _entity_id: True
        self.state_of = lambda _entity_id: None

    async def async_call(self, domain, service, data, blocking=False, **kwargs):
        if (domain, service) == ("homeassistant", "update_entity"):
            self.refreshes.append(data["entity_id"])
            if self.on_refresh(data["entity_id"]):
                self.state_of(data["entity_id"]).last_reported += 1
            return None
        assert domain == "todo"
        if service == "get_items":
            self.reads.append(data["entity_id"])
            if self.get_items_error is not None:
                raise self.get_items_error
            entity_id = data["entity_id"]
            return {entity_id: {"items": list(self._lists.get(entity_id, []))}}
        self.calls.append((service, data))
        if service in self.fail:
            raise RuntimeError(f"{service} refused")
        return None


class FakeTodoHass:
    """The ``hass`` surface both to-do sync drivers reach for.

    ``_states`` is left empty for the subclass in each suite to fill: what a list
    advertises in ``supported_features`` is the thing those suites vary, and only
    the to-do list sync models an entity going ``unavailable``.
    """

    def __init__(self, lists) -> None:
        self.services = FakeTodoServices(lists)
        self._states: dict[str, object] = {}
        self.services.state_of = lambda entity_id: self._states[entity_id]
        self.tasks: list = []
        # The shopping sync formats amounts in the household's language.
        self.config = types.SimpleNamespace(language="en")

    @property
    def states(self):
        return types.SimpleNamespace(get=self._states.get)

    def async_create_task(self, coro) -> None:
        self.tasks.append(coro)
        coro.close()


class FakeIssues:
    """The issue registry: the repair issues that the user can see, by id."""

    IssueSeverity = types.SimpleNamespace(WARNING="warning")

    def __init__(self) -> None:
        self.open: dict[str, dict] = {}
        # Home Assistant hides an ignored issue until it is deleted.
        self.ignored: set[str] = set()

    def async_create_issue(self, _hass, domain, issue_id, **issue) -> None:
        assert domain == "home_keeper"
        self.open[issue_id] = issue

    def async_delete_issue(self, _hass, domain, issue_id) -> None:
        assert domain == "home_keeper"
        self.open.pop(issue_id, None)
        self.ignored.discard(issue_id)
