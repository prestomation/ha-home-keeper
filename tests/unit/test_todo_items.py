"""Unit tests for the shared to-do item matching (``todo_items.py``).

Four small answers about somebody else's to-do list that both syncs lean on
before either state machine runs: how an item is addressed in a service call,
whether it has been ticked off, which live item a bookkeeping entry points at,
and whether an open line already reads like this. Their planners
(``test_shopping.py`` / ``test_todo_list.py``) exercise them in anger; what is
pinned here is each rule on its own, because a helper that quietly picks the
wrong line makes both syncs write to somebody else's chore.
"""

import random
from datetime import datetime, timedelta, timezone

import hk_todo_items as ti
import pytest

LIST = "todo.family"
OTHER = "todo.chores"
NAME = "Change the filter"


def _item(summary=NAME, uid="i1", status=ti.STATUS_NEEDS_ACTION, **extra):
    return {"uid": uid, "summary": summary, "status": status, **extra}


def _done(summary=NAME, uid="i1"):
    return _item(summary=summary, uid=uid, status=ti.STATUS_COMPLETED)


# ── item_identity ─────────────────────────────────────────────────────────────


def test_a_uid_is_how_an_item_is_addressed():
    assert ti.item_identity(_item(uid="abc")) == "abc"


def test_an_item_without_a_uid_is_addressed_by_its_summary():
    # ``todo.update_item``/``remove_item`` take either, so a list that hands out
    # no uids is still reachable.
    assert ti.item_identity({"summary": NAME}) == NAME


def test_an_empty_uid_is_not_a_uid():
    # The falsy half of the guard: an empty string would address nothing.
    assert ti.item_identity(_item(uid="")) == NAME


def test_a_non_string_uid_is_not_a_uid():
    # Providers hand back what they like; only a str is an item handle.
    assert ti.item_identity(_item(uid=7)) == NAME
    assert ti.item_identity(_item(uid=None)) == NAME
    assert ti.item_identity(_item(uid=["i1"])) == NAME


def test_an_item_with_neither_addresses_as_the_empty_string():
    assert ti.item_identity({}) == ""
    assert ti.item_identity({"uid": "", "summary": None}) == ""
    assert ti.item_identity({"uid": "", "summary": ""}) == ""


def test_a_non_string_summary_is_still_stringified():
    assert ti.item_identity({"uid": "", "summary": 12}) == "12"


# ── item_is_open ──────────────────────────────────────────────────────────────


def test_only_a_completed_item_is_closed():
    assert ti.item_is_open(_item()) is True
    assert ti.item_is_open(_done()) is False


def test_an_item_with_no_status_reads_as_open():
    # A list that reports no status has not told us anyone ticked it off, and
    # guessing "done" would drop a chore nobody did.
    assert ti.item_is_open({"summary": NAME}) is True
    assert ti.item_is_open({"summary": NAME, "status": None}) is True
    assert ti.item_is_open({"summary": NAME, "status": "needs_action"}) is True
    assert ti.item_is_open({"summary": NAME, "status": "COMPLETED"}) is True


# ── resolve_tracked ───────────────────────────────────────────────────────────


def _resolve(items, *, uid="i1", summary=NAME, entity_id=LIST, claimed=None):
    return ti.resolve_tracked(
        items,
        entity_id=entity_id,
        uid=uid,
        summary=summary,
        claimed=set() if claimed is None else claimed,
    )


def test_the_uid_wins_over_a_summary_match():
    # The line we bound to was renamed on the list, and another line happens to
    # read what ours used to. The uid is the one thing that cannot drift.
    renamed = _item(summary="Change the HVAC filter", uid="i1")
    impostor = _item(summary=NAME, uid="i2")
    assert _resolve([impostor, renamed]) is renamed


def test_a_uid_match_that_is_already_claimed_is_passed_over():
    # Two entries pointing at one line: the first pass claimed it, so the second
    # must not resolve to it as well.
    taken = _item(summary="Something else", uid="i1")
    mine = _item(summary=NAME, uid="i2")
    claimed = {(LIST, "i1")}
    assert _resolve([taken, mine], claimed=claimed) is mine


def test_a_claim_on_another_list_does_not_hide_our_item():
    # The claim set is keyed by (entity_id, identity) precisely so two lists can
    # hold identically-named lines without shadowing each other.
    item = _item()
    assert _resolve([item], claimed={(OTHER, "i1")}) is item


def test_no_captured_uid_falls_back_to_the_summary():
    # A freshly added item has no uid yet — ``todo.add_item`` answers with
    # nothing — so this is how the next pass binds one.
    fresh = _item(summary=NAME, uid="generated-later")
    assert _resolve([fresh], uid=None) is fresh
    assert _resolve([fresh], uid="") is fresh
    assert _resolve([fresh], uid=17) is fresh


