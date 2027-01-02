"""``usage``: the used amount, the limit and the time limit as fields.

The amounts must be the ones that make a task due, so the tests compare them with
``reconcile`` and ``sensor_tasks`` and not only with fixed numbers.
"""

from __future__ import annotations

import copy
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import hk_assets as assets_model
import hk_models as models
import hk_reconcile as reconcile
import hk_sensor_tasks as sensor_tasks
import hk_usage as usage
import pytest

NOW = datetime(2026, 7, 11, 9, 0, tzinfo=UTC)
KEYS = {"consumed", "target", "remaining", "percent", "unit", "backstop_due"}


def _meter(**sensor) -> dict:
    task = models.build_task(
        {
            "name": "Change the oil",
            "recurrence_type": "sensor",
            "sensor": {
                "entity_id": "sensor.odometer",
                "mode": "usage",
                "target": 10000,
                "baseline": 5000,
                **sensor,
            },
        },
        now=NOW,
    )
    return task


def _meter_usage(task: dict, reading: float | None = None, tz=UTC):
    return usage.meter_usage(task, lambda cfg: reading, tz=tz)


# ── a meter task ─────────────────────────────────────────────────────────────
def test_a_meter_task_gives_all_6_fields():
    task = _meter(unit="km", also_every={"interval": 12, "unit": "months"})
    assert _meter_usage(task, 7500.12345) == {
        "consumed": 2500.123,
        "target": 10000.0,
        "remaining": 7499.877,
        "percent": 25.0,
        "unit": "km",
        "backstop_due": "2027-07-11T09:00:00+00:00",
    }


def test_the_reader_gets_the_sensor_block():
    seen = []
    task = _meter(attribute="total")
    usage.meter_usage(task, lambda cfg: seen.append(cfg), tz=UTC)
    assert seen == [task["sensor"]]


@pytest.mark.parametrize(
    ("reading", "baseline"), [(None, 5000), (7500, None), (None, None)]
)
def test_an_unknown_amount_is_null_and_the_target_stays(reading, baseline):
    task = _meter()
    task["sensor"]["baseline"] = baseline
    assert _meter_usage(task, reading) == {
        "consumed": None,
        "target": 10000.0,
        "remaining": None,
        "percent": None,
        "unit": None,
        "backstop_due": None,
    }


def test_a_reading_below_the_start_counts_as_zero():
    used = _meter_usage(_meter(), 4000)
    assert (used["consumed"], used["remaining"], used["percent"]) == (0, 10000, 0)


def test_a_passed_target_gives_a_negative_rest_and_100_percent():
    used = _meter_usage(_meter(), 16000)
    assert (used["consumed"], used["remaining"], used["percent"]) == (11000, -1000, 100)


def test_the_percent_has_1_decimal():
    assert _meter_usage(_meter(target=3, baseline=0), 1)["percent"] == 33.3


@pytest.mark.parametrize("target", [0, -1, None, "many"])
def test_a_broken_target_gives_no_usage(target):
    """1 hand-edited record must not stop the reply for every other task."""
    task = _meter()
    task["sensor"]["target"] = target
    assert _meter_usage(task, 7500) is None


def test_a_small_target_still_gives_a_usage():
    assert _meter_usage(_meter(target=0.5, baseline=0), 0.25)["percent"] == 50


@pytest.mark.parametrize(
    "data",
    [
        {"recurrence_type": "floating", "interval": 1, "unit": "months"},
        {
            "recurrence_type": "sensor",
            "sensor": {
                "entity_id": "sensor.x",
                "mode": "threshold",
                "comparison": ">",
                "value": 3,
            },
        },
    ],
)
def test_another_kind_of_task_has_no_usage(data):
    task = models.build_task({"name": "Other", **data}, now=NOW)
    assert _meter_usage(task, 5) is None


def test_the_time_limit_uses_the_given_zone():
    """The daylight-saving change of Berlin is in the interval, so UTC is 1 hour off."""
    berlin = ZoneInfo("Europe/Berlin")
    task = _meter(also_every={"interval": 5, "unit": "months"})
    due = _meter_usage(task, 1, tz=berlin)["backstop_due"]
    assert due == "2026-12-11T11:00:00+01:00"
    assert due == sensor_tasks.backstop_due(task, task["sensor"], tz=berlin).isoformat()


# ── a counted wear item ──────────────────────────────────────────────────────
def _machine(uses: int = 0, **part) -> tuple[dict, dict]:
    """1 appliance with a counted part, a plain part, their tasks and 1 other task."""
    asset = assets_model.build_asset(
        {
            "name": "Coffee machine",
            "parts": [
                {
                    "id": "descaler",
                    "name": "Descaler",
                    "type": "wear",
                    "replace_interval": 70,
                    "replace_unit": "uses",
                    **part,
                },
                {"id": "cup", "name": "Cup"},
            ],
        },
        now=NOW,
    )
    other = models.build_task(
        {"name": "Other", "interval": 1, "unit": "months"}, now=NOW
    )
    assets = {asset["id"]: asset}
    tasks, _ = reconcile.reconcile_part_tasks(assets, {other["id"]: other}, now=NOW)
    for task in tasks.values():
        if reconcile.is_use_task(task):
            task["completions"] = [
                {"ts": (NOW + timedelta(hours=n)).isoformat()} for n in range(uses)
            ]
    return assets, tasks


