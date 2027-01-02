"""Integration tests for Home Keeper's bus events against a real HA container.

Subscribes over the Home Assistant websocket API and asserts the lifecycle and stock
events fire with the right payloads when the corresponding services are called. The
time-based transition events (overdue / due-soon) are covered by the pure unit tests
(``tests/unit/test_transitions.py``) since they depend on the coordinator's periodic
refresh; here we cover the deterministic, mutation-driven events.
"""

import asyncio
import json
import time

import websockets
from conftest import call_service
from ha_registry import ws_send

WS_URL = "ws://localhost:8123/api/websocket"


async def _capture(token, event_types, action, *, expected, timeout=20):
    """Subscribe to *event_types*, run *action* (sync), return captured events.

    Returns a list of ``(event_type, data)`` in arrival order, stopping once
    *expected* events are seen or *timeout* elapses.
    """
    captured = []
    async with websockets.connect(WS_URL, max_size=None) as ws:
        assert json.loads(await ws.recv())["type"] == "auth_required"
        await ws.send(json.dumps({"type": "auth", "access_token": token}))
        assert json.loads(await ws.recv())["type"] == "auth_ok"

        msg_id = 0
        for event_type in event_types:
            msg_id += 1
            await ws.send(
                json.dumps(
                    {"id": msg_id, "type": "subscribe_events", "event_type": event_type}
                )
            )
            result = json.loads(await ws.recv())
            assert result["success"], result

        # Run the blocking REST action off the event loop, then drain events.
        await asyncio.get_event_loop().run_in_executor(None, action)

        async def _drain():
            while len(captured) < expected:
                msg = json.loads(await ws.recv())
                if msg.get("type") == "event":
                    ev = msg["event"]
                    captured.append((ev["event_type"], ev["data"]))

        try:
            await asyncio.wait_for(_drain(), timeout=timeout)
        except TimeoutError:
            pass
    return captured


def _run(token, event_types, action, *, expected, timeout=20):
    return asyncio.run(
        _capture(token, event_types, action, expected=expected, timeout=timeout)
    )


def _by_type(captured):
    out = {}
    for event_type, data in captured:
        out.setdefault(event_type, []).append(data)
    return out


def test_task_lifecycle_events(ha, ha_token):
    created_id = {}

    def action():
        resp = call_service(
            ha,
            "home_keeper",
            "add_task",
            {
                "name": "Event test task",
                "recurrence_type": "floating",
                "interval": 7,
                "unit": "days",
            },
            return_response=True,
        )
        body = resp.get("service_response", resp)
        created_id["id"] = body["task_id"]
        call_service(
            ha,
            "home_keeper",
            "update_task",
            {"task_id": body["task_id"], "name": "Renamed task"},
        )
        call_service(ha, "home_keeper", "complete_task", {"task_id": body["task_id"]})
        call_service(ha, "home_keeper", "delete_task", {"task_id": body["task_id"]})

    events = _by_type(
        _run(
            ha_token,
            [
                "home_keeper_task_created",
                "home_keeper_task_updated",
                "home_keeper_task_completed",
                "home_keeper_task_deleted",
            ],
            action,
            expected=4,
        )
    )

    assert "home_keeper_task_created" in events
    assert events["home_keeper_task_created"][0]["name"] == "Event test task"
    # Spine fields are present on the lifecycle payload.
    created = events["home_keeper_task_created"][0]
    assert created["recurrence_type"] == "floating"
    assert "next_due" in created and "enabled" in created

    assert events["home_keeper_task_updated"][0]["changed_fields"] == ["name"]
    assert events["home_keeper_task_completed"][0]["task_id"] == created_id["id"]
    assert "completed_at" in events["home_keeper_task_completed"][0]
    # The logbook ties the task events to the to-do list by this key (#467).
    assert (
        events["home_keeper_task_completed"][0]["entity_id"] == "todo.home_keeper_tasks"
    )
    assert events["home_keeper_task_deleted"][0]["task_id"] == created_id["id"]


