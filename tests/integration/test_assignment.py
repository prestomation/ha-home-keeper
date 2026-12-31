"""The person of a task against the real Home Assistant container (#561).

The component tier covers a renamed and a deleted person. This file runs on the oldest
supported Home Assistant too, so it proves the services and the ``person`` states there.
"""

import pytest
import requests
from conftest import call_service, list_states

ROTATION = {"mode": "round_robin", "members": ["person.ana", "person.ben", "person.cy"]}


def _task(ha, task_id):
    resp = call_service(ha, "home_keeper", "list_tasks", {}, return_response=True)
    tasks = resp.get("service_response", resp)["tasks"]
    return next(task for task in tasks if task["id"] == task_id)


@pytest.fixture
def task_id(ha):
    resp = call_service(
        ha,
        "home_keeper",
        "add_task",
        {
            "name": "Rotation test",
            "interval": 1,
            "unit": "weeks",
            "rotation": ROTATION,
        },
        return_response=True,
    )
    made = resp.get("service_response", resp)["task_id"]
    yield made
    call_service(ha, "home_keeper", "delete_task", {"task_id": made})


def test_a_completion_passes_the_task_on_and_an_undo_gives_it_back(ha, task_id):
    assert _task(ha, task_id)["assignee"] == "person.ana"
    call_service(ha, "home_keeper", "complete_task", {"task_id": task_id})
    done = _task(ha, task_id)
    assert done["assignee"] == "person.ben"
    assert done["completions"][0]["assignee"] == "person.ana"
    call_service(
        ha,
        "home_keeper",
        "delete_completion",
        {"task_id": task_id, "ts": done["last_completed"]},
    )
    assert _task(ha, task_id)["assignee"] == "person.ana"


def test_a_completion_names_the_person_of_the_user(ha, task_id):
    """The token of this suite belongs to the onboarding user, who has a person."""
    call_service(ha, "home_keeper", "complete_task", {"task_id": task_id})
    who = _task(ha, task_id)["completions"][0]["who"]
    [state] = [s for s in list_states(ha) if s["entity_id"] == who]
    assert state["attributes"]["user_id"]


def test_an_unknown_person_is_refused(ha, task_id):
    # The oldest supported Home Assistant answers 500 for a refused service call.
    with pytest.raises(requests.HTTPError, match=r"400|500"):
        call_service(
            ha,
            "home_keeper",
            "update_task",
            {"task_id": task_id, "assignee": "person.nobody"},
        )
    assert _task(ha, task_id)["assignee"] == "person.ana"
