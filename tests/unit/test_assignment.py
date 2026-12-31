"""The assignee and the rotation of a task (#561)."""

from datetime import UTC, datetime, timedelta

import hk_assignment as a
import hk_models as models
import hk_recurrence as r
import pytest
from asserts import raises_exactly

NOW = datetime(2026, 6, 1, 9, tzinfo=UTC)
ANA, BEN, CY = "person.ana", "person.ben", "person.cy"


def _build(**extra) -> dict:
    payload = {"name": "Bins", "interval": 1, "unit": "weeks", **extra}
    return models.build_task(payload, now=NOW)


def _rotation(mode="round_robin", members=(ANA, BEN, CY), **extra) -> dict:
    return {"mode": mode, "members": list(members), **extra}


def _complete(task, days, who=None, gone=()) -> dict:
    """The completion *days* after NOW, as the store runs it."""
    when = NOW + timedelta(days=days)
    done = r.apply_completion(
        dict(task), when, now=when, metadata={"who": who} if who else {}
    )
    a.advance(done, when.isoformat(), gone=gone)
    return done


def _undo(task) -> dict:
    ts = task["last_completed"]
    back = r.remove_completion(dict(task), ts, now=NOW + timedelta(days=90))
    a.undo(task, back, ts)
    return back


# ── input ────────────────────────────────────────────────────────────────────


def test_a_new_task_has_no_person():
    task = _build()
    assert task["assignee"] is None
    assert task["rotation"] is None


@pytest.mark.parametrize("empty", [None, ""])
def test_an_empty_person_clears_the_assignee(empty):
    task = models.merge_update(_build(assignee=ANA), {"assignee": empty}, now=NOW)
    assert task["assignee"] is None


@pytest.mark.parametrize(
    "bad",
    [
        "Ana",
        "user.ana",
        "person.",
        "person.Ana",
        "xperson.ana",
        5,
        "person.a b",
        "person." + "a" * 249,
    ],
)
def test_text_that_is_not_a_person_id_is_refused(bad):
    with raises_exactly(models.TaskValidationError, f"not a person entity id: {bad!r}"):
        _build(assignee=bad)


def test_the_longest_entity_id_is_accepted():
    longest = "person." + "a" * 248
    assert _build(assignee=longest)["assignee"] == longest


def test_a_rotation_gets_its_mode_its_start_and_its_first_person():
    task = _build(rotation={"members": [ANA, "", BEN, ANA]})
    assert task["rotation"] == {
        "mode": "round_robin",
        "members": [ANA, BEN],
        "since": NOW.isoformat(),
    }
    assert task["assignee"] == ANA


def test_a_named_assignee_wins_over_the_first_member():
    assert _build(assignee=BEN, rotation=_rotation())["assignee"] == BEN


@pytest.mark.parametrize("empty", [None, "", {}, {"members": []}, {"members": None}])
def test_a_rotation_with_no_members_is_no_rotation(empty):
    task = _build(assignee=ANA, rotation=_rotation())
    task = models.merge_update(task, {"rotation": empty}, now=NOW)
    assert task["rotation"] is None
    assert task["assignee"] == ANA


@pytest.mark.parametrize(
    ("bad", "message"),
    [
        ([ANA], "rotation must be a mapping"),
        ({"mode": "random", "members": [ANA]}, "invalid rotation mode: 'random'"),
        ({"members": ANA}, "rotation members must be a list"),
        ({"members": ["ana"]}, "not a person entity id: 'ana'"),
        (
            {"members": [f"person.p{i}" for i in range(51)]},
            "a rotation has at most 50 members",
        ),
    ],
)
def test_a_bad_rotation_is_refused(bad, message):
    with raises_exactly(models.TaskValidationError, message):
        _build(rotation=bad)


def test_a_rotation_takes_50_members():
    members = [f"person.p{i}" for i in range(50)]
    assert _build(rotation={"members": members})["rotation"]["members"] == members


def test_a_bad_start_time_is_refused():
    with pytest.raises(models.TaskValidationError):
        _build(rotation=_rotation(since="soon"))


def test_a_stated_start_time_is_kept_and_gets_the_zone():
    kept = _build(rotation=_rotation(since="2026-01-02T03:04:05+02:00"))
    assert kept["rotation"]["since"] == "2026-01-02T03:04:05+02:00"
    naive = _build(rotation=_rotation(since="2026-01-02T03:04:05"))
    assert naive["rotation"]["since"] == "2026-01-02T03:04:05+00:00"


def test_only_a_new_person_starts_the_count_again():
    later = NOW + timedelta(days=30)
    task = _build(rotation=_rotation(members=[ANA, BEN]))

    def _since(members, mode="fewest"):
        edit = {"rotation": {"mode": mode, "members": members}}
        return models.merge_update(task, edit, now=later)["rotation"]["since"]

    assert _since([BEN, ANA]) == NOW.isoformat()
    assert _since([BEN]) == NOW.isoformat()
    assert _since([ANA, BEN, CY]) == later.isoformat()
    assert _since([ANA, CY]) == later.isoformat()