def test_logbook_shows_task_events_on_the_to_do_list(ha):
    """A completion and a skip are logbook rows of the to-do list (#467)."""
    start = time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(time.time() - 5))
    resp = call_service(
        ha,
        "home_keeper",
        "add_task",
        {"name": "Logbook test task", "interval": 7, "unit": "days"},
        return_response=True,
    )
    task_id = resp.get("service_response", resp)["task_id"]
    try:
        call_service(
            ha, "home_keeper", "complete_task", {"task_id": task_id, "who": "Ann"}
        )
        call_service(ha, "home_keeper", "skip_task", {"task_id": task_id})
        # A backdated completion names its day. 3 days back is never today.
        backdated = time.strftime(
            "%Y-%m-%dT12:00:00+00:00", time.gmtime(time.time() - 3 * 86400)
        )
        call_service(
            ha,
            "home_keeper",
            "complete_task",
            {"task_id": task_id, "completed_at": backdated},
        )
        rows: list[dict] = []
        for _ in range(20):
            r = ha.get(
                f"{ha.base_url}/api/logbook/{start}",
                params={"entity": "todo.home_keeper_tasks"},
            )
            r.raise_for_status()
            rows = [row for row in r.json() if row.get("name") == "Logbook test task"]
            if len(rows) >= 3:
                break
            time.sleep(0.5)
        messages = {row["message"] for row in rows}
        assert {"was completed by Ann", "was skipped"} <= messages, r.json()
        # The day in the row is in the time zone of Home Assistant, so it can be the
        # day before or after the UTC day of the timestamp.
        assert any(m.startswith("was completed on ") for m in messages), r.json()
    finally:
        call_service(ha, "home_keeper", "delete_task", {"task_id": task_id})


async def _user_events(token, action, *, expected, timeout=20):
    """Complete a task by service and by websocket command; return the events.

    Returns ``(user_id, events)``: the id of the token's user and each captured
    ``home_keeper_task_completed`` event, with its context.
    """
    events = []
    async with websockets.connect(WS_URL, max_size=None) as ws:
        assert json.loads(await ws.recv())["type"] == "auth_required"
        await ws.send(json.dumps({"type": "auth", "access_token": token}))
        assert json.loads(await ws.recv())["type"] == "auth_ok"
        await ws.send(json.dumps({"id": 1, "type": "auth/current_user"}))
        user_id = json.loads(await ws.recv())["result"]["id"]
        await ws.send(
            json.dumps(
                {
                    "id": 2,
                    "type": "subscribe_events",
                    "event_type": "home_keeper_task_completed",
                }
            )
        )
        assert json.loads(await ws.recv())["success"]
        await asyncio.get_event_loop().run_in_executor(None, action)
        await ws.send(
            json.dumps(
                {
                    "id": 3,
                    "type": "home_keeper/complete_task",
                    "task_id": action.task_id,
                }
            )
        )

        async def _drain():
            while len(events) < expected:
                msg = json.loads(await ws.recv())
                if msg.get("type") == "event":
                    events.append(msg["event"])

        try:
            await asyncio.wait_for(_drain(), timeout=timeout)
        except TimeoutError:
            pass
    return user_id, events