def test_a_non_string_uid_is_never_matched_against_the_list():
    # The guard is ``isinstance`` *and* truthy for a reason: a provider handing
    # back a numeric uid must not have it compared to what we stored, or a
    # bookkeeping entry that never captured one binds to whichever line happens
    # to answer the same way.
    numeric = _item(summary="Somebody else's chore", uid=17)
    ours = _item(summary=NAME, uid="i9")
    assert _resolve([numeric, ours], uid=17) is ours


def test_an_unmatched_uid_still_falls_back_to_the_summary():
    # The list dropped and recreated the line (a resync, an export/import): the
    # uid is gone but the text is ours, so we re-attach rather than duplicate.
    recreated = _item(uid="i9")
    assert _resolve([recreated], uid="i1") is recreated


def test_b09_1_a_vanished_uid_never_falls_back_to_a_ticked_off_line():
    # B09-1: our line "i1" was deleted, and last cycle's ticked record reads the
    # same. That record is not ours, and reading it as our line turns a deletion
    # into a completion. Nothing resolves, so the planner sees a vanished line.
    assert _resolve([_done(uid="old")], uid="i1") is None


def test_b09_1_a_vanished_uid_still_takes_an_open_line_reading_the_same():
    # The recreated-line case survives the fix: an open line wins over the record.
    record = _done(uid="old")
    recreated = _item(uid="i9")
    assert _resolve([record, recreated], uid="i1") is recreated


def test_an_open_line_wins_over_a_ticked_off_one_reading_the_same():
    # Last cycle's completed record sits above this cycle's fresh line; binding
    # to the record would tick off a chore nobody has done.
    record = _done(uid="old")
    live = _item(uid="new")
    assert _resolve([record, live], uid=None) is live


def test_the_first_ticked_off_line_is_taken_when_none_are_open():
    # Order matters: the earliest match is the one we bound to, and the later
    # copies are somebody's own duplicates.
    first = _done(uid="a")
    second = _done(uid="b")
    third = _done(uid="c")
    assert _resolve([first, second, third], uid=None) is first


def test_a_summary_that_matches_nothing_resolves_to_nothing():
    assert _resolve([_item(summary="Something else")], uid=None) is None
    assert _resolve([], uid="i1") is None


def test_every_summary_match_being_claimed_resolves_to_nothing():
    assert _resolve([_item()], uid=None, claimed={(LIST, "i1")}) is None


def test_a_summary_match_ignores_only_case_and_white_space():
    # A list can store the title in another case or trimmed (R5). Reading that as
    # another line made the sync add a second copy after each hold.
    spaced = _item(summary=NAME + " ")
    lowered = _item(summary=NAME.lower())
    assert _resolve([spaced], uid=None) is spaced
    assert _resolve([lowered], uid=None) is lowered
    assert _resolve([_item(summary=NAME + "s")], uid=None) is None
    assert ti.same_text("500 ML", " 500ml") is True
    assert ti.same_text("500 ml", "50 ml") is False


def test_an_exact_summary_wins_over_a_near_one_with_the_same_status():
    near = _item(summary=NAME.lower(), uid="near")
    exact = _item(uid="exact")
    assert _resolve([near, exact], uid=None) is exact
    done = ti.STATUS_COMPLETED
    near_done = _item(summary=NAME.lower(), uid="nd", status=done)
    exact_done = _item(uid="ed", status=done)
    assert _resolve([near_done, exact_done], uid=None) is exact_done
    # An open item still wins over a ticked one, whatever the text.
    assert _resolve([exact_done, near], uid=None) is near
    assert (
        ti.find_open([near, exact], entity_id=LIST, summary=NAME, claimed=set())
        is exact
    )
    assert (
        ti.find_open([near_done], entity_id=LIST, summary=NAME, claimed=set()) is None
    )


def test_a_uid_less_line_is_claimed_by_its_summary():
    # Its identity *is* the summary, so claiming it must exclude it from the
    # summary fallback too.
    item = {"summary": NAME, "status": ti.STATUS_NEEDS_ACTION}
    assert _resolve([item], uid=None) is item
    assert _resolve([item], uid=None, claimed={(LIST, NAME)}) is None


# ── find_open ─────────────────────────────────────────────────────────────────


def _find(items, *, summary=NAME, entity_id=LIST, claimed=None):
    return ti.find_open(
        items,
        entity_id=entity_id,
        summary=summary,
        claimed=set() if claimed is None else claimed,
    )


def test_an_open_line_already_saying_this_is_adopted():
    item = _item()
    assert _find([item]) is item


def test_a_ticked_off_line_is_never_adopted():
    # Adopting it would resurrect somebody's completed record as this cycle's
    # chore; the caller adds a fresh line instead.
    assert _find([_done()]) is None


