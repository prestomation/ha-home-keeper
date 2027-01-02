"""An edit that changes no field writes nothing (#467 audit, S3 and R2).

Each save writes the whole storage document. An automation that sends the same
``update_task`` or ``update_asset`` on a schedule must not write the store, and must
not fire an event. The harness is ``test_store_consumable.py``'s: a fake ``Store``
and a fake ``hass``.
"""

from __future__ import annotations

from test_store_consumable import _asset, _run, _task, store  # noqa: F401

EVENT_TASK_UPDATED = "home_keeper_task_updated"
EVENT_ASSET_UPDATED = "home_keeper_asset_updated"


# ── S3: update_task ─────────────────────────────────────────────────────────────
def test_an_update_task_with_the_stored_values_does_not_save(store):  # noqa: F811
    task = _task(store, notes="Check the seal.")
    saves = store._store.saves

    result = _run(store.update_task(task["id"], {"notes": "Check the seal."}))

    assert store._store.saves == saves
    assert store._hass.bus.fired == []
    assert result == task
    assert store._tasks[task["id"]] == task


def test_an_empty_update_task_does_not_save(store):  # noqa: F811
    task = _task(store)
    saves = store._store.saves
    _run(store.update_task(task["id"], {}))
    assert store._store.saves == saves
    assert store._hass.bus.fired == []


def test_an_update_task_that_changes_a_field_saves_once(store):  # noqa: F811
    task = _task(store, notes="Check the seal.")
    saves = store._store.saves

    result = _run(store.update_task(task["id"], {"notes": "Check the hose."}))

    assert store._store.saves == saves + 1
    assert result["notes"] == "Check the hose."
    assert store._tasks[task["id"]]["notes"] == "Check the hose."
    [event] = store._hass.bus.of(EVENT_TASK_UPDATED)
    assert event["changed_fields"] == ["notes"]


def test_a_problem_note_that_is_not_mirrored_yet_still_saves(store):  # noqa: F811
    """The note mirror is part of the document, so a new mirror entry is a change."""
    task = _task(store, notes="Call the plumber.")
    task["source"] = {"problem_sensor": {"entity_id": "binary_sensor.leak"}}
    store._problem_notes.pop("binary_sensor.leak", None)
    saves = store._store.saves

    _run(store.update_task(task["id"], {"notes": "Call the plumber."}))

    assert store._problem_notes["binary_sensor.leak"] == "Call the plumber."
    assert store._store.saves == saves + 1
    assert store._hass.bus.fired == []


def test_the_steps_of_a_problem_task_come_back_with_its_next_mirror(store):  # noqa: F811
    entity = "binary_sensor.leak"
    eligible = {entity: {"name": "Leak", "is_problem": True}}

    def sync(sensors):
        _run(store.reconcile_problem_sensor_tasks(sensors, config_entry_id="e1"))
        return list(store._tasks.values())

    (task,) = sync(eligible)
    steps = [{"id": "a", "text": "Close the valve"}, {"text": "Dry", "indent": 1}]
    updated = _run(store.update_task(task["id"], {"steps": steps}))
    _run(store.check_step(task["id"], "a", True))
    assert sync({}) == []
    # After a restart too.
    document = store._store.data
    _run(store.load())
    assert document["problem_steps"].keys() == {entity}
    (again,) = sync(eligible)
    assert again["id"] != task["id"]
    assert again["steps"] == updated["steps"]
    saves = store._store.saves
    _run(store.update_task(again["id"], {"steps": updated_steps(again)}))
    assert store._store.saves == saves
    _run(store.async_rename_problem_sensor(entity, "binary_sensor.new"))
    assert store._store.data["problem_steps"].keys() == {"binary_sensor.new"}
    _run(store.async_remove())
    assert store._problem_steps == {}


def test_an_undo_puts_back_the_steps_of_the_latest_entry_only(store):  # noqa: F811
    """At 1 instant, a skip is before a completion."""
    at, older = "2026-03-02T00:00:00+00:00", "2026-03-01T00:00:00+00:00"

    def undo(log, entries):
        task = _task(store, steps=[{"id": "a", "text": "Drain"}])
        entry = {"ts": at, "steps_checked": ["a"], "steps_total": 1}
        task.update(completions=[], skips=[], last_completed=None)
        task.update(entries)
        task[log] = [entry]
        if task["completions"]:
            task["last_completed"] = task["completions"][0]["ts"]
        name = "delete_completion" if log == "completions" else "delete_skip"
        _run(getattr(store, name)(task["id"], at))
        (step,) = store._tasks[task["id"]]["steps"]
        return step["done"]

    assert undo("skips", {"completions": [{"ts": older}]}) is True
    assert undo("skips", {"completions": [{"ts": at}]}) is False
    assert undo("completions", {"skips": [{"ts": at}]}) is True


def updated_steps(task: dict) -> list[dict]:
    """The steps as the editor sends them."""
    return [{k: v for k, v in s.items() if k != "done"} for s in task["steps"]]


# ── R2: update_asset ────────────────────────────────────────────────────────────
def test_an_update_asset_with_the_stored_values_does_not_save(store):  # noqa: F811
    asset = _asset(store, notes="Noise notes")
    saves = store._store.saves

    result = _run(store.update_asset(asset["id"], {"notes": "Noise notes"}))

    assert store._store.saves == saves
    assert store._hass.bus.fired == []
    assert result == asset
    assert store._assets[asset["id"]] == asset


def test_an_update_asset_that_changes_a_field_saves_once(store):  # noqa: F811
    asset = _asset(store, notes="Noise notes")
    saves = store._store.saves

    result = _run(store.update_asset(asset["id"], {"notes": "New notes"}))

    assert store._store.saves == saves + 1
    assert result["notes"] == "New notes"
    [event] = store._hass.bus.of(EVENT_ASSET_UPDATED)
    assert event["changed_fields"] == ["notes"]


# ── C9: archive and restore ─────────────────────────────────────────────────────
def test_archive_of_an_archived_appliance_does_not_save(store):  # noqa: F811
    asset = _asset(store)
    _run(store.archive_asset(asset["id"]))
    stamp = asset["archived_at"]
    saves = store._store.saves
    fired = len(store._hass.bus.fired)

    _run(store.archive_asset(asset["id"]))

    assert store._store.saves == saves
    assert len(store._hass.bus.fired) == fired
    assert store._assets[asset["id"]]["archived_at"] == stamp


def test_restore_of_an_appliance_that_is_not_archived_does_not_save(store):  # noqa: F811
    asset = _asset(store)
    saves = store._store.saves

    result = _run(store.restore_asset(asset["id"]))

    assert result == asset
    assert store._store.saves == saves
    assert store._hass.bus.fired == []


def test_restore_of_an_archived_appliance_saves_once(store):  # noqa: F811
    asset = _asset(store)
    _run(store.archive_asset(asset["id"]))
    saves = store._store.saves

    _run(store.restore_asset(asset["id"]))

    assert store._assets[asset["id"]]["archived_at"] is None
    assert store._store.saves == saves + 1
    assert [name for name, _ in store._hass.bus.fired] == [
        "home_keeper_asset_archived",
        "home_keeper_asset_restored",
    ]