def test_task_events_carry_the_context_of_the_caller(ha, ha_token):
    """A service call and a websocket command fire events with the user (#467).

    The logbook reads the context, so the row names the user and the action.
    """
    start = time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(time.time() - 5))
    resp = call_service(
        ha,
        "home_keeper",
        "add_task",
        {"name": "Context test task", "interval": 7, "unit": "days"},
        return_response=True,
    )
    task_id = resp.get("service_response", resp)["task_id"]

    def action():
        call_service(ha, "home_keeper", "complete_task", {"task_id": task_id})

    action.task_id = task_id
    try:
        user_id, events = asyncio.run(_user_events(ha_token, action, expected=2))
        assert len(events) == 2, events
        assert [e["context"]["user_id"] for e in events] == [user_id, user_id]
        rows: list[dict] = []
        for _ in range(20):
            r = ha.get(
                f"{ha.base_url}/api/logbook/{start}",
                params={"entity": "todo.home_keeper_tasks"},
            )
            r.raise_for_status()
            rows = [row for row in r.json() if row.get("name") == "Context test task"]
            if len(rows) >= 2:
                break
            time.sleep(0.5)
        assert len(rows) == 2, r.json()
        assert {row.get("context_user_id") for row in rows} == {user_id}, rows
        # The row of the service call names the action that made it.
        assert any(
            row.get("context_domain") == "home_keeper"
            and row.get("context_service") == "complete_task"
            for row in rows
        ), rows
    finally:
        call_service(ha, "home_keeper", "delete_task", {"task_id": task_id})


async def _overdue_events(token, setup, finish, task, *, timeout=20):
    """Run *setup* then *finish*; return the user id and the overdue events of *task*.

    *setup* puts the new task id in *task*. Other tasks can fire the same events in
    the same time, so only the events of this task count. Each event is
    ``(event_type, data, context)``, in arrival order.
    """
    events = []
    types = ("home_keeper_task_overdue", "home_keeper_task_overdue_resolved")
    async with websockets.connect(WS_URL, max_size=None) as ws:
        assert json.loads(await ws.recv())["type"] == "auth_required"
        await ws.send(json.dumps({"type": "auth", "access_token": token}))
        assert json.loads(await ws.recv())["type"] == "auth_ok"
        await ws.send(json.dumps({"id": 1, "type": "auth/current_user"}))
        user_id = json.loads(await ws.recv())["result"]["id"]
        for msg_id, event_type in enumerate(types, start=2):
            await ws.send(
                json.dumps(
                    {"id": msg_id, "type": "subscribe_events", "event_type": event_type}
                )
            )
            assert json.loads(await ws.recv())["success"]
        loop = asyncio.get_event_loop()

        async def _drain(count):
            while len(events) < count:
                msg = json.loads(await ws.recv())
                if msg.get("type") != "event":
                    continue
                ev = msg["event"]
                if ev["data"].get("task_id") == task.get("id"):
                    events.append((ev["event_type"], ev["data"], ev["context"]))

        await loop.run_in_executor(None, setup)
        await asyncio.wait_for(_drain(1), timeout=timeout)
        await loop.run_in_executor(None, finish)
        try:
            await asyncio.wait_for(_drain(2), timeout=timeout)
        except TimeoutError:
            pass
    return user_id, events


def test_an_overdue_period_ends_with_a_resolved_event(ha, ha_token):
    """Became overdue, then is no longer overdue, with the user who ended it (#467)."""
    start = time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(time.time() - 5))
    task: dict = {}

    def setup():
        # Done 10 days ago, every 2 days: the task is overdue at once.
        done = time.strftime("%Y-%m-%d", time.gmtime(time.time() - 10 * 86400))
        resp = call_service(
            ha,
            "home_keeper",
            "add_task",
            {
                "name": "Overdue period task",
                "interval": 2,
                "unit": "days",
                "last_completed": done,
            },
            return_response=True,
        )
        task["id"] = resp.get("service_response", resp)["task_id"]

    def finish():
        call_service(ha, "home_keeper", "complete_task", {"task_id": task["id"]})

    try:
        user_id, mine = asyncio.run(_overdue_events(ha_token, setup, finish, task))
        assert [e[0] for e in mine] == [
            "home_keeper_task_overdue",
            "home_keeper_task_overdue_resolved",
        ], mine
        resolved = mine[1]
        assert resolved[1]["entity_id"] == "todo.home_keeper_tasks"
        assert resolved[1]["days_overdue"] >= 7
        assert resolved[1]["overdue_since"]
        assert resolved[2]["user_id"] == user_id
        rows: list[dict] = []
        for _ in range(20):
            r = ha.get(
                f"{ha.base_url}/api/logbook/{start}",
                params={"entity": "todo.home_keeper_tasks"},
            )
            r.raise_for_status()
            rows = [
                row
                for row in r.json()
                if row.get("name") == "Overdue period task"
                and "overdue" in row.get("message", "")
            ]
            if len(rows) >= 2:
                break
            time.sleep(0.5)
        assert [row["message"] for row in rows] == [
            "became overdue",
            "is no longer overdue",
        ], rows
        assert rows[1].get("context_user_id") == user_id, rows
    finally:
        if task:
            call_service(ha, "home_keeper", "delete_task", {"task_id": task["id"]})