def test_the_first_open_match_is_taken():
    first = _item(uid="a")
    second = _item(uid="b")
    assert _find([_done(uid="x"), first, second]) is first


def test_a_different_summary_is_not_adopted():
    assert _find([_item(summary="Something else")]) is None
    assert _find([]) is None


def test_a_claimed_line_is_not_adopted_twice():
    # Two tasks whose names collide must not both bind to the one line.
    assert _find([_item()], claimed={(LIST, "i1")}) is None


def test_a_claim_on_another_list_does_not_block_adoption():
    item = _item()
    assert _find([item], claimed={(OTHER, "i1")}) is item


def test_a_uid_less_open_line_is_claimed_by_its_summary():
    item = {"summary": NAME}
    assert _find([item]) is item
    assert _find([item], claimed={(LIST, NAME)}) is None


def test_an_item_with_no_title_matches_no_text():
    untitled = {"uid": "i1", "status": ti.STATUS_NEEDS_ACTION}
    for text in ("XXXX", "None", NAME):
        assert _resolve([untitled], uid=None, summary=text) is None
        assert (
            ti.find_open([untitled], entity_id=LIST, summary=text, claimed=set())
            is None
        )


# ── ItemIndex ─────────────────────────────────────────────────────────────────
# A pass builds 1 index for each list, so a lookup is not a scan of the list. The
# index may only change the cost: the item that a lookup returns is the item that a
# scan of the list returns.


def test_an_index_groups_items_by_uid_and_by_text_in_list_order():
    first, second = _item("Filter", uid="a"), _item(" FILTER ", uid="a")
    other = _item("Brush", uid="b")
    index = ti.ItemIndex([first, other, second])
    assert index.by_uid == {"a": [first, second], "b": [other]}
    assert index.by_text == {"filter": [first, second], "brush": [other]}


def test_an_item_with_no_text_or_no_str_uid_is_indexed_by_what_it_has():
    no_uid = {"uid": None, "summary": "Filter"}
    number_uid = {"uid": 7, "summary": "Filter"}
    no_text = {"uid": "x"}
    index = ti.ItemIndex([no_uid, number_uid, no_text])
    assert index.by_uid == {"x": [no_text]}
    assert index.by_text == {"filter": [no_uid, number_uid], "": [no_text]}


def test_a_claimed_uid_claims_every_item_that_carries_it():
    # A claim is the identity of an item, and the identity is the uid.
    first, second = _item("A", uid="dup"), _item("B", uid="dup")
    index = ti.ItemIndex([first, second])
    args = {"entity_id": LIST, "uid": "dup", "summary": "A"}
    assert ti.resolve_tracked(index, claimed=set(), **args) is first
    assert ti.resolve_tracked(index, claimed={(LIST, "dup")}, **args) is None


def _lookup_cases():
    items = [
        _item("Change the filter", uid="u1"),
        _done("change the FILTER", uid="u2"),
        _item("Brush the dog", uid="u3"),
        _item("  Brush  the dog ", uid="u4"),
        {"summary": "No uid"},
        {"uid": 5, "summary": "Number uid"},
        _item("", uid="u6"),
    ]
    claimed_sets = [set(), {(LIST, "u1")}, {(LIST, "u3"), (LIST, "u4")}]
    for claimed in claimed_sets:
        for uid in ("u1", "u2", "u3", "u4", "nope", None, "", 5):
            for summary in ("Change the filter", "brush the dog", "No uid", "Zzz", ""):
                yield items, claimed, uid, summary


def _scan(items, uid, summary, claimed):
    """The lookup as it was written before the index: a scan of the whole list."""
    if isinstance(uid, str) and uid:
        for item in items:
            if item.get("uid") == uid and (LIST, ti.item_identity(item)) not in claimed:
                return item
    found = sorted(
        (
            item
            for item in items
            if ti.same_text(str(item.get("summary") or ""), summary)
            and (LIST, ti.item_identity(item)) not in claimed
        ),
        key=lambda item: (not ti.item_is_open(item), item.get("summary") != summary),
    )
    if found and ti.item_is_open(found[0]):
        return found[0]
    if isinstance(uid, str) and uid:
        return None
    return found[0] if found else None


def test_an_index_finds_the_item_that_a_scan_finds_in_every_case():
    for items, claimed, uid, summary in _lookup_cases():
        want = _scan(items, uid, summary, claimed)
        args = {"entity_id": LIST, "uid": uid, "summary": summary, "claimed": claimed}
        assert ti.resolve_tracked(items, **args) is want, (uid, summary, claimed)
        index = ti.ItemIndex(items)
        assert ti.resolve_tracked(index, **args) is want, (uid, summary, claimed)


