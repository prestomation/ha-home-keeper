"""The repair notice of a completion action that cannot work (#660).

The notice must come before the next Done if Home Keeper can know the fault then, and
it must go away when the fault goes away.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any
from unittest.mock import patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component
from pytest_homeassistant.common import MockConfigEntry

from custom_components.home_keeper.action_repairs import ActionRepairs
from custom_components.home_keeper.const import DOMAIN

from .action_home import COUNTER, HELPER, INPUT_BUTTON, SCRIPT, SCRIPTS, ActionHome

MISSING = "completion_action_missing"
INVALID = "completion_action_script_invalid"
UNKNOWN = "completion_action_unknown_action"
NO_SERVICE = "completion_action_no_service"
ENTITY_ACTION = "completion_action_entity_action"

GONE_ACTION = {"action": "light.no_such_action"}


@pytest.fixture
def hk_store() -> dict[str, Any]:
    return {"tasks": {}, "assets": {}}


@pytest.fixture
async def home(hass: HomeAssistant, hk) -> ActionHome:
    home = ActionHome(hass, hk)
    await home.set_up_helpers()
    return home


async def _load_scripts(home: ActionHome, scripts: dict[str, Any]) -> None:
    """Give Home Assistant new scripts, as the script editor does."""
    with patch(
        "homeassistant.config.load_yaml_config_file",
        return_value={"script": scripts},
    ):
        await home.hass.services.async_call("script", "reload", blocking=True)
    await home.settle(background=False)


def _key(home: ActionHome, task_id: str) -> str | None:
    notice = home.notice(task_id)
    return notice.translation_key if notice else None


async def test_a_good_choice_has_no_notice(home: ActionHome) -> None:
    tasks = [await home.add(e) for e in (HELPER, COUNTER, INPUT_BUTTON, SCRIPT, None)]
    await home.wait(700)
    assert [_key(home, task_id) for task_id in tasks] == [None] * 5


@pytest.mark.parametrize("entity_id", [HELPER, COUNTER, INPUT_BUTTON, SCRIPT])
async def test_a_removed_entity_gives_a_notice_before_done(
    home: ActionHome, entity_id: str
) -> None:
    task_id = await home.add(entity_id, name="Clean [the] filter")
    home.remove(entity_id)
    await home.settle()
    await home.wait(50)
    assert home.notice(task_id) is None
    await home.wait(11)
    notice = home.notice(task_id)
    assert notice is not None
    assert notice.translation_key == MISSING
    assert notice.severity is ir.IssueSeverity.WARNING
    assert notice.translation_placeholders == {
        "task_name": "Clean [the] filter",
        "task": r"Clean \[the\] filter",
        "entity": entity_id,
        "task_url": f"/home-keeper/tasks/{task_id}",
    }


async def test_an_entity_that_comes_back_in_time_gives_no_notice(
    home: ActionHome, hass: HomeAssistant
) -> None:
    task_id = await home.add()
    hass.states.async_remove(HELPER)
    await home.settle()
    await home.wait(30)
    hass.states.async_set(HELPER, "on")
    await home.settle()
    await home.wait(600)
    assert home.notice(task_id) is None


async def test_an_entity_that_is_unavailable_gives_no_notice(
    home: ActionHome, hass: HomeAssistant
) -> None:
    task_id = await home.add(COUNTER)
    hass.states.async_set(COUNTER, "unavailable")
    await home.settle()
    await home.wait(700)
    assert home.notice(task_id) is None


@pytest.mark.parametrize("repair", ["back", "other choice", "no choice", "no task"])
async def test_a_repair_deletes_the_notice(
    home: ActionHome, hass: HomeAssistant, repair: str
) -> None:
    task_id = await home.add()
    hass.states.async_remove(HELPER)
    await home.settle()
    await home.wait(61)
    assert _key(home, task_id) == MISSING
    if repair == "back":
        hass.states.async_set(HELPER, "on")
        await home.settle()
    elif repair == "no task":
        await home.call("delete_task", task_id=task_id)
    else:
        choice = {"entity_id": COUNTER} if repair == "other choice" else None
        await home.call("update_task", task_id=task_id, completion_action=choice)
    assert home.notice(task_id) is None


async def test_a_run_on_a_missing_entity_gives_the_notice_at_once(
    home: ActionHome, hass: HomeAssistant
) -> None:
    task_id = await home.add()
    await home.done(task_id)
    hass.states.async_remove(HELPER)
    await home.wait(11)
    assert home.outcome(task_id) == ("failed", "missing")
    assert _key(home, task_id) == MISSING


async def test_a_deleted_script_gives_a_notice(home: ActionHome) -> None:
    """Its registry entry stays, so Home Assistant shows it as unavailable."""
    task_id = await home.add(SCRIPT)
    await _load_scripts(home, {})
    assert home.state(SCRIPT) in (None, "unavailable")
    await home.wait(61)
    assert _key(home, task_id) == MISSING
    await _load_scripts(home, SCRIPTS)
    assert home.notice(task_id) is None


async def test_a_script_that_cannot_load_gives_a_notice(home: ActionHome) -> None:
    task_id = await home.add(SCRIPT)
    await _load_scripts(home, {"reset_all": {"sequence": [{"no_such_step": 1}]}})
    assert home.state(SCRIPT) == "unavailable"
    await home.wait(61)
    notice = home.notice(task_id)
    assert notice is not None
    assert notice.translation_key == INVALID
    assert notice.translation_placeholders["script_url"] == (
        "/config/script/edit/reset_all"
    )
    await _load_scripts(home, SCRIPTS)
    assert home.notice(task_id) is None


@pytest.mark.parametrize(
    "steps",
    [
        [GONE_ACTION],
        [
            {"if": [{"condition": "template", "value_template": "{{ false }}"}]}
            | {"then": [GONE_ACTION]}
        ],
        [{"choose": [], "default": [GONE_ACTION]}],
        [{"repeat": {"count": 1, "sequence": [GONE_ACTION]}}],
        [{"parallel": [{"sequence": [GONE_ACTION]}]}],
        [{"action": "script.inner"}],
    ],
    ids=["step", "if", "choose", "repeat", "parallel", "script"],
)
async def test_a_script_with_an_unknown_action_gives_a_notice_before_done(
    hass: HomeAssistant, hk, steps
) -> None:
    """Home Assistant itself shows nothing for this."""
    home = ActionHome(hass, hk)
    inner = {"sequence": [GONE_ACTION]}
    await home.set_up_helpers({"reset_all": {"sequence": steps}, "inner": inner})
    task_id = await home.add(SCRIPT)
    await home.wait(61)
    notice = home.notice(task_id)
    assert notice is not None
    assert notice.translation_key == UNKNOWN
    assert notice.translation_placeholders["action"] == "light.no_such_action"
    assert notice.translation_placeholders["script_url"] == (
        "/config/script/edit/reset_all"
    )
    core = [key for key in ir.async_get(hass).issues if key[0] != DOMAIN]
    assert core == []
    # An integration adds the action.
    hass.services.async_register("light", "no_such_action", lambda call: None)
    await home.settle()
    await home.wait(3)
    assert home.notice(task_id) is None
    # And it goes away again.
    hass.services.async_remove("light", "no_such_action")
    await home.settle()
    await home.wait(3)
    await home.wait(61)
    assert _key(home, task_id) == UNKNOWN


async def test_a_disabled_step_gives_no_notice(hass: HomeAssistant, hk) -> None:
    home = ActionHome(hass, hk)
    step = {**GONE_ACTION, "enabled": False}
    await home.set_up_helpers({"reset_all": {"sequence": [step]}})
    task_id = await home.add(SCRIPT)
    await home.wait(61)
    assert home.notice(task_id) is None


async def test_an_unknown_action_in_a_template_gives_a_notice_after_the_run(
    hass: HomeAssistant, hk
) -> None:
    home = ActionHome(hass, hk)
    step = {"action": "{{ 'light.' ~ 'gone' }}"}
    await home.set_up_helpers({"reset_all": {"sequence": [step]}})
    task_id = await home.add(SCRIPT)
    await home.wait(61)
    assert home.notice(task_id) is None
    await home.done(task_id)
    await home.wait(11)
    assert _key(home, task_id) == UNKNOWN
    await home.restart()
    assert _key(home, task_id) == UNKNOWN
    await _load_scripts(home, SCRIPTS)
    assert home.notice(task_id) is None


async def test_a_script_with_steps_that_cannot_be_read_still_fails_with_a_notice(
    hass: HomeAssistant, hk, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A later Home Assistant can hide the steps. The run then gives the fault."""
    monkeypatch.setattr(ActionRepairs, "_read_script", lambda *args: None)
    home = ActionHome(hass, hk)
    await home.set_up_helpers({"reset_all": {"sequence": [GONE_ACTION]}})
    task_id = await home.add(SCRIPT)
    await home.wait(61)
    assert home.notice(task_id) is None
    await home.done(task_id)
    await home.wait(11)
    assert _key(home, task_id) == UNKNOWN