def test_uncompleted_event_names_the_completion_and_origin(ha, ha_token):
    """Undo carries the removed ``ts`` and the caller's ``origin``.

    This is the whole cross-integration contract: a companion that mirrored the
    completion needs to know *which* one went away, and needs to recognise the echo
    of an undo it triggered itself.
    """
    state = {}

    def action():
        resp = call_service(
            ha,
            "home_keeper",
            "add_task",
            {
                "name": "Undo test task",
                "recurrence_type": "floating",
                "interval": 7,
                "unit": "days",
                "source": {"pawsistant": {"schedule_id": "s1"}},
            },
            return_response=True,
        )
        task_id = resp.get("service_response", resp)["task_id"]
        state["id"] = task_id
        completed_at = "2026-06-14T10:00:00+00:00"
        state["ts"] = completed_at
        call_service(
            ha,
            "home_keeper",
            "complete_task",
            {"task_id": task_id, "completed_at": completed_at, "origin": "pawsistant"},
        )
        call_service(
            ha,
            "home_keeper",
            "delete_completion",
            {"task_id": task_id, "ts": completed_at, "origin": "pawsistant"},
        )

    events = _by_type(
        _run(
            ha_token,
            ["home_keeper_task_completed", "home_keeper_task_uncompleted"],
            action,
            expected=2,
        )
    )

    undone = events["home_keeper_task_uncompleted"][0]
    assert undone["task_id"] == state["id"]
    # The ts round-trips exactly as recorded, so a listener can match its own record.
    assert undone["ts"] == events["home_keeper_task_completed"][0]["completed_at"]
    assert undone["origin"] == "pawsistant"
    # The opaque source rides along, so a companion can tell its tasks from others'.
    assert undone["source"] == {"pawsistant": {"schedule_id": "s1"}}
    # Undo rewinds the schedule: with no history left there is no last completion.
    assert undone["enabled"] is True

    call_service(ha, "home_keeper", "delete_task", {"task_id": state["id"]})


def test_uncompleted_event_silent_for_unknown_ts(ha, ha_token):
    """Undoing a timestamp that isn't in the history changes nothing and says nothing.

    Announcing it would tell a companion to drop a record for a completion that never
    existed.
    """
    state = {}

    def action():
        resp = call_service(
            ha,
            "home_keeper",
            "add_task",
            {
                "name": "Undo no-op task",
                "recurrence_type": "floating",
                "interval": 7,
                "unit": "days",
            },
            return_response=True,
        )
        state["id"] = resp.get("service_response", resp)["task_id"]
        call_service(
            ha,
            "home_keeper",
            "delete_completion",
            {"task_id": state["id"], "ts": "2020-01-01T00:00:00+00:00"},
        )

    captured = _run(
        ha_token,
        ["home_keeper_task_uncompleted"],
        action,
        expected=1,
        timeout=5,
    )
    assert captured == []

    call_service(ha, "home_keeper", "delete_task", {"task_id": state["id"]})