def test_find_open_takes_an_index_as_well_as_a_list():
    items = [
        _done("Filter", uid="a"),
        _item("filter", uid="b"),
        _item("Filter", uid="c"),
    ]
    index = ti.ItemIndex(items)
    args = {"entity_id": LIST, "summary": "Filter"}
    assert ti.find_open(items, claimed=set(), **args) is items[2]
    assert ti.find_open(index, claimed=set(), **args) is items[2]
    assert ti.find_open(index, claimed={(LIST, "c")}, **args) is items[1]
    assert ti.find_open(index, claimed={(LIST, "b"), (LIST, "c")}, **args) is None


# ── order_key: the 1 order of tasks on a to-do list (#699) ────────────────────


def _in_order(*rows):
    """The ids of *rows* (due, name, id) in list order, from any start order."""
    orders = set()
    for seed in range(5):
        mixed = list(rows)
        random.Random(seed).shuffle(mixed)
        mixed.sort(key=lambda row: ti.order_key(*row))
        orders.add(tuple(task_id for _due, _name, task_id in mixed))
    assert len(orders) == 1, "the start order must not change the result"
    return list(orders.pop())


def test_the_soonest_date_is_first_and_no_date_is_last():
    assert _in_order(
        ("2026-10-02", "a", "later"),
        (None, "a", "undated"),
        ("2026-09-30", "z", "overdue"),
        ("2027-01-01", "a", "next year"),
    ) == ["overdue", "later", "next year", "undated"]


def test_1_date_sorts_by_name_and_so_do_tasks_with_no_date():
    assert _in_order(
        ("2026-10-02", "Beta", "b"),
        ("2026-10-02", "Alpha", "a"),
        (None, "Beta", "undated b"),
        (None, "Alpha", "undated a"),
    ) == ["a", "b", "undated a", "undated b"]


def test_1_date_and_1_name_sort_by_id():
    assert _in_order(
        ("2026-10-02", "Filter", "3"),
        ("2026-10-02", "filter", "1"),
        ("2026-10-02", "FILTER", "2"),
    ) == ["1", "2", "3"]


@pytest.mark.parametrize(
    ("before", "name", "after"),
    [
        # A capital letter has a lower code point than each small letter.
        ("apple", "Banana", "cherry"),
        # An accented letter has a higher code point than "z".
        ("Dishwasher", "Évier", "Fan"),
        ("Dishwasher", "évier", "Fan"),
        ("Nettoyer", "Öl wechseln", "Pumpe"),
        # The same letter, stored as "e" and a combining accent.
        ("Dishwasher", "e\u0301vier", "Fan"),
        # An accent inside the name sorts as its base letter too.
        ("Fea", "Fée", "Fez"),
        ("Stra", "Straße", "Strat"),
    ],
)
def test_case_and_accents_do_not_change_the_order_of_names(before, name, after):
    day = "2026-10-02"
    # Each id is in the reverse order, so only the name can give this result.
    rows = [(day, after, "1"), (day, name, "2"), (day, before, "3")]
    assert _in_order(*rows) == ["3", "2", "1"]


def test_a_list_keeps_completed_items_when_1_shows_for_the_whole_grace():
    """An entity can show its own change for a moment, until its server hides it."""
    lists = {"todo.a": [_done(uid="x"), _item(uid="y")], "todo.b": [_item(uid="z")]}
    since, keeps = ti.completed_shown(lists, since={}, uptime=100.0)
    assert (since, keeps) == ({("todo.a", "x"): 100.0}, set())
    since, keeps = ti.completed_shown(lists, since=since, uptime=399.9)
    assert (since, keeps) == ({("todo.a", "x"): 100.0}, set())
    assert ti.completed_shown(lists, since=since, uptime=400.0)[1] == {"todo.a"}
    # Another item, or 1 read without it, starts the time again.
    assert ti.completed_shown({"todo.a": []}, since=since, uptime=400.0) == ({}, set())


def test_the_lists_to_refresh_are_those_where_a_wait_ends_now():
    tracked = {
        "m:1": {"entity_id": "todo.a"},
        "m:2": {"entity_id": "todo.b"},
        "m:3": {"entity_id": "todo.c"},
    }
    absent = {"m:1": 100.0, "m:2": 100.1, "m:gone": 0.0}
    assert ti.lists_to_refresh(tracked, absent=absent, uptime=400.0) == {"todo.a"}
    assert ti.lists_to_refresh({"m:1": {}}, absent=absent, uptime=400.0) == {""}


def test_the_time_of_the_first_read_keeps_its_zone():
    zone = timezone(timedelta(hours=-4))
    now = datetime(2026, 6, 15, 0, 2, tzinfo=zone)
    went = ti.absent_from(since=100.0, uptime=400.0, now=now)
    assert went.isoformat() == "2026-06-14T23:57:00-04:00"
    assert ti.absent_from(since=None, uptime=400.0, now=now) == now
