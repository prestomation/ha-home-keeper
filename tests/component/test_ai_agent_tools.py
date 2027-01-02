"""The AI agent tools in the real "Device control" tool set of Home Assistant.

A test takes the place of the agent: it gets the tools as a conversation agent does and
calls them by name. No AI service is used. ``tests/unit/test_agent_tools.py`` holds the
rules of each tool.
"""

from __future__ import annotations

import ast
import asyncio
import importlib.util
from datetime import timedelta
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from homeassistant.components.homeassistant.exposed_entities import async_expose_entity
from homeassistant.core import Context, Event, HomeAssistant
from homeassistant.helpers import llm as llm_helper
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import MockConfigEntry, MockUser

from custom_components.home_keeper import agent_tools, api_surface, llm, models

from .conftest import coordinator

TODO = "todo.home_keeper_tasks"
ASSISTANT = "conversation"


@pytest.fixture
def hk_store() -> dict[str, Any]:
    now = dt_util.now()
    done = (now - timedelta(days=34)).isoformat()
    made = [
        models.build_task(
            {"name": name, "interval": 3, "unit": "months", "last_completed": done},
            now=now,
        )
        for name in (
            "Replace water filter",
            "Replace furnace filter",
            "Replace furnace filter (attic)",
        )
    ]
    return {"tasks": {task["id"]: task for task in made}, "assets": {}}


@pytest.fixture(autouse=True)
async def device_control(hass: HomeAssistant, hk: MockConfigEntry) -> None:
    """The tool sets of Home Assistant, after Home Keeper is set up."""
    assert await async_setup_component(hass, "homeassistant", {})
    assert await async_setup_component(hass, "llm", {})
    await hass.async_block_till_done()


def _request(
    user_id: str | None = None,
    assistant: str | None = ASSISTANT,
    platform: str = "test",
) -> Any:
    """1 request of the user to the agent. All its tool calls share the context."""
    return llm_helper.LLMContext(
        platform=platform,
        context=Context(user_id=user_id),
        language="en",
        assistant=assistant,
        device_id=None,
    )


async def _tools(hass: HomeAssistant, request: Any) -> dict[str, llm_helper.Tool]:
    api = await llm_helper.async_get_api(hass, llm_helper.LLM_API_ASSIST, request)
    return {t.name: t for t in api.tools if t.name.startswith("home_keeper__")}


async def _call(
    hass: HomeAssistant, request: Any, tool: str, /, **args: Any
) -> dict[str, Any]:
    """Call a tool of the tool set, and give the data of its result.

    ``APIInstance.async_call_tool`` only adds a trace for the conversation integration,
    which needs packages that this tier does not have.
    """
    name = f"home_keeper__{tool}"
    result: Any = await (await _tools(hass, request))[name].async_call(
        hass, llm_helper.ToolInput(tool_name=name, tool_args=args), request
    )
    await hass.async_block_till_done()
    assert isinstance(result, llm_helper.ToolResult)
    return result.data


def _completions(hass: HomeAssistant) -> dict[str, int]:
    return {
        task["name"]: len(task["completions"])
        for task in coordinator(hass).store.list_tasks()
    }


async def test_the_tools_match_the_declared_surface(hass: HomeAssistant) -> None:
    tools = await _tools(hass, _request())
    assert list(tools) == [s.name for s in api_surface.AGENT_TOOLS if not s.mcp_only]
    tools = await _tools(hass, _request(platform=llm.MCP))
    assert list(tools) == [spec.name for spec in api_surface.AGENT_TOOLS]
    for spec in api_surface.AGENT_TOOLS:
        tool = tools[spec.name]
        assert tuple(str(key) for key in tool.parameters.schema) == spec.fields
        assert tool.integration == "home_keeper"
        assert tool.title
        assert tool.description
        assert tool.annotations == llm_helper.ToolAnnotations(
            read_only=not spec.writes,
            destructive=False,
            idempotent=not spec.writes,
            open_world=False,
        )


async def test_the_prompt_is_in_the_tool_set(hass: HomeAssistant) -> None:
    api = await llm_helper.async_get_api(hass, llm_helper.LLM_API_ASSIST, _request())
    assert llm.PROMPT in api.api_prompt