def test_snooze_and_skip_events(ha, ha_token):
    """snooze_task / skip_task fire their events and defer without completing."""
    created_id = {}

    def setup_task():
        resp = call_service(
            ha,
            "home_keeper",
            "add_task",
            {
                "name": "Snooze/skip test task",
                "recurrence_type": "floating",
                "interval": 7,
                "unit": "days",
            },
            return_response=True,
        )
        body = resp.get("service_response", resp)
        created_id["id"] = body["task_id"]

    setup_task()

    def snooze():
        call_service(
            ha,
            "home_keeper",
            "snooze_task",
            {"task_id": created_id["id"], "hours": 6},
        )

    snoozed = _by_type(_run(ha_token, ["home_keeper_task_snoozed"], snooze, expected=1))
    assert "home_keeper_task_snoozed" in snoozed
    payload = snoozed["home_keeper_task_snoozed"][0]
    assert payload["task_id"] == created_id["id"]
    # Snooze defers next_due to the snoozed_until instant (a fresh future date).
    assert payload["snoozed_until"] == payload["next_due"]

    def skip():
        call_service(
            ha,
            "home_keeper",
            "skip_task",
            {"task_id": created_id["id"], "note": "away", "who": "sam"},
        )

    skipped = _by_type(_run(ha_token, ["home_keeper_task_skipped"], skip, expected=1))
    assert "home_keeper_task_skipped" in skipped
    skip_payload = skipped["home_keeper_task_skipped"][0]
    assert skip_payload["task_id"] == created_id["id"]
    # The payload carries the skip's own timestamp, which is its identity in the log.
    assert skip_payload["ts"]

    tasks = call_service(ha, "home_keeper", "list_tasks", {}, return_response=True)
    body = tasks.get("service_response", tasks)
    task = next(t for t in body["tasks"] if t["id"] == created_id["id"])
    # Neither snooze nor skip recorded a *completion* — that is the whole point of a
    # separate log, and it is what keeps every count derived from `completions` honest.
    assert not task.get("completions")
    assert not task.get("last_completed")
    # The skip itself is recorded, with the detail the service was given.
    assert [(s["ts"], s.get("note"), s.get("who")) for s in task["skips"]] == [
        (skip_payload["ts"], "away", "sam")
    ]

    def amend():
        call_service(
            ha,
            "home_keeper",
            "update_skip",
            {
                "task_id": created_id["id"],
                "ts": skip_payload["ts"],
                "note": "on holiday",
            },
        )

    updated = _by_type(
        _run(ha_token, ["home_keeper_task_skip_updated"], amend, expected=1)
    )
    assert updated["home_keeper_task_skip_updated"][0]["ts"] == skip_payload["ts"]

    def undo():
        call_service(
            ha,
            "home_keeper",
            "delete_skip",
            {"task_id": created_id["id"], "ts": skip_payload["ts"]},
        )

    removed = _by_type(
        _run(ha_token, ["home_keeper_task_skip_removed"], undo, expected=1)
    )
    assert removed["home_keeper_task_skip_removed"][0]["ts"] == skip_payload["ts"]

    tasks = call_service(ha, "home_keeper", "list_tasks", {}, return_response=True)
    body = tasks.get("service_response", tasks)
    task = next(t for t in body["tasks"] if t["id"] == created_id["id"])
    assert not task.get("skips")

    call_service(ha, "home_keeper", "delete_task", {"task_id": created_id["id"]})