async def test_home_assistant_still_gives_the_steps_of_a_script(
    home: ActionHome, hass: HomeAssistant
) -> None:
    """Fails on the nightly beta run if Home Assistant changes the script component."""
    script = ActionRepairs(hass, home.store)._read_script("reset_all")
    assert script is not None
    calls = script[0]
    assert calls is not None
    assert calls.actions == {"input_boolean.turn_off"}


async def test_an_action_that_home_assistant_removed_gives_a_notice(
    home: ActionHome, hass: HomeAssistant
) -> None:
    task_id = await home.add(COUNTER)
    hass.services.async_remove("counter", "reset")
    await home.settle()
    await home.wait(3)
    await home.wait(61)
    notice = home.notice(task_id)
    assert notice is not None
    assert notice.translation_key == NO_SERVICE
    assert notice.translation_placeholders["action"] == "counter.reset"


async def test_a_slow_integration_gives_no_notice(
    home: ActionHome, hass: HomeAssistant
) -> None:
    """Its button has a restored state until the integration is ready."""
    from homeassistant.config_entries import ConfigEntryState

    owner = MockConfigEntry(domain="vacuum_brand", state=ConfigEntryState.SETUP_RETRY)
    owner.add_to_hass(hass)
    button = er.async_get(hass).async_get_or_create(
        "button", "vacuum_brand", "reset", config_entry=owner
    )
    restored = {"restored": True}
    hass.states.async_set(button.entity_id, "unavailable", restored)
    task_id = await home.add(button.entity_id)
    await home.wait(700)
    assert home.notice(task_id) is None
    # The integration is ready, and it does not provide the button any more.
    owner.mock_state(hass, ConfigEntryState.LOADED)
    await home.refresh()
    await home.call("update_task", task_id=task_id, name="Changed")
    await home.wait(500)
    assert home.notice(task_id) is None
    await home.wait(200)
    assert _key(home, task_id) == MISSING


