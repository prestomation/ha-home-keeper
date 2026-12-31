"""Integration tests against a real Home Assistant Docker container.

Verifies the seeded Home Keeper tasks produce the expected native entities, that
device-attached tasks get per-task device-page entities, and that completing /
adding tasks flows through the recurrence engine and updates entities.
"""

import json
import time
from zoneinfo import ZoneInfo

import websockets.sync.client
from conftest import HA_URL, call_service, get_state, list_states, poll_state

# The zone the test Home Assistant runs in (TZ in docker-compose.yml).
HA_ZONE = ZoneInfo("America/New_York")
_WS_URL = HA_URL.replace("http://", "ws://") + "/api/websocket"


def _list_tasks(ha):
    resp = call_service(ha, "home_keeper", "list_tasks", {}, return_response=True)
    return resp.get("service_response", resp)["tasks"]


def _todo_items(ha):
    """The to-do list's actual items, not just the count the entity state carries."""
    resp = call_service(
        ha,
        "todo",
        "get_items",
        {"entity_id": "todo.home_keeper_tasks"},
        return_response=True,
    )
    payload = resp.get("service_response", resp)
    return payload["todo.home_keeper_tasks"]["items"]


def _todo_summaries(ha):
    return [item["summary"] for item in _todo_items(ha)]


def test_todo_entity_exists_with_seeded_tasks(ha):
    state = get_state(ha, "todo.home_keeper_tasks")
    assert state is not None
    # State is the count of incomplete items; 4 seeded tasks are enabled.
    assert int(state["state"]) >= 1
    summaries = _todo_summaries(ha)
    # An armed one-off is a normal item...
    assert "Renew passport" in summaries
    # ...but the seeded "Renew car registration" is already completed, so it is
    # dormant (next_due None) and must not be on the list (#221).
    assert "Renew car registration" not in summaries


def test_completed_one_off_leaves_the_todo_list(ha):
    """Regression (#221): a do-once task retires from the to-do list once it's done.

    It used to sit there as an undated needs_action item forever — the entity only
    emits needs_action, so nothing short of deleting the task could clear it.
    """
    name = "One-off todo probe"
    resp = call_service(
        ha,
        "home_keeper",
        "add_task",
        {
            "name": name,
            "recurrence_type": "one-off",
            "due": "2026-07-15T09:00:00-04:00",
        },
        return_response=True,
    )
    task_id = resp.get("service_response", resp)["task_id"]
    try:
        assert name in _todo_summaries(ha), "an armed one-off belongs on the list"

        call_service(ha, "home_keeper", "complete_task", {"task_id": task_id})
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline and name in _todo_summaries(ha):
            time.sleep(1)
        assert name not in _todo_summaries(ha), "a completed one-off is dormant"

        # The reporter's other symptom: checking the stale item off again appended a
        # second completion. HA can no longer resolve an item that isn't listed...
        rejected = ha.post(
            f"{HA_URL}/api/services/todo/update_item",
            json={
                "entity_id": "todo.home_keeper_tasks",
                "item": name,
                "status": "completed",
            },
        )
        assert rejected.status_code >= 400
        # ...and the completion history stayed at the single real completion.
        task = next(t for t in _list_tasks(ha) if t["id"] == task_id)
        assert len(task["completions"]) == 1
    finally:
        call_service(ha, "home_keeper", "delete_task", {"task_id": task_id})


def test_todo_due_date_uses_home_assistants_timezone(ha):
    """Regression (#250): a UTC-stored next_due showed the previous local day.

    The container runs on America/New_York (ha_config/configuration.yaml), so a due
    time of 02:00 UTC is 22:00 the day before, locally. The entity used to call
    ``.date()`` on the parsed timestamp, which read the date in whatever offset the
    store happened to hold — the 15th here, one day past what the panel showed.

    This has to be an integration assertion: what is being pinned is the date Home
    Assistant's own ``todo.get_items`` hands to a card, a digest or an automation, and
    a unit test that stubs ``dt_util`` cannot see that contract.
    """
    name = "Timezone todo probe"
    resp = call_service(
        ha,
        "home_keeper",
        "add_task",
        {
            "name": name,
            "recurrence_type": "one-off",
            # A one-off's next_due is its stored due verbatim, so this pins the exact
            # offset the bug needs: 2026-07-14 22:00 EDT.
            "due": "2026-07-15T02:00:00+00:00",
        },
        return_response=True,
    )
    task_id = resp.get("service_response", resp)["task_id"]
    try:
        item = next(i for i in _todo_items(ha) if i["summary"] == name)
        assert item["due"] == "2026-07-14", (
            "the to-do item must be dated in HA's timezone, not the stored offset"
        )
        # The panel reads next_due directly, and the two surfaces must agree about
        # which day that instant falls on.
        task = next(t for t in _list_tasks(ha) if t["id"] == task_id)
        assert task["next_due"].startswith("2026-07-15T02:00:00"), (
            "the stored instant itself is correct and must not have been rewritten"
        )
    finally:
        call_service(ha, "home_keeper", "delete_task", {"task_id": task_id})