def test_an_edit_of_another_field_keeps_the_person():
    task = _build(assignee=BEN, rotation=_rotation())
    renamed = models.merge_update(task, {"name": "Trash"}, now=NOW + timedelta(days=1))
    assert renamed["assignee"] == BEN
    assert renamed["rotation"] == task["rotation"]


def test_a_task_with_a_rotation_always_has_a_person():
    task = _build(assignee=BEN, rotation=_rotation())
    assert models.merge_update(task, {"assignee": None}, now=NOW)["assignee"] == ANA
    turned = models.merge_update(
        _build(), {"rotation": _rotation(members=[CY])}, now=NOW
    )
    assert turned["assignee"] == CY


def test_a_locked_field_stays():
    task = _build(assignee=ANA)
    task["managed_by"] = {"locked_fields": ["assignee"]}
    assert models.merge_update(task, {"assignee": BEN}, now=NOW)["assignee"] == ANA


def test_persons_of_a_task():
    assert a.persons_of(_build()) == set()
    assert a.persons_of(_build(assignee=CY)) == {CY}
    task = _build(assignee=CY, rotation=_rotation(members=[ANA, BEN]))
    assert a.persons_of(task) == {ANA, BEN, CY}
    assert a.persons_of({"name": "stored by an older version"}) == set()


# ── taking turns ─────────────────────────────────────────────────────────────


def test_each_completion_passes_the_task_on():
    task = _build(rotation=_rotation())
    held = []
    for day in range(4):
        held.append(task["assignee"])
        task = _complete(task, day)
    assert held == [ANA, BEN, CY, ANA]
    assert [e["assignee"] for e in task["completions"]] == held


def test_the_next_person_comes_after_the_assigned_one():
    """Decision 4A: Cy did it for Ana, and Ben is still next."""
    assert _complete(_build(rotation=_rotation()), 0, who=CY)["assignee"] == BEN


def test_a_task_with_no_rotation_keeps_its_person():
    done = _complete(_build(assignee=ANA), 0)
    assert done["assignee"] == ANA
    assert done["completions"][0]["assignee"] == ANA


def test_a_task_with_no_person_records_none():
    done = _complete(_build(), 0)
    assert "assignee" not in done["completions"][0]
    assert done["assignee"] is None


def test_a_person_outside_the_list_hands_over_to_its_start():
    task = _build(assignee="person.guest", rotation=_rotation())
    assert _complete(task, 0)["assignee"] == ANA


def test_a_completion_that_fills_in_the_log_moves_no_person():
    task = _complete(_build(rotation=_rotation()), 10)
    assert task["assignee"] == BEN
    earlier = _complete(task, 3)
    assert earlier["assignee"] == BEN
    assert [e.get("assignee") for e in earlier["completions"]].count(None) == 1


def test_a_skip_moves_no_person():
    task = _build(rotation=_rotation())
    assert r.skip_occurrence(dict(task), now=NOW)["assignee"] == ANA


def test_a_one_off_stays_with_its_person():
    task = models.build_task(
        {"name": "Paint", "due": NOW.isoformat(), "rotation": _rotation()}, now=NOW
    )
    assert _complete(task, 0)["assignee"] == ANA


# ── the fewest completions ───────────────────────────────────────────────────


def test_the_person_with_the_fewest_completions_is_next():
    task = _build(rotation=_rotation("fewest"))
    for day, who in enumerate([ANA, ANA, BEN]):
        task = _complete(task, day, who=who)
    assert task["assignee"] == CY
    task = _complete(task, 4, who=CY)
    # Ben and Cy have 1 each. The order after Cy is Ana, Ben, so Ben comes first.
    assert task["assignee"] == BEN


def test_a_tie_goes_to_the_next_person_in_the_list():
    """Decision 4A in this mode: the order after the assigned person decides a tie."""
    task = _build(assignee=BEN, rotation=_rotation("fewest"))
    assert _complete(task, 0, who="person.guest")["assignee"] == CY


def test_a_person_can_keep_the_task_until_the_counts_match():
    task = _build(rotation=_rotation("fewest", members=[ANA, BEN]))
    for day in range(3):
        task = _complete({**task, "assignee": BEN}, day, who=BEN)
    assert task["assignee"] == ANA
    assert _complete(task, 4, who=ANA)["assignee"] == ANA


def test_a_completion_with_no_person_counts_for_the_assigned_one():
    task = _complete(_build(rotation=_rotation("fewest", members=[ANA, BEN])), 0, ANA)
    assert task["assignee"] == BEN
    # Ben uses a wall button, so Home Keeper does not know who did it.
    assert _complete(task, 1)["assignee"] == ANA


