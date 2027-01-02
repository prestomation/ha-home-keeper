"""Architecture rules that the code must keep. Each one is easy to break by accident.

* **No reload for a data change.** A config entry reload makes every Home Keeper
  entity go ``unavailable`` and back, and holds the event loop for 1 long step. A
  change to tasks, parts or appliances adds or removes entities through
  ``entity.async_track_dynamic_entities``. Only the places in
  :data:`RELOAD_ALLOWED` may reload, each for its reason.
* **1 way to add entities.** A platform adds its entities through
  ``async_track_dynamic_entities``, so an entity of a task, a part or an appliance
  follows the data with no reload. Only the platforms in :data:`STATIC_PLATFORMS`,
  which have no such entity, call ``async_add_entities`` by hand.
* **1 place builds templates.** ``template_context`` builds every ``Template``, so
  each template gets the same context and the same cache (#653).
* **A Done or a Skip clears the steps.** A function that calls
  ``recurrence.apply_completion`` or ``recurrence.skip_occurrence`` also calls
  ``steps.clear_for_next_time``. Only the places in :data:`KEEPS_STEPS` do not (#658).

The rules are in ``.amazonq/rules/architecture.md``.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

COMPONENT = Path(__file__).resolve().parents[2] / "custom_components" / "home_keeper"

#: ``(module, function)`` that may reload the config entry, and why.
RELOAD_ALLOWED = {
    ("__init__.py", "_relocalize_on_language_change"): (
        "a new Home Assistant language renames the generated tasks, at setup"
    ),
    ("coordinator.py", "async_apply_options"): (
        "an options change that adds or removes the count and spend sensors"
    ),
    ("coordinator.py", "async_apply_entry_options"): (
        "the entry unloaded before its options listener ran"
    ),
    ("options.py", "async_set_options"): "an options write while no entry is loaded",
}

#: Platforms whose entities do not belong to a task, a part or an appliance.
STATIC_PLATFORMS = {
    "todo.py": "1 to-do list",
    "calendar.py": "1 calendar",
    "event.py": "1 event entity for all Home Keeper events",
}


#: ``(module, function)`` that records a completion and leaves the steps, and why.
KEEPS_STEPS = {
    ("transfer.py", "apply_history"): (
        "an import replays an old history, and the checks are of the job that is open"
    ),
    ("models.py", "build_task"): (
        "a last_completed on a new task is history from before the task"
    ),
}


def _modules() -> list[Path]:
    return sorted(COMPONENT.glob("*.py"))


def _real_name(name: str) -> str:
    """*name* without the renaming of the mutation gate.

    In its ``mutants/`` copy, mutmut keeps each function as ``x_<name>__mutmut_<n>``
    (``xǁ<class>ǁ<name>__mutmut_<n>`` for a method) beside a wrapper of the real name.
    """
    if "__mutmut_" not in name:
        return name
    name = name.split("__mutmut_")[0]
    return name.rsplit("ǁ", 1)[-1] if "ǁ" in name else name.removeprefix("x_")


def _functions(tree: ast.AST) -> dict[ast.AST, str]:
    """Each node, mapped to the name of the innermost function that holds it."""
    owner: dict[ast.AST, str] = {}

    def visit(node: ast.AST, name: str) -> None:
        for child in ast.iter_child_nodes(node):
            inner = (
                _real_name(child.name)
                if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef)
                else name
            )
            owner[child] = inner
            visit(child, inner)

    visit(tree, "<module>")
    return owner


def _calls(tree: ast.AST, attr: str) -> list[ast.Call]:
    return [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and (
            (isinstance(node.func, ast.Attribute) and node.func.attr == attr)
            or (isinstance(node.func, ast.Name) and node.func.id == attr)
        )
    ]


def test_only_the_allowed_places_reload_the_entry() -> None:
    found: set[tuple[str, str]] = set()
    for path in _modules():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        owner = _functions(tree)
        for attr in ("async_reload", "async_schedule_reload"):
            for call in _calls(tree, attr):
                found.add((path.name, owner[call]))
    unexpected = found - set(RELOAD_ALLOWED)
    assert not unexpected, (
        f"These reload the config entry: {sorted(unexpected)}. A data change adds "
        "or removes entities with async_track_dynamic_entities, not a reload. See "
        ".amazonq/rules/architecture.md."
    )
    # An entry for a place that no longer reloads is stale.
    assert set(RELOAD_ALLOWED) <= found, sorted(set(RELOAD_ALLOWED) - found)


def _platforms() -> list[Path]:
    from hk.const import PLATFORMS

    return [COMPONENT / f"{name}.py" for name in PLATFORMS]


@pytest.mark.parametrize("path", _platforms(), ids=lambda p: p.name)
def test_a_platform_adds_entities_through_the_tracker(path: Path) -> None:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    setup = next(
        node
        for node in tree.body
        if isinstance(node, ast.AsyncFunctionDef) and node.name == "async_setup_entry"
    )
    tracked = _calls(setup, "async_track_dynamic_entities")
    by_hand = _calls(setup, "async_add_entities")
    if path.name in STATIC_PLATFORMS:
        assert by_hand and not tracked, path.name
        return
    assert len(tracked) == 1, f"{path.name}: use async_track_dynamic_entities"
    assert by_hand == [], (
        f"{path.name} calls async_add_entities by hand. Pass the entities to "
        "async_track_dynamic_entities (static=... for the ones of no task, part "
        "or appliance)."
    )


def test_the_mutation_copy_names_read_as_the_real_names() -> None:
    assert _real_name("x_async_set_options__mutmut_12") == "async_set_options"
    assert _real_name("xǁHomeKeeperStoreǁ_save__mutmut_orig") == "_save"
    assert _real_name("async_set_options") == "async_set_options"


def test_every_static_platform_is_a_platform() -> None:
    assert set(STATIC_PLATFORMS) <= {path.name for path in _platforms()}


def test_only_template_context_builds_a_template() -> None:
    found = {
        path.name
        for path in _modules()
        if _calls(ast.parse(path.read_text(encoding="utf-8")), "Template")
    }
    assert found == {"template_context.py"}, (
        "Build a template with template_context (cached_template or ensure_valid), "
        f"not Template(...): {sorted(found - {'template_context.py'})}"
    )


def _callers(attr: str) -> set[tuple[str, str]]:
    found: set[tuple[str, str]] = set()
    for path in _modules():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        owner = _functions(tree)
        found |= {(path.name, owner[call]) for call in _calls(tree, attr)}
    return found


def test_only_done_starts_a_completion_action() -> None:
    """1 place records a run, and 1 place makes the call (#660).

    So an import, an undo, a move, a skip or a sync cannot start the action of a task.
    """
    assert _callers("new_result") == {("store.py", "_stamp_action")}
    assert _callers("_stamp_action") == {("store.py", "complete_task")}
    assert _callers("async_start_action") == {("action_runner.py", "_async_run")}
    assert _callers("_async_call") == {("action_runner.py", "_async_run")}
    assert _callers("_async_run") == {("action_runner.py", "_handle_due")}


def test_each_completion_path_clears_the_steps() -> None:
    clears: set[tuple[str, str]] = set()
    completes: set[tuple[str, str]] = set()
    for path in _modules():
        if path.name == "recurrence.py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        owner = _functions(tree)
        for attr in ("apply_completion", "skip_occurrence"):
            completes |= {(path.name, owner[call]) for call in _calls(tree, attr)}
        clears |= {
            (path.name, owner[call]) for call in _calls(tree, "clear_for_next_time")
        }
    assert completes - clears == set(KEEPS_STEPS), (
        "Call steps.clear_for_next_time after a Done or a Skip, so that the steps are "
        f"open for the next time: {sorted(completes - clears - set(KEEPS_STEPS))}"
    )
    # A call that is in no completion path would remove the checks of an open job.
    assert clears <= completes, sorted(clears - completes)