def test_due_today_event(ha, ha_token):
    """set_due_today fires its event and moves next_due to now without
    completing — the mirror of snooze_task moving it into the future instead.
    """
    created_id = {}

    def setup_task():
        resp = call_service(
            ha,
            "home_keeper",
            "add_task",
            {
                "name": "Pull forward test task",
                "recurrence_type": "floating",
                "interval": 7,
                "unit": "days",
            },
            return_response=True,
        )
        body = resp.get("service_response", resp)
        created_id["id"] = body["task_id"]
        # A never-completed floating task is already due now; complete it once so
        # next_due lands a full interval in the future — the case due today is
        # actually for ("I want to do this today, not on its usual date").
        call_service(ha, "home_keeper", "complete_task", {"task_id": created_id["id"]})

    setup_task()

    before = call_service(ha, "home_keeper", "list_tasks", {}, return_response=True)
    before_body = before.get("service_response", before)
    before_task = next(t for t in before_body["tasks"] if t["id"] == created_id["id"])
    assert before_task["completions"]
    future_next_due = before_task["next_due"]

    def set_due_today():
        call_service(
            ha,
            "home_keeper",
            "set_due_today",
            {"task_id": created_id["id"], "origin": "test-suite"},
        )

    pulled = _by_type(
        _run(ha_token, ["home_keeper_task_due_today_set"], set_due_today, expected=1)
    )
    assert "home_keeper_task_due_today_set" in pulled
    payload = pulled["home_keeper_task_due_today_set"][0]
    assert payload["task_id"] == created_id["id"]
    assert payload["origin"] == "test-suite"
    # Pulled to now, not to the interval's future date.
    assert payload["next_due"] != future_next_due

    after = call_service(ha, "home_keeper", "list_tasks", {}, return_response=True)
    after_body = after.get("service_response", after)
    after_task = next(t for t in after_body["tasks"] if t["id"] == created_id["id"])
    # Not a completion: the completion log and last_completed are exactly as they
    # were before the due-today — only next_due moved.
    assert after_task["completions"] == before_task["completions"]
    assert after_task["last_completed"] == before_task["last_completed"]
    assert after_task["next_due"] == payload["next_due"]

    call_service(ha, "home_keeper", "delete_task", {"task_id": created_id["id"]})


def test_stock_transition_events(ha, ha_token):
    """A part driven low -> out -> restocked fires one event per crossing."""
    ids = {}

    def setup_asset():
        call_service(
            ha,
            "home_keeper",
            "add_asset",
            {
                "name": "Event test appliance",
                "parts": [
                    {
                        "name": "Widget",
                        "type": "consumable",
                        "stock": 2,
                        "reorder_at": 1,
                    }
                ],
            },
        )
        assets = call_service(
            ha, "home_keeper", "list_assets", {}, return_response=True
        )
        body = assets.get("service_response", assets)
        asset = next(a for a in body["assets"] if a["name"] == "Event test appliance")
        ids["asset_id"] = asset["id"]
        ids["part_id"] = asset["parts"][0]["id"]

    setup_asset()

    def action():
        # 2 -> 1 (low), 1 -> 0 (out), 0 -> 5 (restocked).
        for delta in (-1, -1, 5):
            call_service(
                ha,
                "home_keeper",
                "adjust_part_stock",
                {
                    "asset_id": ids["asset_id"],
                    "part_id": ids["part_id"],
                    "delta": delta,
                },
            )

    events = _by_type(
        _run(
            ha_token,
            [
                "home_keeper_part_low_stock",
                "home_keeper_part_out_of_stock",
                "home_keeper_part_restocked",
            ],
            action,
            expected=3,
        )
    )

    assert events["home_keeper_part_low_stock"][0]["part_name"] == "Widget"
    assert events["home_keeper_part_out_of_stock"][0]["stock"] == 0
    assert "home_keeper_part_restocked" in events
    # The appliance form of the panel saves the whole part list. The same crossing
    # fires the same event as the service.
    part = {"id": ids["part_id"], "name": "Widget", "type": "consumable"}
    edited = _run(
        ha_token,
        ["home_keeper_part_low_stock"],
        lambda: ws_send(
            ha_token,
            {
                "type": "home_keeper/update_asset",
                "asset_id": ids["asset_id"],
                "updates": {"parts": [{**part, "stock": 1, "reorder_at": 1}]},
            },
        ),
        expected=1,
    )
    assert [data["stock"] for _event, data in edited] == [1]
    # Every stock event carries the part's unit, empty for a part counted in spares,
    # so one automation template reads correctly either way.
    assert events["home_keeper_part_low_stock"][0]["unit"] == ""

    # Clean up the asset we created.
    call_service(ha, "home_keeper", "delete_asset", {"asset_id": ids["asset_id"]})


