"""Each kind of completion action, against the real entity of Home Assistant (#660)."""

from __future__ import annotations

from typing import Any

import pytest
from homeassistant.components.button import ButtonEntity
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry

from custom_components.home_keeper import action_runner
from custom_components.home_keeper.const import DOMAIN

from .action_home import (
    BUTTON,
    COUNTER,
    HELPER,
    INPUT_BUTTON,
    SCRIPT,
    ActionHome,
)


@pytest.fixture
def hk_store() -> dict[str, Any]:
    return {"tasks": {}, "assets": {}}


@pytest.fixture
async def home(hass: HomeAssistant, hk) -> ActionHome:
    home = ActionHome(hass, hk)
    await home.set_up_helpers()
    return home


class VacuumReset(ButtonEntity):
    """A button of an integration. *error* makes the press fail."""

    _attr_name = "Vacuum reset"
    _attr_should_poll = False

    def __init__(self, error: Exception | None = None) -> None:
        self.error, self.presses = error, 0

    async def async_press(self) -> None:
        if self.error is not None:
            raise self.error
        self.presses += 1


async def _add_button(hass: HomeAssistant, error: Exception | None = None):
    button = VacuumReset(error)
    await hass.data["button"].async_add_entities([button])
    await hass.async_block_till_done()
    assert button.entity_id == BUTTON
    return button


async def test_done_turns_a_helper_off_after_10_seconds(home: ActionHome) -> None:
    task_id = await home.add(HELPER)
    ts = await home.done(task_id)
    assert home.outcome(task_id) == ("waiting", None)
    await home.wait(9)
    assert (home.state(HELPER), home.calls) == ("on", [])

    await home.wait(2)

    assert home.state(HELPER) == "off"
    assert home.calls == [("input_boolean", "turn_off")]
    assert home.outcome(task_id) == ("done", None)
    (event,) = home.finished()
    assert event["task_id"] == task_id
    assert event["completed_at"] == ts
    assert event["action_entity_id"] == HELPER
    assert (event["result"], event["error"], event["message"]) == ("done", None, None)


async def test_done_resets_a_counter(home: ActionHome, hass: HomeAssistant) -> None:
    await hass.services.async_call(
        "counter", "increment", {"entity_id": COUNTER}, blocking=True
    )
    assert home.state(COUNTER) == "4"
    task_id = await home.add(COUNTER)
    await home.done(task_id)
    await home.wait(11)
    assert home.state(COUNTER) == "3"
    assert home.outcome(task_id) == ("done", None)


async def test_done_presses_an_input_button(home: ActionHome) -> None:
    before = home.state(INPUT_BUTTON)
    task_id = await home.add(INPUT_BUTTON)
    await home.done(task_id)
    await home.wait(11)
    assert home.state(INPUT_BUTTON) != before
    assert home.outcome(task_id) == ("done", None)


async def test_done_presses_a_button(home: ActionHome, hass: HomeAssistant) -> None:
    button = await _add_button(hass)
    task_id = await home.add(BUTTON)
    await home.done(task_id)
    await home.wait(11)
    assert button.presses == 1
    assert home.outcome(task_id) == ("done", None)


async def test_done_runs_a_script_with_the_task(
    home: ActionHome, hass: HomeAssistant
) -> None:
    runs: list[dict[str, Any]] = []
    hass.bus.async_listen("script_started", lambda event: runs.append(event.data))
    task_id = await home.add(SCRIPT)
    await home.done(task_id)
    await home.wait(11)
    assert home.state(HELPER) == "off"
    assert len(runs) == 1
    assert home.outcome(task_id) == ("done", None)