async def test_the_notices_go_with_the_config_entry(
    home: ActionHome, hass: HomeAssistant
) -> None:
    task_id = await home.add()
    home.remove(HELPER)
    await home.settle()
    await home.wait(61)
    await home.reload()
    assert _key(home, task_id) == MISSING
    await hass.config_entries.async_remove(home.entry.entry_id)
    await home.settle()
    assert home.notice(task_id) is None


async def test_an_old_failure_does_not_make_a_notice_at_once(
    home: ActionHome, hass: HomeAssistant
) -> None:
    """The entity came back after the failed run, so that run proves nothing now."""
    task_id = await home.add()
    await home.done(task_id)
    hass.states.async_remove(HELPER)
    await home.wait(11)
    assert _key(home, task_id) == MISSING
    hass.states.async_set(HELPER, "on")
    await home.settle()
    assert home.notice(task_id) is None
    hass.states.async_remove(HELPER)
    await home.settle()
    assert home.notice(task_id) is None
    await home.wait(61)
    assert _key(home, task_id) == MISSING


async def test_an_old_failure_does_not_make_a_notice_at_the_start(
    home: ActionHome, hass: HomeAssistant
) -> None:
    task_id = await home.add()
    await home.done(task_id)
    hass.states.async_remove(HELPER)
    await home.wait(11)
    hass.states.async_set(HELPER, "on")
    await home.settle()
    hass.states.async_remove(HELPER)
    await home.restart()
    assert home.notice(task_id) is None


