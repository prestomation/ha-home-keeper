"""The examples of the guide page "Use Home Keeper through services" work.

The page is for a reader who copies the examples, and an AI agent does that without a
check. So this test reads them from the page and runs them in the order of the page.
"""

import re
from pathlib import Path

import pytest
import yaml
from conftest import HA_URL, call_service

PAGE = (
    Path(__file__).resolve().parents[2]
    / "docs"
    / "guide"
    / "automation"
    / "use-services.md"
)
METER = "sensor.fridge_water_used"


def _examples():
    text = PAGE.read_text(encoding="utf-8")
    blocks = re.findall(r"```yaml\n(.*?)```", text, flags=re.DOTALL)
    return [yaml.safe_load(block) for block in blocks]


def _reply(ha, service, data=None):
    resp = call_service(ha, "home_keeper", service, data, return_response=True)
    return resp["service_response"]


def _tasks(ha):
    return {t["name"]: t for t in _reply(ha, "list_tasks")["tasks"]}


def _delete_examples(ha):
    for asset in _reply(ha, "list_assets")["assets"]:
        if asset["name"] == "Coffee machine":
            call_service(ha, "home_keeper", "delete_asset", {"asset_id": asset["id"]})
    task = _tasks(ha).get("Change the water filter of the fridge")
    if task:
        call_service(ha, "home_keeper", "delete_task", {"task_id": task["id"]})


@pytest.fixture
def clean(ha):
    # The container can keep its store between runs, and 2 equal names are an error.
    _delete_examples(ha)
    ha.post(f"{HA_URL}/api/states/{METER}", json={"state": "120"}).raise_for_status()
    yield
    _delete_examples(ha)
    ha.delete(f"{HA_URL}/api/states/{METER}")


def test_the_examples_work_in_the_order_of_the_page(ha, clean):
    examples = _examples()
    assert [e["action"].removeprefix("home_keeper.") for e in examples] == [
        "add_asset",
        "complete_task",
        "list_tasks",
        "update_part",
        "add_task",
        "notify",
    ]
    replies = {}
    for example in examples:
        domain, service = example["action"].split(".")
        wants_reply = service in ("list_tasks", "notify")
        replies[service] = call_service(
            ha, domain, service, example.get("data"), return_response=wants_reply
        )

    listed = replies["list_tasks"]["service_response"]["tasks"]
    usage = {t["name"]: t["usage"] for t in listed if "usage" in t}
    for name in ("Use Coffee machine", "Replace Descaler (Coffee machine)"):
        assert (usage[name]["consumed"], usage[name]["target"]) == (1, 200)
        assert usage[name]["backstop_due"]
    tasks = _tasks(ha)
    after = tasks["Use Coffee machine"]["usage"]
    assert (after["consumed"], after["target"]) == (1, 150)
    meter = tasks["Change the water filter of the fridge"]["usage"]
    assert (meter["target"], meter["unit"]) == (500, "L")
    assert set(replies["notify"]["service_response"]) == {"matched", "sent"}