async def test_a_script_gets_the_task_as_variables(hass: HomeAssistant, hk) -> None:
    home = ActionHome(hass, hk)
    event_data = {key: f"{{{{ {key} }}}}" for key in ("task_id", "task_name")}
    event_data["at"] = "{{ completed_at }}"
    await home.set_up_helpers(
        {"reset_all": {"sequence": [{"event": "probe", "event_data": event_data}]}}
    )
    seen: list[dict[str, Any]] = []
    hass.bus.async_listen("probe", lambda event: seen.append(dict(event.data)))
    task_id = await home.add(SCRIPT)
    ts = await home.done(task_id)
    await home.wait(11)
    assert seen[0]["task_id"] == task_id
    assert seen[0]["task_name"] == "Clean the filter"
    assert str(seen[0]["at"])[:10] == ts[:10]


async def test_a_renamed_script_still_runs(
    home: ActionHome, hass: HomeAssistant
) -> None:
    """Home Assistant keeps the old key as the name of the service of the script."""
    task_id = await home.add(SCRIPT)
    er.async_get(hass).async_update_entity(SCRIPT, new_entity_id="script.renamed")
    await home.settle()
    action = home.store.get_task(task_id)["completion_action"]
    assert action == {"entity_id": "script.renamed"}
    await home.done(task_id)
    await home.wait(11)
    assert home.outcome(task_id) == ("done", None)
    assert home.state(HELPER) == "off"


async def test_a_press_that_raises_is_a_failure(
    home: ActionHome, hass: HomeAssistant
) -> None:
    await _add_button(hass, HomeAssistantError("The vacuum is offline"))
    task_id = await home.add(BUTTON)
    await home.done(task_id)
    await home.wait(11)
    assert home.outcome(task_id) == ("failed", "error")
    assert home.result(task_id)["message"] == "The vacuum is offline"
    assert home.finished()[0]["message"] == "The vacuum is offline"


@pytest.mark.parametrize("entity_id", [HELPER, COUNTER, INPUT_BUTTON, SCRIPT, BUTTON])
async def test_an_entity_that_is_gone_is_a_failure(
    home: ActionHome, hass: HomeAssistant, entity_id: str
) -> None:
    """Home Assistant raises no error for a call to an entity that is not there."""
    if entity_id == BUTTON:
        await _add_button(hass)
    task_id = await home.add(entity_id)
    home.remove(entity_id)
    await home.settle()
    await home.done(task_id)
    await home.wait(11)
    assert home.calls == []
    assert home.outcome(task_id) == ("failed", "missing")
    assert home.finished()[0]["error"] == "missing"


@pytest.mark.parametrize("entity_id", [HELPER, COUNTER, INPUT_BUTTON, SCRIPT, BUTTON])
async def test_an_entity_that_is_unavailable_is_a_failure(
    home: ActionHome, hass: HomeAssistant, entity_id: str
) -> None:
    if entity_id == BUTTON:
        await _add_button(hass)
    task_id = await home.add(entity_id)
    hass.states.async_set(entity_id, "unavailable")
    await home.done(task_id)
    await home.wait(11)
    assert home.calls == []
    assert home.outcome(task_id) == ("failed", "unavailable")


@pytest.mark.parametrize(
    ("entity_id", "service"),
    [
        (HELPER, "input_boolean.turn_off"),
        (COUNTER, "counter.reset"),
        (INPUT_BUTTON, "input_button.press"),
        (BUTTON, "button.press"),
    ],
)
async def test_an_action_that_home_assistant_removed_is_a_failure(
    home: ActionHome, hass: HomeAssistant, entity_id: str, service: str
) -> None:
    if entity_id == BUTTON:
        await _add_button(hass)
    hass.services.async_remove(*service.split("."))
    task_id = await home.add(entity_id)
    await home.done(task_id)
    await home.wait(11)
    assert home.outcome(task_id) == ("failed", "unknown_action")
    assert home.result(task_id)["message"] == service


@pytest.mark.parametrize("entity_id", [HELPER, COUNTER, INPUT_BUTTON])
async def test_a_call_with_no_effect_is_a_failure(
    home: ActionHome, hass: HomeAssistant, entity_id: str
) -> None:
    """The call returns, but the entity does not change."""
    await hass.services.async_call(
        "counter", "increment", {"entity_id": COUNTER}, blocking=True
    )
    domain = entity_id.partition(".")[0]
    service = {"input_boolean": "turn_off", "counter": "reset"}.get(domain, "press")

    async def nothing(_call: Any) -> None:
        return None

    hass.services.async_register(domain, service, nothing)
    task_id = await home.add(entity_id)
    await home.done(task_id)
    await home.wait(11)
    assert home.outcome(task_id) == ("failed", "no_change")