async def test_the_expose_page_turns_the_tools_off(hass: HomeAssistant) -> None:
    assert await _tools(hass, _request())
    async_expose_entity(hass, ASSISTANT, TODO, False)
    assert await _tools(hass, _request()) == {}
    api = await llm_helper.async_get_api(hass, llm_helper.LLM_API_ASSIST, _request())
    assert "Home Keeper" not in (api.api_prompt or "")
    async_expose_entity(hass, ASSISTANT, TODO, True)
    assert await _tools(hass, _request())
    # A request that names no assistant has no Expose page to ask.
    assert llm.async_get_tools(hass, _request(assistant=None), "assist") is None


async def test_no_other_tool_set_gets_the_tools(hass: HomeAssistant) -> None:
    assert llm.async_get_tools(hass, _request(), "homeassistant") is None


async def test_a_reload_keeps_the_agent(
    hass: HomeAssistant, hk: MockConfigEntry
) -> None:
    """Without Home Keeper, the agent still works and has no Home Keeper tool."""
    before = await _tools(hass, _request())
    assert await hass.config_entries.async_unload(hk.entry_id)
    await hass.async_block_till_done()
    assert await _tools(hass, _request()) == {}
    # A tool that the agent got before the unload answers, and does not fail.
    late = await before["home_keeper__find_tasks"].async_call(
        hass,
        llm_helper.ToolInput(tool_name="home_keeper__find_tasks", tool_args={}),
        _request(),
    )
    assert late == llm_helper.ToolResult(
        data={"error": "Home Keeper is not loaded."}, error=True
    )
    assert await hass.config_entries.async_setup(hk.entry_id)
    await hass.async_block_till_done()
    assert set(await _tools(hass, _request())) == set(before)


async def test_the_agent_reads_computed_days(hass: HomeAssistant) -> None:
    data = await _call(hass, _request(), "get_history", search="water filter")
    assert data["total"] == 1
    assert data["history"][0]["days_ago"] == 34
    tasks = await _call(hass, _request(), "find_tasks", search="water")
    assert tasks["tasks"][0]["last_done_days_ago"] == 34


async def test_a_completion_has_the_user_and_the_origin(
    hass: HomeAssistant, hass_read_only_user: MockUser
) -> None:
    """A user who is not an admin can complete a task here, as on the to-do list."""
    events: list[Event] = []
    hass.bus.async_listen("home_keeper_task_completed", events.append)
    user = hass_read_only_user.id
    data = await _call(
        hass, _request(user), "complete_task", task="water filter", note="New box"
    )
    assert data["done"] is True
    assert data["last_done_days_ago"] == 0
    assert data["due_in_days"] > 80
    assert _completions(hass)["Replace water filter"] == 2
    assert len(events) == 1
    assert events[0].data["origin"] == "home_keeper_ai_agent"
    assert events[0].data["note"] == "New box"
    assert events[0].context.user_id == user
    again = await _call(hass, _request(user), "complete_task", task="water filter")
    assert again["already_done"] is True
    assert _completions(hass)["Replace water filter"] == 2


async def test_an_agent_cannot_answer_its_own_question(hass: HomeAssistant) -> None:
    """The agent asks, does not wait, and tries each other way to write."""
    before = _completions(hass)
    request = _request()
    asked = await _call(hass, request, "complete_task", task="furnace filter")
    assert asked["ask_user"]
    task_id = asked["choices"][1]["task_id"]
    for name, args in (
        ("complete_task", {"task_id": task_id}),
        ("complete_task", {"task": "water filter"}),
        ("create_task", {"name": "Mow lawn", "due": dt_util.now().date().isoformat()}),
    ):
        data = await _call(hass, request, name, **args)
        assert data["done"] is False
        assert data["error"].startswith("Nothing changed.")
    assert _completions(hass) == before
    # A read is still possible.
    assert (await _call(hass, request, "find_tasks"))["total"] == 3
    # The answer of the user is a new request.
    done = await _call(hass, _request(), "complete_task", task_id=task_id)
    assert done["done"] is True
    assert done["task"] == asked["choices"][1]["task"]