def _list_tasks(ha):
    resp = call_service(ha, "home_keeper", "list_tasks", {}, return_response=True)
    return resp.get("service_response", resp)["tasks"]


def _list_assets(ha):
    resp = call_service(ha, "home_keeper", "list_assets", {}, return_response=True)
    return resp.get("service_response", resp)["assets"]


def test_auto_buy_task_lifecycle(ha):
    """Enabling auto-buy creates a reminder when low; completing it restocks/clears."""
    ids = {}

    def setup_asset():
        call_service(
            ha,
            "home_keeper",
            "add_asset",
            {
                "name": "Auto-buy appliance",
                "parts": [
                    {
                        "name": "Cartridge",
                        "type": "consumable",
                        "stock": 2,
                        "reorder_at": 1,
                        "create_buy_task": True,
                        "restock_quantity": 4,
                    }
                ],
            },
        )
        asset = next(a for a in _list_assets(ha) if a["name"] == "Auto-buy appliance")
        ids["asset_id"] = asset["id"]
        ids["part_id"] = asset["parts"][0]["id"]

    setup_asset()

    def _buy_task():
        for t in _list_tasks(ha):
            src = t.get("source") or {}
            buy = src.get("buy") or {}
            if buy.get("asset_id") == ids["asset_id"]:
                return t
        return None

    def _poll(fn, *, timeout=30):
        """First truthy ``fn()`` within *timeout*, tolerating mid-reload 500s.

        Creating/removing a buy task settles via a **deferred** entry reload
        (``coordinator.async_settle_buy_tasks``), so reads right after a stock/
        completion mutation can transiently hit "No active coordinator" — retry
        (mirrors ``test_problem_sync._synced_task``).
        """
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                value = fn()
                if value:
                    return value
            except Exception:
                pass
            time.sleep(1)
        return None

    # No buy task while stock (2) is above the reorder threshold (1). ``add_asset``
    # awaits its own reload, so this read is stable.
    assert _buy_task() is None

    # Drive 2 -> 1: crosses low -> the reminder appears (after the deferred reload).
    call_service(
        ha,
        "home_keeper",
        "adjust_part_stock",
        {"asset_id": ids["asset_id"], "part_id": ids["part_id"], "delta": -1},
    )
    buy = _poll(_buy_task)
    assert buy is not None, "expected an auto-created buy task when the part went low"
    assert buy["name"] == "Buy Cartridge"
    assert buy["recurrence_type"] == "one-off"

    # Completing the reminder bumps stock by restock_quantity (1 + 4 = 5) and, now that
    # the part is restocked above the threshold, removes the reminder. Retry the
    # completion if it lands mid-reload (a 500 means it didn't run), then poll for the
    # terminal state (stock bumped + reminder gone).
    def _complete():
        call_service(ha, "home_keeper", "complete_task", {"task_id": buy["id"]})
        return True

    assert _poll(_complete), "complete_task never succeeded"

    def _restocked_and_cleared():
        asset = next((a for a in _list_assets(ha) if a["id"] == ids["asset_id"]), None)
        return bool(asset) and asset["parts"][0]["stock"] == 5 and _buy_task() is None

    assert _poll(_restocked_and_cleared), (
        "expected stock restocked to 5 and the reminder cleared"
    )

    call_service(ha, "home_keeper", "delete_asset", {"asset_id": ids["asset_id"]})


async def _ws_commands(token, commands):
    """Open one authed websocket; send each command; return the replies."""
    results = []
    async with websockets.connect(WS_URL, max_size=None) as ws:
        assert json.loads(await ws.recv())["type"] == "auth_required"
        await ws.send(json.dumps({"type": "auth", "access_token": token}))
        assert json.loads(await ws.recv())["type"] == "auth_ok"
        msg_id = 0
        for command in commands:
            msg_id += 1
            await ws.send(json.dumps({"id": msg_id, **command}))
            reply = json.loads(await ws.recv())
            results.append(reply)
    return results