def test_a_new_person_starts_equal():
    task = _build(rotation=_rotation("fewest", members=[ANA, BEN]))
    for day in range(10):
        task = _complete(task, day, who=task["assignee"])
    task = models.merge_update(
        task, {"rotation": _rotation("fewest")}, now=NOW + timedelta(days=10)
    )
    turns = []
    for day in range(11, 17):
        turns.append(task["assignee"])
        task = _complete(task, day, who=task["assignee"])
    assert sorted(turns) == sorted([ANA, BEN, CY] * 2)


def test_a_completion_at_the_start_time_counts():
    task = _build(rotation=_rotation("fewest", members=[ANA, BEN]))
    task["completions"] = [
        {"ts": (NOW - timedelta(seconds=1)).isoformat(), "who": BEN},
        {"ts": NOW.isoformat(), "who": ANA},
    ]
    assert a.next_assignee(task, BEN) == BEN


# ── a person that is gone ────────────────────────────────────────────────────


@pytest.mark.parametrize("mode", ["round_robin", "fewest"])
def test_a_removed_person_leaves_at_the_next_completion(mode):
    task = _build(rotation=_rotation(mode))
    done = _complete(task, 0, gone={BEN})
    assert done["assignee"] == CY
    assert done["rotation"]["members"] == [ANA, CY]
    assert done["rotation"]["mode"] == mode


def test_the_person_after_a_removed_assignee_is_next():
    done = _complete(_build(assignee=BEN, rotation=_rotation()), 0, gone={BEN})
    assert done["assignee"] == CY


def test_the_last_person_that_leaves_ends_the_rotation():
    done = _complete(_build(rotation=_rotation(members=[ANA])), 0, gone={ANA})
    assert done["assignee"] is None
    assert done["rotation"] is None


def test_a_removed_person_leaves_a_task_with_no_rotation():
    assert _complete(_build(assignee=ANA), 0, gone={ANA})["assignee"] is None


# ── undo ─────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("mode", ["round_robin", "fewest"])
def test_an_undo_gives_the_task_back(mode):
    task = _build(rotation=_rotation(mode))
    first = _complete(task, 0, who=ANA)
    second = _complete(first, 1, who=ANA)
    assert _undo(second)["assignee"] == first["assignee"]
    assert _undo(_undo(second))["assignee"] == ANA


def test_an_undo_keeps_a_person_that_a_user_picked_since():
    done = _complete(_build(rotation=_rotation()), 0)
    assert (
        _undo({**done, "assignee": ANA, "rotation": _rotation(members=[ANA, CY])})[
            "assignee"
        ]
        == ANA
    )
    assert _undo({**done, "assignee": CY})["assignee"] == CY


def test_an_undo_of_an_older_completion_keeps_the_person():
    task = _complete(_complete(_build(rotation=_rotation()), 0), 1)
    oldest = task["completions"][0]["ts"]
    back = r.remove_completion(dict(task), oldest, now=NOW + timedelta(days=9))
    a.undo(task, back, oldest)
    assert back["assignee"] == CY


def test_an_undo_with_no_rotation_or_no_record_keeps_the_person():
    assert _undo(_complete(_build(assignee=ANA), 0))["assignee"] == ANA
    done = _complete(_build(rotation=_rotation()), 0)
    del done["completions"][0]["assignee"]
    assert _undo(done)["assignee"] == BEN


# ── a new entity id ──────────────────────────────────────────────────────────


def test_a_rename_moves_the_person_the_rotation_and_the_history():
    task = _complete(_build(rotation=_rotation()), 0, who=CY)
    task["skips"] = [{"ts": NOW.isoformat(), "who": ANA, "note": "n"}]
    assert a.rename_person(task, ANA, "person.anna") == [
        "rotation",
        "completions",
        "skips",
    ]
    assert task["rotation"]["members"] == ["person.anna", BEN, CY]
    assert task["rotation"]["since"] == NOW.isoformat()
    assert task["completions"][0]["assignee"] == "person.anna"
    assert task["completions"][0]["who"] == CY
    assert task["skips"] == [{"ts": NOW.isoformat(), "who": "person.anna", "note": "n"}]
    assert a.rename_person(task, BEN, "person.benjamin")[0] == "assignee"
    assert task["assignee"] == "person.benjamin"
    assert a.rename_person(task, CY, "person.cyrus") == ["rotation", "completions"]
    assert task["completions"][0]["who"] == "person.cyrus"


def test_a_rename_of_another_person_changes_nothing():
    task = _complete(_build(rotation=_rotation()), 0, who=CY)
    before = {**task}
    assert a.rename_person(task, "person.dan", "person.daniel") == []
    assert task == before
    assert a.rename_person({"name": "old"}, ANA, BEN) == []