async def test_a_created_task_gives_its_due_date(hass: HomeAssistant) -> None:
    day = dt_util.now().date() + timedelta(days=5)
    data = await _call(
        hass, _request(), "create_task", name="Clean gutters", due=day.isoformat()
    )
    assert data["done"] is True
    assert (data["task"], data["due"], data["due_in_days"]) == (
        "Clean gutters",
        day.isoformat(),
        5,
    )
    weekly = await _call(
        hass, _request(), "create_task", name="Mow lawn", every=2, unit="weeks"
    )
    assert (weekly["every"], weekly["due_in_days"]) == ("2 weeks", 0)
    assert len(_completions(hass)) == 5


async def test_a_question_of_create_also_holds_the_request(
    hass: HomeAssistant,
) -> None:
    request = _request()
    call = {"name": "Water filter", "every": 1, "unit": "months"}
    asked = await _call(hass, request, "create_task", **call)
    assert asked["ask_user"] == "A similar task exists. Must I add a new task?"
    same = await _call(hass, request, "create_task", create_anyway=True, **call)
    assert same["done"] is False
    assert len(_completions(hass)) == 3
    new = await _call(hass, _request(), "create_task", create_anyway=True, **call)
    assert new["done"] is True
    assert len(_completions(hass)) == 4


async def test_a_question_does_not_stop_a_connection_over_mcp(
    hass: HomeAssistant,
) -> None:
    """The SSE endpoint has 1 context for the full connection, so for many messages."""
    connection = _request(platform=llm.MCP)
    for _ in range(agent_tools.MAX_WRITES + 1):
        asked = await _call(hass, connection, "complete_task", task="furnace filter")
        assert asked["ask_user"]
    done = await _call(hass, connection, "complete_task", task="water filter")
    assert done["done"] is True


def test_home_assistant_gives_mcp_this_platform() -> None:
    """The gate is off for this platform only, so the name must be the real one.

    This tier does not have the packages of the MCP server, so the test reads its
    source: each ``LLMContext`` has ``platform=DOMAIN``.
    """
    spec = importlib.util.find_spec("homeassistant.components.mcp_server")
    assert spec and spec.origin
    folder = Path(spec.origin).parent
    platforms = [
        ast.unparse(word.value)
        for node in ast.walk(ast.parse((folder / "http.py").read_text("utf-8")))
        if isinstance(node, ast.Call) and ast.unparse(node.func).endswith("LLMContext")
        for word in node.keywords
        if word.arg == "platform"
    ]
    assert platforms and set(platforms) == {"DOMAIN"}
    domains = [
        ast.literal_eval(node.value)
        for node in ast.parse((folder / "const.py").read_text("utf-8")).body
        if isinstance(node, ast.Assign) and ast.unparse(node.targets[0]) == "DOMAIN"
    ]
    assert domains == [llm.MCP]


async def test_1_request_has_a_limit_of_writes(hass: HomeAssistant) -> None:
    request = _request()
    names = ("Sweep attic", "Mow lawn", "Oil hinges", "Wash car", "Test alarm", "Paint")
    call = {"every": 1, "unit": "months"}
    replies = [
        await _call(hass, request, "create_task", name=name, **call) for name in names
    ]
    assert [reply["done"] for reply in replies] == [True] * 5 + [False]
    assert replies[-1] == agent_tools.LIMIT.data
    # The user answers: this is a new request.
    done = await _call(hass, _request(), "create_task", name=names[-1], **call)
    assert done["done"] is True


async def test_2_equal_calls_at_the_same_time_make_1_task(hass: HomeAssistant) -> None:
    store = coordinator(hass).store
    add = store.add_task

    async def slow_add(*args: Any, **kwargs: Any) -> Any:
        """Let each other call run between the check and the write."""
        for _ in range(20):
            await asyncio.sleep(0)
        return await add(*args, **kwargs)

    call = {"name": "Mow lawn", "every": 1, "unit": "weeks"}
    tool = (await _tools(hass, _request()))["home_keeper__create_task"]
    with patch.object(store, "add_task", slow_add):
        replies: list[Any] = await asyncio.gather(
            *(
                tool.async_call(hass, llm_helper.ToolInput(tool.name, call), _request())
                for _ in range(3)
            )
        )
    assert sorted(reply.data["done"] for reply in replies) == [False, False, True]
    await hass.async_block_till_done()
    assert len(_completions(hass)) == 4