async def test_a_call_with_no_answer_ends_after_30_seconds(
    home: ActionHome, hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    from custom_components.home_keeper import action_runner

    assert action_runner.CALL_TIMEOUT_S == 30
    monkeypatch.setattr(action_runner, "CALL_TIMEOUT_S", 0.05)

    async def never(_call: Any) -> None:
        await asyncio.Event().wait()

    hass.services.async_register("input_boolean", "turn_off", never)
    task_id = await home.add(HELPER)
    await home.done(task_id)
    await home.wait(11)
    assert home.outcome(task_id) == ("failed", "timeout")


async def test_a_home_keeper_button_is_refused(
    home: ActionHome, hass: HomeAssistant
) -> None:
    """The Done button of a task as its action would complete it again and again."""
    er.async_get(hass).async_get_or_create(
        "button", "home_keeper", "probe", suggested_object_id="own_done"
    )
    with pytest.raises(ServiceValidationError):
        await home.add("button.own_done")
    task_id = await home.add(None)
    with pytest.raises(ServiceValidationError):
        await home.call(
            "update_task",
            task_id=task_id,
            completion_action={"entity_id": "button.own_done"},
        )


@pytest.mark.parametrize(
    "value",
    [
        {"entity_id": "light.kitchen"},
        {"entity_id": "button"},
        {"entity_id": "button."},
        {"entity_id": HELPER, "action": "turn_on"},
        {"entity_id": 3},
    ],
)
async def test_a_value_that_is_not_correct_is_refused(home: ActionHome, value) -> None:
    with pytest.raises(ServiceValidationError):
        await home.call("add_task", name="x", interval=1, completion_action=value)


@pytest.mark.parametrize(
    "traces",
    [None, {}, {"script.reset_all": {}}, {"script.reset_all": 3}],
)
async def test_a_script_with_no_trace_counts_as_done(
    home: ActionHome, hass: HomeAssistant, traces
) -> None:
    """A user can turn the traces off, and they are not a public interface."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setitem(hass.data, "trace", traces)
        assert action_runner._script_stop(hass, "reset_all", "run") is None


async def test_the_trace_of_home_assistant_2026_1(
    home: ActionHome, hass: HomeAssistant
) -> None:
    """That version has a plain map of traces for each script."""

    class Trace:
        context = Context(id="run")

        def as_extended_dict(self) -> dict[str, Any]:
            return {"script_execution": "cancelled"}

    with pytest.MonkeyPatch.context() as patch:
        patch.setitem(hass.data, "trace", {"script.reset_all": {"1": Trace()}})
        stop = action_runner._script_stop(hass, "reset_all", "run")
        assert stop == ("stopped", None)
        assert action_runner._script_stop(hass, "reset_all", "other") is None


async def test_the_form_and_an_import_refuse_the_same_entities(
    home: ActionHome, hass: HomeAssistant
) -> None:
    """1 rule says which entities are of Home Keeper, also if no entry owns them."""
    registry = er.async_get(hass)
    other = MockConfigEntry(domain="vacuum_brand")
    other.add_to_hass(hass)
    for key, platform, entry in (
        ("own", DOMAIN, home.entry),
        ("left_over", DOMAIN, None),
        ("foreign", "vacuum_brand", other),
    ):
        registry.async_get_or_create("button", platform, key, config_entry=entry)
    own = {
        entity_id
        for entity_id in registry.entities
        if action_runner.is_own_entity(hass, entity_id)
    }
    assert action_runner.own_entities(hass) == own
    assert {"button.home_keeper_own", "button.home_keeper_left_over"} <= own
    assert "button.vacuum_brand_foreign" not in own