def test_todo_items_are_in_due_order(ha):
    """#699: ``todo.get_items`` gives the task that is due first at the top.

    The first 2 tasks are on 1 local date in the container's zone (America/New_York)
    and on 2 dates in UTC, so an order by the stored date fails here.
    """
    dues = {
        "Order probe C": "2026-07-16T16:00:00+00:00",
        "order probe b": "2026-07-15T16:00:00+00:00",
        "Order probe A": "2026-07-16T02:00:00+00:00",
    }
    task_ids = []
    try:
        for name, due in dues.items():
            resp = call_service(
                ha,
                "home_keeper",
                "add_task",
                {"name": name, "recurrence_type": "one-off", "due": due},
                return_response=True,
            )
            task_ids.append(resp.get("service_response", resp)["task_id"])
        items = _todo_items(ha)
        probes = [i["summary"] for i in items if i["summary"] in dues]
        assert probes == ["Order probe A", "order probe b", "Order probe C"]
        # The full list is in date order, and the items with no date are last.
        days = [i.get("due") or "9999" for i in items]
        assert days == sorted(days)
    finally:
        for task_id in task_ids:
            call_service(ha, "home_keeper", "delete_task", {"task_id": task_id})


def test_calendar_entity_exists(ha):
    state = get_state(ha, "calendar.home_keeper_upcoming_tasks")
    assert state is not None
    # Regression: a wear part's date-only last_replaced used to produce a tz-naive
    # next_due, which crashed the calendar's state computation -> "unavailable".
    assert state["state"] != "unavailable"


def test_wear_part_next_due_sensor_is_timezone_aware(ha):
    # The seeded water heater's anode rod is a wear item. Its derived next-due
    # timestamp sensor must report an aware datetime (not "unavailable" from a
    # naive-vs-aware comparison crash).
    sensor = next(
        (
            s
            for s in list_states(ha)
            if s["entity_id"].startswith("sensor.")
            and "anode_rod" in s["entity_id"]
            and s["entity_id"].endswith("_next_due")
        ),
        None,
    )
    assert sensor is not None, "expected a next-due sensor for the anode rod wear part"
    assert sensor["state"] not in ("unavailable", "unknown"), sensor["state"]
    # A timestamp device_class state is an aware ISO datetime; parsing must yield tz.
    from datetime import datetime

    assert datetime.fromisoformat(sensor["state"]).tzinfo is not None


def test_device_attached_task_creates_per_task_entities(ha):
    states = list_states(ha)
    ids = [s["entity_id"] for s in states]
    # The seeded "water filter" task has a device_id, so it gets button + sensor +
    # binary_sensor entities.
    assert any(
        (eid.startswith("button.") and "water_filter" in eid)
        or eid == "button.replace_water_filter_mark_done"
        for eid in ids
    ) or any("mark_done" in eid for eid in ids)
    assert any("next_due" in eid for eid in ids)
    assert any("overdue" in eid for eid in ids)


def test_overdue_binary_sensor_is_on_for_overdue_task(ha):
    states = list_states(ha)
    overdue = [
        s
        for s in states
        if s["entity_id"].endswith("_overdue") or "overdue" in s["entity_id"]
    ]
    assert overdue, "expected at least one overdue binary_sensor"
    # The seeded water filter is overdue.
    assert any(s["state"] == "on" for s in overdue)