def test_device_triggers_offered_for_appliance_and_task_devices(ha, ha_token):
    """async_get_triggers offers Home Keeper triggers on the right devices."""
    (devices_reply,) = _run_ws(ha_token, [{"type": "config/device_registry/list"}])
    devices = devices_reply["result"]

    def _is_hk(device):
        return any(
            (pair[0] if isinstance(pair, (list, tuple)) else None) == "home_keeper"
            for pair in device.get("identifiers", [])
        )

    hk_devices = [d for d in devices if _is_hk(d)]
    assert hk_devices, "expected at least one Home Keeper registry device"

    # Fetch the triggers for every HK device and collect the trigger types per device.
    replies = _run_ws(
        ha_token,
        [
            {"type": "device_automation/trigger/list", "device_id": d["id"]}
            for d in hk_devices
        ],
    )
    all_types = set()
    for reply in replies:
        for trig in reply["result"]:
            if trig.get("domain") == "home_keeper":
                all_types.add(trig["type"])

    # The seeded config has both a virtual appliance (with stocked wear parts) and
    # task devices, so across all HK devices we expect both task and stock triggers.
    assert "task_overdue" in all_types
    assert "part_low_stock" in all_types
    assert "part_out_of_stock" in all_types


def _run_ws(token, commands):
    return asyncio.run(_ws_commands(token, commands))


def test_virtual_appliance_configuration_url_deep_links_to_panel(ha, ha_token):
    """The virtual appliance device's "Visit" link points at the panel detail page.

    Regression: the device page renders a ``homeassistant://`` ``configuration_url`` by
    replacing the scheme with ``/`` (``homeassistant://X`` -> ``/X``). A ``navigate/``
    action segment is NOT stripped, so ``homeassistant://navigate/home-keeper/...``
    rendered as a dead ``/navigate/...`` link and bounced to the default dashboard. The
    URL must be the bare in-app path so "Visit" lands on the appliance's panel page.
    """
    (devices_reply,) = _run_ws(ha_token, [{"type": "config/device_registry/list"}])

    def _hk_asset_identifier(device):
        for pair in device.get("identifiers", []):
            domain = pair[0] if isinstance(pair, (list, tuple)) else None
            value = pair[1] if isinstance(pair, (list, tuple)) and len(pair) > 1 else ""
            if domain == "home_keeper" and str(value).startswith("asset_"):
                return str(value)
        return None

    virtual_devices = [
        (d, _hk_asset_identifier(d))
        for d in devices_reply["result"]
        if _hk_asset_identifier(d)
    ]
    assert virtual_devices, "expected at least one virtual appliance device"

    for device, identifier in virtual_devices:
        asset_id = identifier[len("asset_") :]
        url = device.get("configuration_url")
        assert url == f"homeassistant://home-keeper/appliances/{asset_id}", url
        # The dead-link footgun: a `navigate/` segment renders as `/navigate/...`.
        assert "navigate" not in url, url


def test_asset_lifecycle_events(ha, ha_token):
    def action():
        call_service(ha, "home_keeper", "add_asset", {"name": "Asset event appliance"})

    events = _by_type(_run(ha_token, ["home_keeper_asset_created"], action, expected=1))
    assert (
        events["home_keeper_asset_created"][0]["asset_name"] == "Asset event appliance"
    )

    # Find and delete it, asserting the deletion event.
    assets = call_service(ha, "home_keeper", "list_assets", {}, return_response=True)
    body = assets.get("service_response", assets)
    asset_id = next(
        a["id"] for a in body["assets"] if a["name"] == "Asset event appliance"
    )

    def delete():
        call_service(ha, "home_keeper", "delete_asset", {"asset_id": asset_id})

    events = _by_type(_run(ha_token, ["home_keeper_asset_deleted"], delete, expected=1))
    assert events["home_keeper_asset_deleted"][0]["asset_id"] == asset_id