def _pair(tasks: dict) -> tuple[dict, dict]:
    made = [t for t in tasks.values() if reconcile.part_source(t)]
    [use] = [t for t in made if reconcile.is_use_task(t)]
    [replace] = [t for t in made if not reconcile.is_use_task(t)]
    return use, replace


def _listed(assets: dict, tasks: dict, read=lambda cfg: None) -> dict:
    listed = usage.tasks_with_usage(assets, tasks, read, tz=UTC)
    assert [t["id"] for t in listed] == list(tasks)
    return {t["id"]: t for t in listed}


SEVENTEEN = {
    "consumed": 17,
    "target": 70,
    "remaining": 53,
    "percent": 24.3,
    "unit": "uses",
    "backstop_due": "2027-07-11T09:00:00+00:00",
}


def test_both_tasks_and_the_part_show_17_of_70():
    assets, tasks = _machine(17, replace_also_every={"interval": 12, "unit": "months"})
    use, replace = _pair(tasks)
    listed = _listed(assets, tasks)
    assert listed[use["id"]]["usage"] == SEVENTEEN
    assert listed[replace["id"]]["usage"] == SEVENTEEN
    [asset] = usage.assets_with_usage(assets, tasks, tz=UTC)
    assert asset["parts"][0]["usage"] == SEVENTEEN


def test_the_2_tasks_do_not_share_1_dict():
    assets, tasks = _machine(1)
    use, replace = _pair(tasks)
    listed = _listed(assets, tasks)
    assert listed[use["id"]]["usage"] is not listed[replace["id"]]["usage"]


def test_a_replacement_and_an_import_count_as_they_do_for_the_due_date():
    assets, tasks = _machine(5, carried_uses=10)
    use, replace = _pair(tasks)
    assert _listed(assets, tasks)[use["id"]]["usage"]["consumed"] == 15
    replace["last_completed"] = (NOW + timedelta(hours=2)).isoformat()
    used = _listed(assets, tasks)[use["id"]]["usage"]
    assert used["consumed"] == 2
    assert used["backstop_due"] is None


def test_every_other_task_and_part_is_the_stored_record():
    assets, tasks = _machine(3)
    listed = _listed(assets, tasks)
    [other] = [t for t in tasks.values() if t["name"] == "Other"]
    assert listed[other["id"]] is other
    [asset] = usage.assets_with_usage(assets, tasks, tz=UTC)
    [stored] = assets.values()
    assert asset["parts"][1] is stored["parts"][1]


def test_an_appliance_without_a_count_is_the_stored_record():
    assets, tasks = _machine(replace_unit="months")
    [asset] = usage.assets_with_usage(assets, tasks, tz=UTC)
    assert asset is next(iter(assets.values()))
    assert all("usage" not in t for t in _listed(assets, tasks).values())


def test_the_stored_records_do_not_change():
    assets, tasks = _machine(3)
    meter = _meter()
    tasks[meter["id"]] = meter
    before = copy.deepcopy((assets, tasks))
    listed = _listed(assets, tasks, lambda cfg: 6000)
    usage.assets_with_usage(assets, tasks, tz=UTC)
    assert (assets, tasks) == before
    assert listed[meter["id"]]["usage"]["consumed"] == 1000
    assert set(listed[meter["id"]]["usage"]) == KEYS
    assert {k: v for k, v in listed[meter["id"]].items() if k != "usage"} == meter


# ── a listed part goes back to a service ─────────────────────────────────────
def test_the_usage_of_a_listed_part_is_dropped():
    listed = {
        "name": "A",
        "usage": {},
        "file_name": "a.pdf",
        "file_content_type": "application/pdf",
        "file_size": 9,
        "cost": None,
        "stock": 0,
        "vendor": "",
        "create_buy_task": False,
    }
    assert usage.sendable_part(listed, {"name", "cost", "stock"}) == {
        "name": "A",
        "stock": 0,
        "vendor": "",
        "create_buy_task": False,
    }


@pytest.mark.parametrize("value", [None, "text", ["usage"]])
def test_a_value_that_is_no_part_goes_to_the_schema(value):
    assert usage.sendable_part(value, {"usage"}) is value


def test_null_in_a_field_that_needs_a_value_goes_to_the_schema():
    part = {"id": None, "type": None, "stok": None, "cost": None}
    assert usage.sendable_part(part, {"cost"}) == {
        "id": None,
        "type": None,
        "stok": None,
    }