def _wait_for_item(ha, summary, timeout=20):
    """Wait until the to-do list shows *summary*.

    A count read before the call can be stale: an earlier test's debounced refresh
    can still be pending, and a data change no longer reloads the entry. The item
    itself says that the new task arrived.
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if summary in _todo_summaries(ha):
            return
        time.sleep(1)
    raise TimeoutError(f"{summary!r} is not on the to-do list: {_todo_summaries(ha)}")


def test_add_task_service_creates_task(ha):
    call_service(
        ha,
        "home_keeper",
        "add_task",
        {
            "name": "Test clean gutters",
            "recurrence_type": "floating",
            "interval": 6,
            "unit": "months",
        },
    )
    _wait_for_item(ha, "Test clean gutters")


def test_add_fixed_task_with_naive_anchor_does_not_crash(ha):
    # Mirrors what the panel's datetime-local input sends (no timezone). The
    # backend must normalize it so recurrence math doesn't raise.
    call_service(
        ha,
        "home_keeper",
        "add_task",
        {
            "name": "Test water the plants",
            "recurrence_type": "fixed",
            "interval": 1,
            "freq": "DAILY",
            "anchor": "2026-01-01T07:30",
        },
    )
    _wait_for_item(ha, "Test water the plants")


def test_list_tasks_service_returns_response(ha):
    resp = call_service(ha, "home_keeper", "list_tasks", {}, return_response=True)
    # HA wraps service responses under "service_response".
    payload = resp.get("service_response", resp)
    assert "tasks" in payload
    assert isinstance(payload["tasks"], list)
    names = [t["name"] for t in payload["tasks"]]
    assert "Take medicine" in names


def test_add_task_accepts_and_round_trips_opaque_source(ha):
    # A contributing integration tags its task with a domain-namespaced source dict;
    # Home Keeper must accept it on the service and store it verbatim (see
    # docs/INTEGRATING.md).
    source = {
        "pawsistant": {
            "dog_id": "buddy",
            "event_type": "medicine",
            "schedule_id": "sched-1",
        }
    }
    call_service(
        ha,
        "home_keeper",
        "add_task",
        {
            "name": "Cross-integration medicine",
            "recurrence_type": "floating",
            "interval": 2,
            "unit": "weeks",
            "source": source,
        },
    )
    match = next(
        (t for t in _list_tasks(ha) if t.get("name") == "Cross-integration medicine"),
        None,
    )
    assert match is not None
    assert match["source"] == source


def test_complete_task_fires_event_with_source_and_origin(ha):
    # Completing a task fires home_keeper_task_completed carrying the opaque source and
    # the caller's origin; an automation mirrors them into input_text helpers so we can
    # assert over REST. This is what makes two-way sync ("the same button") possible.
    origin = "pawsistant-itest"
    source = {"pawsistant": {"schedule_id": "evt-sched"}}
    call_service(
        ha,
        "home_keeper",
        "add_task",
        {
            "name": "Event payload probe",
            "recurrence_type": "floating",
            "interval": 1,
            "unit": "days",
            "source": source,
        },
    )
    task_id = next(
        t["id"] for t in _list_tasks(ha) if t["name"] == "Event payload probe"
    )

    call_service(
        ha, "home_keeper", "complete_task", {"task_id": task_id, "origin": origin}
    )

    # The capture automation records the last completion's origin/source.
    poll_state(
        ha,
        "input_text.hk_last_completed_origin",
        lambda s: s == origin,
    )
    captured_source = get_state(ha, "input_text.hk_last_completed_source")["state"]
    assert "pawsistant" in captured_source and "evt-sched" in captured_source


def test_complete_task_without_origin_reports_none(ha):
    # A manual / Home-Keeper-UI completion passes no origin; the event's origin is null
    # so listeners treat it as "not mine" and mirror it.
    task_id = next(t["id"] for t in _list_tasks(ha) if t["name"] == "Take medicine")
    call_service(ha, "home_keeper", "complete_task", {"task_id": task_id})
    poll_state(ha, "input_text.hk_last_completed_origin", lambda s: s == "none")


def _ws_call(ha, payload):
    """Send one Home Keeper websocket command and return its result payload."""
    token = ha.headers["Authorization"].split(" ", 1)[1]
    with websockets.sync.client.connect(_WS_URL) as ws:
        msg = json.loads(ws.recv())
        assert msg["type"] == "auth_required"
        ws.send(json.dumps({"type": "auth", "access_token": token}))
        msg = json.loads(ws.recv())
        assert msg["type"] == "auth_ok", f"auth failed: {msg}"
        ws.send(json.dumps({"id": 1, **payload}))
        msg = json.loads(ws.recv())
        return msg


def test_complete_task_websocket_completed_at_persists(ha):
    # Regression: ws_complete_task used to drop completed_at entirely even though
    # the service and store already supported back-dating (issue #143 gap). This
    # exercises the websocket command directly (not the service) to cover the fix.
    call_service(
        ha,
        "home_keeper",
        "add_task",
        {
            "name": "WS back-date probe",
            "recurrence_type": "floating",
            "interval": 1,
            "unit": "days",
        },
    )
    task_id = next(
        t["id"] for t in _list_tasks(ha) if t["name"] == "WS back-date probe"
    )
    try:
        back_dated = "2026-01-05T09:00:00-04:00"
        result = _ws_call(
            ha,
            {
                "type": "home_keeper/complete_task",
                "task_id": task_id,
                "completed_at": back_dated,
            },
        )
        assert result["success"], result
        assert result["result"]["task"]["last_completed"] == back_dated
    finally:
        call_service(ha, "home_keeper", "delete_task", {"task_id": task_id})


def test_move_completion_websocket_command_persists(ha):
    old_ts = "2026-01-01T09:00:00-04:00"
    new_ts = "2026-01-12T09:00:00-04:00"
    call_service(
        ha,
        "home_keeper",
        "add_task",
        {
            "name": "WS move completion probe",
            "recurrence_type": "floating",
            "interval": 30,
            "unit": "days",
            "last_completed": old_ts,
        },
    )
    task_id = next(
        t["id"] for t in _list_tasks(ha) if t["name"] == "WS move completion probe"
    )
    try:
        result = _ws_call(
            ha,
            {
                "type": "home_keeper/move_completion",
                "task_id": task_id,
                "old_ts": old_ts,
                "new_ts": new_ts,
            },
        )
        assert result["success"], result
        assert result["result"]["task"]["completions"] == [{"ts": new_ts}]
        assert result["result"]["task"]["last_completed"] == new_ts
    finally:
        call_service(ha, "home_keeper", "delete_task", {"task_id": task_id})


def test_move_completion_service_fires_uncompleted_then_completed(ha):
    # Modeled as "undo, then redo at the new time": both events fire so existing
    # automations/integrations that already react to completions/uncompletions see
    # the move without a new event type to learn (issue #143).
    old_ts = "2026-01-01T09:00:00-04:00"
    new_ts = "2026-01-10T09:00:00-04:00"
    call_service(
        ha,
        "home_keeper",
        "add_task",
        {
            "name": "Move completion probe",
            "recurrence_type": "floating",
            "interval": 30,
            "unit": "days",
            "last_completed": old_ts,
        },
    )
    task_id = next(
        t["id"] for t in _list_tasks(ha) if t["name"] == "Move completion probe"
    )
    try:
        seeded = next(t for t in _list_tasks(ha) if t["id"] == task_id)
        assert seeded["completions"] == [{"ts": old_ts}]

        call_service(
            ha,
            "home_keeper",
            "move_completion",
            {"task_id": task_id, "old_ts": old_ts, "new_completed_at": new_ts},
        )

        # task_uncompleted fired first, carrying the old ts as an extra.
        poll_state(ha, "input_text.hk_last_uncompleted_ts", lambda s: s == old_ts)
        # task_completed fired second, with no caller-supplied origin.
        poll_state(ha, "input_text.hk_last_completed_origin", lambda s: s == "none")

        moved = next(t for t in _list_tasks(ha) if t["id"] == task_id)
        assert moved["completions"] == [{"ts": new_ts}]
        assert moved["last_completed"] == new_ts
    finally:
        call_service(ha, "home_keeper", "delete_task", {"task_id": task_id})


def test_move_completion_unknown_ts_rejected(ha):
    call_service(
        ha,
        "home_keeper",
        "add_task",
        {
            "name": "Move completion missing ts probe",
            "recurrence_type": "floating",
            "interval": 30,
            "unit": "days",
        },
    )
    task_id = next(
        t["id"]
        for t in _list_tasks(ha)
        if t["name"] == "Move completion missing ts probe"
    )
    try:
        r = ha.post(
            f"{HA_URL}/api/services/home_keeper/move_completion",
            json={
                "task_id": task_id,
                "old_ts": "2000-01-01T00:00:00+00:00",
                "new_completed_at": "2026-01-01T00:00:00+00:00",
            },
        )
        assert r.status_code >= 400, "expected rejection for an unknown old_ts"
    finally:
        call_service(ha, "home_keeper", "delete_task", {"task_id": task_id})


def _find_button_by_name(ha, name_substr):
    """Return (entity_id, friendly_name) of a button whose name contains a substring."""
    for s in list_states(ha):
        if not s["entity_id"].startswith("button."):
            continue
        fn = s.get("attributes", {}).get("friendly_name", "")
        if name_substr in fn:
            return s["entity_id"], fn
    return None, None


def test_renaming_task_updates_device_entity_name(ha):
    # Regression: HA caches an entity's computed name, and a plain coordinator
    # refresh leaves it stale. A task rename must reload the entry so the
    # device-page entity (and the self-owned device) pick up the new name.
    resp = call_service(
        ha,
        "home_keeper",
        "add_task",
        {
            "name": "Rename probe original",
            "recurrence_type": "floating",
            "interval": 3,
            "unit": "months",
            # Any device_id gives the task per-task entities; an unknown one lands
            # them on a self-owned device named after the task.
            "device_id": "rename_probe_fake_device",
        },
        return_response=True,
    )
    task_id = resp.get("service_response", resp)["task_id"]
    try:
        eid = None
        for _ in range(20):
            eid, _before = _find_button_by_name(ha, "Rename probe original")
            if eid:
                break
            time.sleep(1)
        assert eid, "expected a mark-done button for the new device-attached task"

        call_service(
            ha,
            "home_keeper",
            "update_task",
            {"task_id": task_id, "name": "Rename probe renamed"},
        )

        # The entity id is stable (keyed by unique_id); only its name changes.
        after = None
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            state = get_state(ha, eid)
            after = (state or {}).get("attributes", {}).get("friendly_name", "")
            if "renamed" in after:
                break
            time.sleep(1)
        assert after and "Rename probe renamed" in after, (
            f"device entity name did not update after rename: {after!r}"
        )
    finally:
        call_service(ha, "home_keeper", "delete_task", {"task_id": task_id})


def test_completing_a_fixed_task_before_its_time_of_day_moves_it_on(ha):
    """Regression (#331): the end-to-end shape the reporter saw.

    Anchored an hour ahead, so the completion lands *before* the occurrence the task
    is showing — the window in which the due date used to come back unchanged while
    the completion was still logged.
    """
    from datetime import datetime, timedelta

    anchor = datetime.now().astimezone() + timedelta(hours=1)
    name = "Test fixed completion probe"
    call_service(
        ha,
        "home_keeper",
        "add_task",
        {
            "name": name,
            "recurrence_type": "fixed",
            "interval": 1,
            "freq": "DAILY",
            "anchor": anchor.isoformat(),
        },
    )
    task_id = next(t["id"] for t in _list_tasks(ha) if t["name"] == name)
    try:
        before = next(t for t in _list_tasks(ha) if t["id"] == task_id)["next_due"]
        call_service(ha, "home_keeper", "complete_task", {"task_id": task_id})
        after = next(t for t in _list_tasks(ha) if t["id"] == task_id)
        assert after["next_due"] != before, "next_due did not move (#331)"
        # Next day at the same local wall clock. Adding 24 hours to the stored
        # fixed-offset string is 1 hour off on the eve of a DST change (this test
        # failed on 2026-10-31); the pinned cases are in
        # tests/unit/test_recurrence_fixed.py.
        local = datetime.fromisoformat(before).astimezone(HA_ZONE)
        expected = datetime.combine(
            local.date() + timedelta(days=1), local.time(), tzinfo=HA_ZONE
        )
        assert datetime.fromisoformat(after["next_due"]) == expected
        assert len(after["completions"]) == 1
    finally:
        call_service(ha, "home_keeper", "delete_task", {"task_id": task_id})


def test_a_utc_anchor_schedules_at_the_local_hour_it_names(ha):
    """A UTC-spelled anchor — what the panel sends — must resolve to the local hour the
    user chose, not to the UTC one.

    The DST half of this is only provable against a clock the test cannot move, so the
    travelling-across-a-transition case lives in
    ``tests/unit/test_recurrence_fixed.py`` and property R5c. What this pins is the
    wiring: that the value leaving the service reads at the intended wall clock once it
    has been through storage and back.
    """
    from datetime import UTC, datetime, timedelta

    anchor = datetime.now().astimezone() + timedelta(hours=1)
    name = "Test fixed utc anchor probe"
    call_service(
        ha,
        "home_keeper",
        "add_task",
        {
            "name": name,
            "recurrence_type": "fixed",
            "interval": 1,
            "freq": "DAILY",
            # Same instant, spelled in UTC — what the panel sends today.
            "anchor": anchor.astimezone(UTC).isoformat(),
        },
    )
    task_id = next(t["id"] for t in _list_tasks(ha) if t["name"] == name)
    try:
        task = next(t for t in _list_tasks(ha) if t["id"] == task_id)
        due = datetime.fromisoformat(task["next_due"]).astimezone()
        assert (due.hour, due.minute) == (anchor.hour, anchor.minute), (
            f"anchored {anchor.isoformat()} but next_due reads {due.isoformat()}"
        )
    finally:
        call_service(ha, "home_keeper", "delete_task", {"task_id": task_id})