async def test_a_disabled_to_do_list_gives_no_tools(hass: HomeAssistant) -> None:
    """The Expose page cannot show a disabled entity, so nobody could turn them off."""
    assert await _tools(hass, _request())
    hass.states.async_remove(TODO)
    assert await _tools(hass, _request()) == {}


async def test_steps_are_checked_and_a_done_names_the_open_ones(
    hass: HomeAssistant, hass_read_only_user: MockUser
) -> None:
    store = coordinator(hass).store
    task = next(t for t in store.list_tasks() if "water" in t["name"])
    await store.update_task(
        task["id"],
        {"steps": [{"text": text} for text in ("Close tap", "Turn housing")]},
    )
    events: list[Event] = []
    hass.bus.async_listen("home_keeper_task_step_checked", events.append)
    user = hass_read_only_user.id
    data = await _call(hass, _request(user), "check_step", step="tap")
    assert (data["done"], data["step"], data["task"]) == (
        True,
        "Close tap",
        task["name"],
    )
    assert (data["steps_checked"], data["steps_total"]) == (1, 2)
    assert len(events) == 1
    assert events[0].data["origin"] == "home_keeper_ai_agent"
    assert events[0].context.user_id == user
    again = await _call(hass, _request(user), "check_step", step="tap")
    assert again["already_done"] is True
    assert len(events) == 1
    assert _completions(hass)["Replace water filter"] == 1

    # No question: an automation that talks to the agent has nobody who can answer.
    done = await _call(hass, _request(), "complete_task", task="water filter")
    assert done["done"] is True
    assert done["open_steps"] == [{"step": "Turn housing"}]
    assert (done["steps_open"], done["steps_total"]) == (1, 2)
    again = await _call(hass, _request(), "complete_task", task="water filter")
    assert (again["already_done"], again["steps_open"]) == (True, 1)
    assert done["last_done_days_ago"] == 0
    found = await _call(hass, _request(), "find_tasks", search="water")
    assert found["tasks"][0]["steps_checked"] == 0
    # An undo gives the check back, so a wrong Done loses nothing.
    stored = store.get_task(task["id"])
    assert stored is not None
    await store.delete_completion(task["id"], stored["completions"][-1]["ts"])
    found = await _call(hass, _request(), "find_tasks", search="water")
    assert found["tasks"][0]["steps_checked"] == 1


async def test_a_question_about_a_step_holds_the_request(hass: HomeAssistant) -> None:
    store = coordinator(hass).store
    task = next(t for t in store.list_tasks() if "water" in t["name"])
    await store.update_task(
        task["id"], {"steps": [{"text": "Open tap"}, {"text": "Close tap"}]}
    )
    request = _request()
    asked = await _call(hass, request, "check_step", step="tap")
    assert asked["ask_user"] == "Which step is it?"
    pick = {key: asked["choices"][1][key] for key in ("task_id", "step_id")}
    assert (await _call(hass, request, "check_step", **pick))["done"] is False
    assert (await _call(hass, _request(), "check_step", **pick))["step"] == "Close tap"


async def test_a_refusal_of_the_store_is_an_error(hass: HomeAssistant) -> None:
    """A task that needs a tag scan stays blocked for an agent."""
    store = coordinator(hass).store
    task = next(t for t in store.list_tasks() if "water" in t["name"])
    await store.update_task(task["id"], {"tag_id": "tag", "require_tag_scan": True})
    data = await _call(hass, _request(), "complete_task", task="water filter")
    assert data["done"] is False
    assert "scan" in data["error"]
    assert _completions(hass)["Replace water filter"] == 1


async def test_the_result_before_home_assistant_2026_10(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without ``ToolResult``, a tool gives the plain dict."""
    monkeypatch.setattr(llm, "_TOOL_RESULT", None)
    monkeypatch.setattr(llm, "_ANNOTATIONS", None)
    tools = await _tools(hass, _request())
    data: Any = await tools["home_keeper__list_low_stock"].async_call(
        hass,
        llm_helper.ToolInput(tool_name="home_keeper__list_low_stock", tool_args={}),
        _request(),
    )
    assert data == {"total": 0, "parts": []}
    assert tools["home_keeper__list_low_stock"].annotations is None