async def test_a_notice_from_before_a_restart_waits_again(
    home: ActionHome, hass: HomeAssistant
) -> None:
    """Home Assistant keeps it with no text until Home Keeper makes it again."""
    task_id = await home.add()
    hass.states.async_remove(HELPER)
    await home.settle()
    await home.wait(61)
    notice = home.notice(task_id)
    assert notice is not None
    registry = ir.async_get(hass)
    await hass.config_entries.async_unload(home.entry.entry_id)
    registry.issues[(DOMAIN, notice.issue_id)] = replace(notice, active=False)
    await hass.config_entries.async_setup(home.entry.entry_id)
    await home.settle(background=False)
    notice = home.notice(task_id)
    assert notice is not None and not notice.active
    await home.wait(700)
    notice = home.notice(task_id)
    assert notice is not None and notice.active


async def test_a_rename_keeps_the_notice_of_the_last_run(
    hass: HomeAssistant, hk
) -> None:
    """Only the run knows the action, and the renamed script still uses it."""
    home = ActionHome(hass, hk)
    bad = {"action": "{{ 'light.' ~ 'no_such_action' }}"}
    await home.set_up_helpers({"reset_all": {"sequence": [bad]}})
    task_id = await home.add(SCRIPT)
    await home.done(task_id)
    await home.wait(11)
    assert _key(home, task_id) == UNKNOWN
    new = "script.reset_everything"
    er.async_get(hass).async_update_entity(SCRIPT, new_entity_id=new)
    await home.settle()
    await home.restart()
    await home.wait(61)
    notice = home.notice(task_id)
    assert notice is not None and notice.translation_key == UNKNOWN
    assert notice.translation_placeholders["entity"] == new


async def test_an_edited_script_loses_the_notice_of_its_last_run(
    hass: HomeAssistant, hk
) -> None:
    """A template names the action, so only the run found it. The edit can repair it."""
    bad = {"action": "{{ 'light.' ~ 'no_such_action' }}"}
    good = {"action": "{{ 'input_boolean.' ~ 'turn_off' }}"}
    target = {"target": {"entity_id": HELPER}}
    home = ActionHome(hass, hk)
    await home.set_up_helpers({"reset_all": {"sequence": [bad]}})
    task_id = await home.add(SCRIPT)
    await home.done(task_id)
    await home.wait(11)
    assert _key(home, task_id) == UNKNOWN
    await _load_scripts(home, {"reset_all": {"sequence": [bad]}})
    await home.restart()
    await home.wait(61)
    assert _key(home, task_id) == UNKNOWN
    await _load_scripts(home, {"reset_all": {"sequence": [{**good, **target}]}})
    await home.settle()
    assert home.notice(task_id) is None


async def test_an_entity_with_an_unknown_action_gives_a_notice(
    home: ActionHome, hass: HomeAssistant
) -> None:
    """A template button runs steps, and only a run can say that 1 is unknown."""
    button = {"name": "Reset light", "press": [GONE_ACTION]}
    config = {"template": [{"button": [button]}]}
    assert await async_setup_component(hass, "template", config)
    await home.settle()
    task_id = await home.add("button.reset_light")
    await home.done(task_id)
    await home.wait(11)
    assert home.outcome(task_id) == ("failed", "unknown_action")
    notice = home.notice(task_id)
    assert notice is not None and notice.translation_key == ENTITY_ACTION
    assert notice.translation_placeholders is not None
    assert notice.translation_placeholders["action"] == "light.no_such_action"
    hass.services.async_register("light", "no_such_action", lambda call: None)
    await home.settle()
    await home.wait(5)
    assert home.notice(task_id) is None


async def test_the_task_name_makes_no_link_in_a_notice(
    home: ActionHome, hass: HomeAssistant
) -> None:
    """A user who is not an administrator can change the name of a task."""
    task_id = await home.add(name="https://x.example www.x.example a@x.example")
    hass.states.async_remove(HELPER)
    await home.settle()
    await home.wait(61)
    notice = home.notice(task_id)
    assert notice is not None and notice.translation_placeholders is not None
    assert notice.translation_placeholders["task"] == (
        r"https\://x\.example www\.x\.example a\@x\.example"
    )


async def test_a_check_of_1_task_does_not_read_each_task(
    home: ActionHome, hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    task_id = await home.add()
    reads = 0
    get_tasks = home.store.get_tasks

    def count() -> Any:
        nonlocal reads
        reads += 1
        return get_tasks()

    repairs = ActionRepairs(hass, home.store)
    repairs.async_start()
    monkeypatch.setattr(home.store, "get_tasks", count)
    repairs.async_check(task_id)
    repairs.async_stop()
    assert reads == 0
