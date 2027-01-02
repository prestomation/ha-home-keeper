"""1 stock for several parts (#589): the links, their rules, and import and export."""

import copy
from datetime import UTC, datetime

import hk_assets as a
import hk_reconcile as reconcile
import hk_transfer as tr
import pytest
from hypothesis import given
from hypothesis import strategies as st
from test_store_consumable import NOW, _FakeHass, _FakeStore, _run, _task, store_mod

LATER = datetime(2026, 7, 1, 12, tzinfo=UTC)


def _asset(name, *parts, **fields):
    return a.build_asset({"name": name, "parts": list(parts), **fields}, now=NOW)


def _link(asset, index=0):
    return {"asset_id": asset["id"], "part_id": asset["parts"][index]["id"]}


@pytest.fixture
def hass():
    return _FakeHass()


@pytest.fixture
def store(hass, monkeypatch):
    monkeypatch.setattr(store_mod, "Store", _FakeStore)
    return store_mod.HomeKeeperStore(hass)


@pytest.fixture
def home(store):
    """A fridge that holds 4 filters, and a tap that uses them 2 at a time."""
    fridge = _run(
        store.add_asset(
            {"name": "Fridge", "parts": [{"name": "Filter", "stock": 4, "cost": 5}]}
        )
    )
    part = {"name": "Cartridge", "consume_quantity": 2, "stock_source": _link(fridge)}
    tap = _run(store.add_asset({"name": "Tap", "parts": [part]}))
    return fridge, tap


def _parts(store, asset):
    return store.get_asset(asset["id"])["parts"]


def _edit(store, asset, *parts, **fields):
    updates = {"parts": list(parts), **fields}
    return _run(store.update_asset(asset["id"], updates))


# ── the shape of the link ────────────────────────────────────────────────────


@pytest.mark.parametrize("empty", [None, "", {}])
def test_an_empty_link_is_no_link(empty):
    (part,) = _asset("Tap", {"name": "P", "stock": 1, "stock_source": empty})["parts"]
    assert (part["stock_source"], part["stock"]) == (None, 1)


@pytest.mark.parametrize(
    ("link", "error"),
    [
        ("fridge", r"^stock_source must be an object$"),
        ({"part_id": "p"}, r"^stock_source needs asset_id$"),
        ({"asset_id": "a", "part_id": " "}, r"^stock_source needs part_id$"),
        ({"asset_id": True, "part_id": "p"}, r"stock_source asset_id"),
    ],
)
def test_a_link_needs_both_ids(link, error):
    with pytest.raises(a.AssetValidationError, match=error):
        _asset("Tap", {"name": "P", "stock_source": link})


def test_a_part_with_a_link_has_no_stock_fields_and_no_place_of_its_own():
    (part,) = _asset(
        "Tap",
        {
            "name": "Cartridge",
            "stock_source": {"asset_id": " a ", "part_id": "p", "more": 1},
            "reorder_at": 1,
            "stock_unit": "ml",
            "create_buy_task": True,
            "restock_quantity": 3,
            "area_id": "garage",
            "where": "Shelf",
            "consume_quantity": 2,
            "vendor": "Shop",
        },
    )["parts"]
    assert part["stock_source"] == {"asset_id": "a", "part_id": "p"}
    assert {key: part[key] for key in a._NO_OWN_STOCK} == a._NO_OWN_STOCK
    assert (part["consume_quantity"], part["vendor"]) == (2, "Shop")


def test_a_count_and_a_link_together_are_refused():
    link = {"asset_id": "a", "part_id": "p"}
    with pytest.raises(a.AssetValidationError, match=r"^Cartridge uses the stock of"):
        _asset("Tap", {"name": "Cartridge", "stock": 0, "stock_source": link})


def test_a_link_to_a_part_that_is_gone_reads_as_no_link():
    tap = _asset(
        "Tap", {"name": "P", "stock_source": {"asset_id": "x", "part_id": "y"}}
    )
    (part,) = tap["parts"]
    assert a.stock_owner({}, tap, part) == (tap, part)
    fridge = {**_asset("Fridge"), "id": "x"}
    assert a.stock_owner({"x": fridge}, tap, part) == (tap, part)


# ── which part can hold the stock ────────────────────────────────────────────


def test_a_link_to_a_part_that_is_not_there_is_refused(store, home):
    fridge, _tap = home
    for link in (
        {"asset_id": "gone", "part_id": "gone"},
        {"asset_id": fridge["id"], "part_id": "gone"},
    ):
        part = {"name": "P", "stock_source": link}
        with pytest.raises(a.AssetValidationError, match=r"is not a part that Home"):
            _run(store.add_asset({"name": "Pump", "parts": [part]}))
    assert len(store.list_assets()) == 2


def test_a_part_cannot_use_itself(store, home):
    (part,) = _parts(store, home[0])
    sent = {**part, "stock": None, "stock_source": _link(home[0])}
    with pytest.raises(a.AssetValidationError, match=r"^Filter cannot be its own"):
        _edit(store, home[0], sent)
    assert _parts(store, home[0]) == [part]


def test_a_link_has_1_level_from_both_ends(store, home):
    fridge, tap = home
    part = {"name": "P", "stock_source": _link(tap)}
    with pytest.raises(
        a.AssetValidationError, match=r"^Cartridge uses the stock of another part, so P"
    ):
        _run(store.add_asset({"name": "Pump", "parts": [part]}))
    pump = _run(store.add_asset({"name": "Pump", "parts": [{"name": "P", "stock": 1}]}))
    sent = {**_parts(store, fridge)[0], "stock": None, "stock_source": _link(pump)}
    with pytest.raises(
        a.AssetValidationError, match=r"^Filter holds the stock of: Cartridge \(Tap\)"
    ):
        _edit(store, fridge, sent)


def test_2_parts_of_1_appliance_can_share(store):
    asset = _run(
        store.add_asset({"name": "Pump", "parts": [{"name": "A", "stock": 3}]})
    )
    first = _parts(store, asset)[0]
    _edit(store, asset, first, {"name": "B", "stock_source": _link(asset)})
    second = _parts(store, asset)[1]
    report = _run(store.adjust_part_stock(asset["id"], second["id"], -1))
    assert (report["stock"], _parts(store, asset)[0]["stock"]) == (2, 2)
    # Both go in 1 edit, so nothing is left that needs the stock.
    assert _edit(store, asset)["parts"] == []


# ── a completion ─────────────────────────────────────────────────────────────


@pytest.mark.parametrize(("quantity", "left"), [(None, 2), (3, 1)])
def test_a_completion_takes_the_amount_of_the_part_or_of_the_link(
    store, home, quantity, left
):
    fridge, tap = home
    task = _task(store)
    link = {**_link(tap), "quantity": quantity}
    _run(store.set_task_consumables(task["id"], [link]))
    done = _run(store.complete_task(task["id"], NOW))
    (held,), (part,) = _parts(store, fridge), _parts(store, tap)
    assert held["stock"] == left
    # The schedule stays with the part, and the stock with its owner.
    assert part["last_replaced"] == NOW.date().isoformat()
    assert held["last_replaced"] is None
    (entry,) = done["completions"]
    assert entry["stock_drawn"] == [{**_link(fridge), "quantity": 4 - left}]
    _run(store.delete_completion(task["id"], entry["ts"]))
    assert _parts(store, fridge)[0]["stock"] == 4
    assert _parts(store, tap)[0]["last_replaced"] is None


# ── an edit and a delete ─────────────────────────────────────────────────────


def test_an_edit_that_does_not_send_the_link_keeps_it_and_null_clears_it(store, home):
    fridge, tap = home
    part = _parts(store, tap)[0]
    old_caller = {"id": part["id"], "name": "Cartridge", "vendor": "Shop"}
    assert _edit(store, tap, old_caller)["parts"][0]["stock_source"] == _link(fridge)
    own = {**old_caller, "stock_source": None, "stock": 1}
    (after,) = _edit(store, tap, own)["parts"]
    assert (after["stock_source"], after["stock"]) == (None, 1)


def test_a_used_part_cannot_be_removed(store, home):
    with pytest.raises(
        a.AssetValidationError,
        match=r"^Filter holds the stock of: Cartridge \(Tap\)\. Give each of them",
    ):
        _edit(store, home[0])
    assert len(_parts(store, home[0])) == 1


def test_a_used_appliance_cannot_be_deleted_but_a_user_can(store, home):
    fridge, tap = home
    with pytest.raises(a.AssetValidationError, match=r"Cartridge \(Tap\)"):
        _run(store.delete_asset(fridge["id"]))
    assert store.get_asset(fridge["id"]) is not None
    _run(store.delete_asset(tap["id"]))
    assert _run(store.delete_asset(fridge["id"]))["id"] == fridge["id"]


def test_a_forced_delete_leaves_the_users_with_no_stock(hass, store, home):
    fridge, tap = home
    spare = {"name": "Spare", "stock_source": _link(fridge)}
    _edit(store, tap, *_parts(store, tap), spare)
    hass.bus.fired.clear()
    _run(store.delete_asset(fridge["id"], force=True))
    assert [p["stock_source"] for p in _parts(store, tap)] == [None, None]
    (data,) = hass.bus.of("home_keeper_asset_updated")
    assert (data["asset_id"], data["changed_fields"]) == (tap["id"], ["parts"])


def test_the_message_names_an_appliance_with_no_name_by_its_part_only():
    held = _asset("Fridge", {"name": "Filter"})
    user = _asset("Tap", {"name": "P", "stock_source": _link(held)})
    user["name"] = ""
    store = {held["id"]: held, user["id"]: user}
    with pytest.raises(a.AssetValidationError, match=r"stock of: P\. Give"):
        a.refuse_used_stock(store, held, held["parts"])


def test_the_message_names_each_user():
    held = _asset("Fridge", {"name": "Filter", "stock": 1})
    link = _link(held)
    parts = [{"name": n, "stock_source": link} for n in ("Ink", "Cap")]
    user = _asset("Tap", *parts)
    store = {held["id"]: held, user["id"]: user}
    with pytest.raises(a.AssetValidationError) as refused:
        a.refuse_used_stock(store, held, held["parts"])
    assert str(refused.value) == (
        "Filter holds the stock of: Ink (Tap), Cap (Tap). Give each of them another "
        "stock first."
    )


# ── an appliance of another integration ──────────────────────────────────────

GLUE = {"integration": "glue", "display_name": "Glue", "locked_fields": ["parts"]}


def test_an_owner_keeps_the_link_of_the_user_and_cannot_set_1(store, home):
    fridge, _tap = home
    aa = {"id": "aa", "name": "AA", "stock_source": _link(fridge)}
    pool = _run(
        store.add_asset({"name": "Batteries", "managed_by": GLUE, "parts": [aa]})
    )
    assert _parts(store, pool)[0]["stock_source"] is None
    _edit(store, pool, aa)
    assert _parts(store, pool)[0]["stock_source"] == _link(fridge)
    renamed = {"id": "aa", "name": "AA cell"}
    fresh = {"id": "aaa", "name": "AAA", "stock_source": _link(fridge)}
    _run(store.update_managed_asset(pool["id"], parts=[renamed, fresh]))
    first, second = _parts(store, pool)
    assert (first["name"], first["stock_source"]) == ("AA cell", _link(fridge))
    assert second["stock_source"] is None


def test_an_owner_that_drops_a_used_part_keeps_it(store, home):
    parts = [{"id": "aa", "name": "AA"}, {"id": "aaa", "name": "AAA"}]
    pool = _run(
        store.add_asset({"name": "Batteries", "managed_by": GLUE, "parts": parts})
    )
    part = {**_parts(store, home[1])[0], "stock_source": _link(pool)}
    _edit(store, home[1], part)
    _run(store.update_managed_asset(pool["id"], parts=[]))
    assert [p["id"] for p in _parts(store, pool)] == ["aa"]


# ── a stored file ────────────────────────────────────────────────────────────


def test_a_load_removes_only_the_links_that_cannot_work():
    fridge = _asset("Fridge", {"name": "Filter", "stock": 4})
    tap = _asset("Tap", {"name": "Good", "stock_source": _link(fridge)})
    gone = {"asset_id": "x", "part_id": "y"}
    plain = {"name": "Plain", "stock": 1}
    bad = _asset(
        "Pump", plain, {"name": "Gone", "stock_source": gone}, {"name": "Text"}
    )
    bad["parts"][2]["stock_source"] = "junk"
    chain = _asset("Hose", {"name": "Chain", "stock_source": _link(tap)})
    itself = _asset("Lamp", {"name": "Self"})
    itself["parts"][0]["stock_source"] = _link(itself)
    every = {x["id"]: x for x in (fridge, tap, bad, chain, itself)}
    assert a.drop_broken_stock_sources(every) == [
        "Gone (Pump)",
        "Text (Pump)",
        "Chain (Hose)",
        "Self (Lamp)",
    ]
    assert tap["parts"][0]["stock_source"] == _link(fridge)
    assert [part["stock_source"] for part in bad["parts"]] == [None] * 3
    assert a.drop_broken_stock_sources(every) == []


def test_a_part_from_before_the_link_gets_an_empty_1():
    asset = _asset("Fridge", {"name": "Filter", "stock": 4})
    del asset["parts"][0]["stock_source"]
    a.backfill_part_fields(asset)
    assert asset["parts"][0]["stock_source"] is None


# ── import and export ────────────────────────────────────────────────────────


def _pair():
    fridge = _asset("Fridge", {"name": "Filter", "stock": 4})
    tap = _asset("Tap", {"name": "Cartridge", "stock_source": _link(fridge)})
    return fridge, tap


def _plan(document, stored=()):
    return tr.plan_import(
        document, tasks={}, assets={x["id"]: x for x in stored}, now=LATER
    )


def _document(*appliances):
    return {"home_keeper": {"format": 1}, "appliances": list(appliances)}


def _planned(plan, name):
    return next(r.payload for r in plan.records if r.name == name)


@pytest.mark.parametrize("turned", [False, True])
def test_a_link_goes_to_an_empty_install_in_each_order(turned):
    pair = _pair()
    document = tr.build_document([], list(pair[::-1] if turned else pair), now=NOW)
    # An id that is not free, or not an id, is made again. The link must follow it.
    for record in document["appliances"]:
        if record["name"] == "Fridge":
            old, record["id"] = record["id"], "not-a-uuid"
    for record in document["appliances"]:
        for part in record["parts"]:
            if part.get("stock_source"):
                assert part["stock_source"]["asset_id"] == old
                part["stock_source"]["asset_id"] = "not-a-uuid"
    plan = _plan(document)
    assert plan.problems == ()
    fridge, tap = _planned(plan, "Fridge"), _planned(plan, "Tap")
    assert fridge["id"] != "not-a-uuid"
    assert tap["parts"][0]["stock_source"] == _link(fridge)


def test_a_link_can_name_the_appliance_and_the_part():
    fridge, _tap = _pair()
    link = {"asset_id": "fridge", "part_id": "filter"}
    tap = {"name": "Tap", "parts": [{"name": "P", "stock_source": link}]}
    plan = _plan(_document(tap), [fridge])
    assert plan.problems == ()
    assert _planned(plan, "Tap")["parts"][0]["stock_source"] == _link(fridge)


def test_a_link_to_nothing_is_dropped_with_a_warning():
    link = {"asset_id": "gone", "part_id": "p"}
    parts = [{"name": "A", "stock": 1}, {"name": "B", "stock_source": link}]
    plan = _plan(_document({"name": "Tap", "parts": parts}))
    assert plan.ok
    (problem,) = plan.problems
    assert (problem.severity, problem.path) == (
        "warning",
        "appliances[0].parts[1].stock_source",
    )
    assert problem.message.startswith("the stock_source of B is not a part")
    assert _planned(plan, "Tap")["parts"][1]["stock_source"] is None


_GONE = {"asset_id": "gone", "part_id": "p"}


def _export_with_link(asset, link):
    """An export of *asset* in which its 1 part uses the stock of *link*."""
    document = tr.build_document([], [asset], now=NOW)
    (part,) = document["appliances"][0]["parts"]
    for key in (*a.STOCK_HOME_KEYS, "area"):
        part.pop(key, None)
    part["stock_source"] = link
    return document


@pytest.mark.parametrize(
    "stock",
    [
        {"stock": 5},
        {"stock": 0},
        {"reorder_at": 1},
        {"where": "Shelf"},
        {"stock_source": "fridge"},
    ],
)
def test_a_bad_link_that_erases_the_stock_of_a_stored_part_is_an_error(stock):
    fridge, _tap = _pair()
    if "stock_source" in stock:
        stock = {"stock_source": _link(fridge)}
    # A part id is unique only in its appliance, so each of the 2 gets its own answer.
    home = [_asset(name, {"id": "p", "name": "P", **stock}) for name in "XY"]
    records = [_export_with_link(x, _GONE)["appliances"][0] for x in home]
    plan = _plan(_document(*records), [fridge, *home])
    assert not plan.ok
    assert [(x.severity, x.path) for x in plan.problems] == [
        ("error", f"appliances[{i}].parts[0].stock_source") for i in (0, 1)
    ]
    assert "has, so this part would lose the stock" in plan.problems[0].message
    # The advice must be safe: an import leaves alone what the file does not name.
    assert plan.problems[0].message.endswith("or remove this appliance from the file.")


def test_a_bad_link_of_a_stored_part_with_no_stock_is_only_a_warning():
    tap = _asset("Tap", {"name": "P"})
    plan = _plan(_export_with_link(tap, _GONE), [tap])
    assert plan.ok
    (problem,) = plan.problems
    assert problem.message.endswith(
        "so this part has no stock. Select the stock again."
    )
    assert _planned(plan, "Tap")["parts"] == tap["parts"]


def test_a_file_cannot_link_a_part_that_a_stored_part_uses():
    fridge, tap = _pair()
    third = _asset("Cellar", {"name": "Box", "stock": 1})
    plan = _plan(_export_with_link(fridge, _link(third)), [fridge, tap, third])
    (problem,) = plan.problems
    assert problem.severity == "error"
    assert "the stock of another part, so this part would lose" in problem.message


def test_a_file_with_a_link_to_a_part_that_it_removes_is_an_error():
    home = _pair()
    document = tr.build_document([], list(home), now=NOW)
    next(r for r in document["appliances"] if r["name"] == "Fridge")["parts"] = []
    assert not _plan(document, home).ok


# ── the unit of an amount ────────────────────────────────────────────────────


@pytest.fixture
def units(store):
    """A part that takes 250 ml from its own stock, and a stock in bottles."""
    bottle = {"name": "Oil", "stock": 9, "stock_unit": "bottles"}
    cellar = _run(store.add_asset({"name": "Cellar", "parts": [bottle]}))
    own = {"name": "Fuel", "stock": 900, "stock_unit": "ml", "consume_quantity": 250}
    return cellar, _run(store.add_asset({"name": "Mower", "parts": [own]}))


@pytest.mark.parametrize(
    ("sent", "fault"),
    [
        # A caller that reads the part and sends it back with a link.
        ({"stock_unit": "ml", "consume_quantity": 250}, "'ml'"),
        ({"stock_unit": "", "consume_quantity": 250}, "'ml'"),
        ({"consume_quantity": 250}, "'ml'"),
        ({"consume_quantity": "250"}, "'ml'"),
        ({"stock_unit": None, "consume_quantity": 2}, "'ml'"),
        ({"stock_unit": "l", "consume_quantity": 2}, "'l'"),
        ({"stock_unit": "ml", "consume_quantity": 2}, "'ml'"),
        # The caller states a new amount, or the unit of the new stock.
        ({"consume_quantity": 2}, None),
        ({"stock_unit": " bottles ", "consume_quantity": 250}, None),
        ({"stock_unit": "Bottles", "consume_quantity": 250}, None),
        ({"stock_unit": "ml"}, None),
        ({"consume_quantity": None}, None),
    ],
)
def test_a_link_to_a_stock_in_another_unit_needs_a_new_amount(
    store, units, sent, fault
):
    cellar, mower = units
    part = {"id": mower["parts"][0]["id"], "name": "Fuel", **sent}
    part["stock_source"] = _link(cellar)
    if fault is None:
        _edit(store, mower, part)
        (now,) = _parts(store, mower)
        assert now["consume_quantity"] == sent.get("consume_quantity")
        assert now["stock_unit"] == ""
        return
    with pytest.raises(a.AssetValidationError) as err:
        _edit(store, mower, part)
    text = str(err.value)
    assert f"of Fuel is in {fault}, but the stock of Oil is in 'bottles'" in text
    assert _parts(store, mower)[0]["stock"] == 900


def test_a_link_to_a_stock_with_another_spelling_keeps_the_amount(store, units):
    _cellar, mower = units
    tank = {"name": "Tank", "parts": [{"name": "Gas", "stock_unit": "mL"}]}
    tank = _run(store.add_asset(tank))
    _link_task(store, mower, 100)
    part = {"id": mower["parts"][0]["id"], "name": "Fuel", "consume_quantity": 250}
    _edit(store, mower, {**part, "stock_source": _link(tank)})
    assert _parts(store, mower)[0]["consume_quantity"] == 250


def test_an_amount_for_a_stock_with_no_unit_is_sent_with_null(store, units):
    _cellar, mower = units
    shelf = _run(store.add_asset({"name": "Shelf", "parts": [{"name": "Bag"}]}))
    part = {"id": mower["parts"][0]["id"], "name": "Fuel", "consume_quantity": 250}
    part["stock_source"] = _link(shelf)
    for echo in ({}, {"stock_unit": ""}):
        with pytest.raises(a.AssetValidationError, match="send null as stock_unit"):
            _edit(store, mower, {**part, **echo})
    _edit(store, mower, {**part, "stock_unit": None})
    assert _parts(store, mower)[0]["consume_quantity"] == 250


def test_a_new_part_can_state_the_unit_of_its_amount(store, units):
    cellar, _mower = units
    part = {"name": "P", "consume_quantity": 2, "stock_source": _link(cellar)}
    with pytest.raises(a.AssetValidationError, match="of P is in 'ml'"):
        _run(store.add_asset({"name": "A", "parts": [{**part, "stock_unit": "ml"}]}))
    _run(store.add_asset({"name": "A", "parts": [part]}))


def test_the_same_unit_keeps_the_amount(store, units):
    _cellar, mower = units
    can = {"name": "Can", "stock": 5000, "stock_unit": "ml"}
    shed = _run(store.add_asset({"name": "Shed", "parts": [can]}))
    _link_task(store, mower, 100)
    _edit(
        store, mower, {**mower["parts"][0], "stock": None, "stock_source": _link(shed)}
    )
    assert _parts(store, mower)[0]["consume_quantity"] == 250


def test_a_move_to_another_stock_compares_the_units_of_the_2_holders(store, units):
    cellar, mower = units
    part = {"id": mower["parts"][0]["id"], "name": "Fuel", "consume_quantity": 2}
    _edit(store, mower, {**part, "stock_source": _link(cellar)})
    can = {"name": "Can", "stock": 5000, "stock_unit": "ml"}
    shed = _run(store.add_asset({"name": "Shed", "parts": [can]}))
    with pytest.raises(a.AssetValidationError, match="is in 'bottles', but"):
        _edit(store, mower, {**part, "stock_source": _link(shed)})
    # A link that stays takes each amount, and the field may be left out.
    _edit(store, mower, part)
    _edit(store, mower, {**part, "stock_source": _link(cellar), "vendor": "Shop"})


@pytest.mark.parametrize(
    ("unit", "amount", "left"),
    [
        (" Bottle", 2, 2),  # a new spelling of the unit
        ("crates", 2, None),  # the old number is in the old unit
        ("crates", 3, 3),  # a new amount in the same call
    ],
)
def test_a_new_unit_of_the_holder_removes_the_old_amount(store, unit, amount, left):
    parts = [
        {"id": "h", "name": "Oil", "stock": 9, "stock_unit": "bottle"},
        {"id": "u", "name": "Fuel", "consume_quantity": 2},
    ]
    asset = _run(store.add_asset({"name": "Shed", "parts": parts}))
    parts[1]["stock_source"] = {"asset_id": asset["id"], "part_id": "h"}
    parts[1]["stock_unit"] = "bottle"
    _edit(store, asset, *parts)
    del parts[1]["stock_unit"]
    parts[1]["consume_quantity"] = amount
    _edit(store, asset, {**parts[0], "stock_unit": unit}, parts[1])
    assert _parts(store, asset)[1]["consume_quantity"] == left


def _link_task(store, asset, quantity):
    task = _task(store)
    part_id = asset["parts"][0]["id"]
    links = [{"asset_id": asset["id"], "part_id": part_id, "quantity": quantity}]
    _run(store.set_task_consumables(task["id"], links))
    return task


@pytest.mark.parametrize("unit", ["BOTTLES", "crates"])
def test_a_new_unit_reaches_each_record_with_an_old_amount(store, units, unit):
    """The appliances and the tasks that the call does not name change too, with the
    event of each. A record with no old amount stays as it is and fires none."""
    cellar, mower = units
    part = {"id": mower["parts"][0]["id"], "name": "Fuel", "consume_quantity": 2}
    _edit(store, mower, {**part, "stock_source": _link(cellar)})
    tasks = [_link_task(store, mower, 3), _link_task(store, mower, None)]
    tasks.append(_link_task(store, cellar, 4))
    _run(store.add_asset({"name": "Other", "parts": [{"name": "X", "stock": 1}]}))
    fired = store._hass.bus.fired
    fired.clear()
    oil = cellar["parts"][0]
    _edit(store, cellar, {**oil, "consume_quantity": None, "stock_unit": unit})
    gone = unit == "crates"
    assert _parts(store, mower)[0]["consume_quantity"] == (None if gone else 2)
    links = [store._tasks[t["id"]]["source"]["parts"][0] for t in tasks]
    assert [x.get("quantity") for x in links] == ([None] * 3 if gone else [3, None, 4])
    assert [x["part_id"] for x in links] == [part["id"], part["id"], oil["id"]]
    found = [
        (n, d.get("asset_id") or d["task_id"], d["changed_fields"]) for n, d in fired
    ]
    assets, moved = "home_keeper_asset_updated", "home_keeper_task_updated"
    expected = [(assets, cellar["id"], ["parts"])]
    if gone:
        expected.append((assets, mower["id"], ["parts"]))
        expected += [(moved, tasks[n]["id"], ["source"]) for n in (0, 2)]
    assert found == expected


def test_a_forced_delete_removes_an_amount_in_the_unit_of_the_stock(store, units):
    cellar, mower = units
    part = {"id": mower["parts"][0]["id"], "name": "Fuel", "consume_quantity": 2}
    _edit(store, mower, {**part, "stock_source": _link(cellar)})
    task = _link_task(store, mower, 3)
    store._hass.bus.fired.clear()
    _run(store.delete_asset(cellar["id"], force=True))
    assert _parts(store, mower)[0]["consume_quantity"] is None
    names = [name for name, _data in store._hass.bus.fired]
    assert names.count("home_keeper_task_updated") == 1
    assert "quantity" not in store._tasks[task["id"]]["source"]["parts"][0]


def _complete(store, task):
    _run(store.complete_task(task["id"], NOW))
    return store._tasks[task["id"]]["completions"][-1]["ts"]


@pytest.mark.parametrize(("unit", "left"), [("BOTTLES", 9), ("crates", 5)])
def test_an_undo_gives_no_number_in_an_old_unit_back(store, units, unit, left):
    cellar, mower = units
    part = {"id": mower["parts"][0]["id"], "name": "Fuel", "consume_quantity": 4}
    _edit(store, mower, {**part, "stock_source": _link(cellar)})
    task = _link_task(store, mower, None)
    _edit(store, cellar, {**cellar["parts"][0], "stock": 9})
    ts = _complete(store, task)
    before = store._tasks[task["id"]]
    _edit(store, cellar, {**_parts(store, cellar)[0], "stock_unit": unit})
    # The record keeps its ids. A date from before the lists is found by them.
    (record,) = store._tasks[task["id"]]["completions"][-1]["stock_drawn"]
    ids = {k: v for k, v in record.items() if k != "quantity"}
    assert ids == _link(cellar)
    assert ("quantity" in record) is (left == 9)
    assert before["completions"][-1]["stock_drawn"][0]["quantity"] == 4
    _run(store.delete_completion(task["id"], ts))
    assert _parts(store, cellar)[0]["stock"] == left


@pytest.mark.parametrize(("amount", "left"), [(250, 3), (1, 3), (None, 4)])
def test_an_undo_after_a_link_to_another_unit(store, units, amount, left):
    """The part has its own stock in ml, then shares one in bottles, then has its own in
    bottles. Its old completion is still in ml, unless it took 1 with no amount."""
    cellar, mower = units
    part = {"id": mower["parts"][0]["id"], "name": "Fuel", "stock": 900}
    _edit(store, mower, {**part, "stock_unit": "ml", "consume_quantity": amount})
    task = _link_task(store, mower, None)
    ts = _complete(store, task)
    shared = {**part, "stock": None, "stock_source": _link(cellar)}
    _edit(store, mower, {**shared, "stock_unit": "bottles", "consume_quantity": None})
    own = {**part, "stock": 3, "stock_unit": "bottles", "stock_source": None}
    _edit(store, mower, own)
    _run(store.delete_completion(task["id"], ts))
    assert _parts(store, mower)[0]["stock"] == left


@pytest.mark.parametrize(
    ("before", "after", "amount", "left"),
    [
        ("", "filters", None, 5),
        ("filter", "filters", None, 5),
        ("", "filters", 2, 5),  # the first unit names the number
        ("filter", "filters", 2, 3),  # the question named the amount
        ("filters", "", 2, 3),
    ],
)
def test_an_undo_after_a_new_name_of_the_unit(store, before, after, amount, left):
    """A part that no other part shares. No question, so no stock can get lost."""
    part = {"name": "Filter", "stock": 5, "stock_unit": before}
    asset = _run(store.add_asset({"name": "Fridge", "parts": [part]}))
    task = _link_task(store, asset, amount)
    ts = _complete(store, task)
    _edit(store, asset, {**_parts(store, asset)[0], "stock_unit": after})
    _run(store.delete_completion(task["id"], ts))
    assert _parts(store, asset)[0]["stock"] == left


def test_an_undo_of_an_amount_that_the_user_removed_before_the_new_unit(store):
    """No amount is left, so no question. But 250 ml must not become 250 bottles."""
    part = {"name": "Oil", "stock": 900, "stock_unit": "ml", "consume_quantity": 250}
    asset = _run(store.add_asset({"name": "Mower", "parts": [part]}))
    task = _link_task(store, asset, None)
    ts = _complete(store, task)
    own = {**_parts(store, asset)[0], "consume_quantity": None}
    _edit(store, asset, own)
    _edit(store, asset, {**own, "stock": 3, "stock_unit": "bottles"})
    _run(store.delete_completion(task["id"], ts))
    assert _parts(store, asset)[0]["stock"] == 3


def test_old_stocks_counts_only_the_amounts_that_the_change_reaches(store, units):
    """The Mower had its own stock, and now it uses the stock of the Cellar. A task of
    the Cellar has an amount, and the Mower has none."""
    cellar, mower = units
    part = {"id": mower["parts"][0]["id"], "name": "Fuel"}
    _edit(store, mower, {**part, "stock_source": _link(cellar)})
    task = _link_task(store, cellar, 3)
    user, holder = ((x["id"], x["parts"][0]["id"]) for x in (mower, cellar))

    def found(*moved, tasks=(store._tasks[task["id"]],)):
        units = dict.fromkeys(moved, "bottles")
        return reconcile.old_stocks(units, store._assets, tasks)

    assert found(user) == {user: False}
    assert found(user, holder) == {user: True, holder: True}
    assert found(user, holder, tasks=()) == {user: False, holder: False}
    assert reconcile.old_stocks({holder: ""}, store._assets, ()) == {}


def test_forget_old_stock_reads_a_single_record_and_bad_records():
    record = {"asset_id": "a", "part_id": "p", "quantity": 2}
    other = {**record, "part_id": "q"}
    entries = [
        {"ts": "1", "stock_drawn": record},
        {"ts": "2", "stock_added": record, "stock_drawn": [other, None, record]},
        {"ts": "3", "stock_drawn": None},
    ]
    tasks = {"t": {"completions": entries}, "u": {"completions": [entries[2]]}, "v": {}}
    found = reconcile.forget_old_stock(tasks, {("a", "p"): True})
    ids = {"asset_id": "a", "part_id": "p"}
    assert found == {
        "t": {
            "completions": [
                {"ts": "1", "stock_drawn": ids},
                {"ts": "2", "stock_added": ids, "stock_drawn": [other, None, ids]},
                entries[2],
            ]
        }
    }


@pytest.mark.parametrize(
    ("name", "took", "gone"),
    [
        ("stock_drawn", 1, False),
        ("stock_drawn", 0.5, False),
        ("stock_drawn", 1.5, True),
        ("stock_added", 1, False),
        ("stock_added", 12, True),
    ],
)
def test_forget_old_stock_with_no_stated_amount(name, took, gone):
    record = {"asset_id": "a", "part_id": "p", "quantity": took}
    tasks = {"t": {"completions": [{"ts": "1", name: [record]}]}}
    found = reconcile.forget_old_stock(tasks, {("a", "p"): False})
    assert bool(found) is gone


def test_a_second_write_of_an_import_settles_a_task_of_an_old_plan(store, units):
    """The import wrote the appliances before, and the second plan of the tasks had an
    error. So the write gets the first plan, which has the old amounts."""
    cellar, _mower = units
    task = _link_task(store, cellar, 3)
    ts = _complete(store, task)
    planned = copy.deepcopy(store._tasks[task["id"]])
    asset = copy.deepcopy(store.get_asset(cellar["id"]))
    asset["parts"][0]["stock_unit"] = "crates"
    write = [(asset["id"], asset, False)]
    new_units = _run(
        store.async_import_records(assets_to_write=write, tasks_to_write=[])
    )
    key = (asset["id"], asset["parts"][0]["id"])
    assert new_units == ({key: "bottles"}, {key: True})
    _run(
        store.async_import_records(
            assets_to_write=[],
            tasks_to_write=[(task["id"], planned, False)],
            new_units=new_units,
        )
    )
    (link,) = store._tasks[task["id"]]["source"]["parts"]
    assert "quantity" not in link
    _run(store.delete_completion(task["id"], ts))
    assert _parts(store, cellar)[0]["stock"] == 6


@pytest.mark.parametrize("unit", ["BOTTLES", "crates"])
def test_an_import_with_the_task_removes_its_amount_in_the_old_unit(store, units, unit):
    cellar, _mower = units
    task = _link_task(store, cellar, 3)
    ts = _complete(store, task)
    stock = _parts(store, cellar)[0]["stock"]
    home = [store.get_asset(cellar["id"])]
    document = tr.build_document([store._tasks[task["id"]]], home, now=NOW)
    document["appliances"][0]["parts"][0]["stock_unit"] = unit
    document["tasks"][0]["name"] = "New name"
    # An entry that is in the file replaces the stored one. This one is newer.
    del document["tasks"][0]["history"]
    plan = tr.plan_import(
        document, tasks=store._tasks, assets={cellar["id"]: home[0]}, now=LATER
    )
    gone = unit == "crates"
    assert len(plan.problems) == (1 if gone else 0)
    asset, job = [(r.record_id, r.payload, False) for r in plan.records]
    store._hass.bus.fired.clear()
    _run(store.async_import_records(assets_to_write=[asset], tasks_to_write=[job]))
    (link,) = store._tasks[task["id"]]["source"]["parts"]
    assert link.get("quantity") == (None if gone else 3)
    fired = [d for n, d in store._hass.bus.fired if n == "home_keeper_task_updated"]
    assert [d["changed_fields"] for d in fired] == [
        ["name", "source"] if gone else ["name"]
    ]
    _run(store.delete_completion(task["id"], ts))
    assert _parts(store, cellar)[0]["stock"] == (stock if gone else stock + 3)


def test_an_import_of_a_link_to_another_unit_settles_the_old_completions(store, units):
    """The file links the part, which has its own stock in ml, to a stock in bottles.
    It gives the amount in bottles."""
    cellar, mower = units
    task = _link_task(store, mower, None)
    ts = _complete(store, task)
    home = [store.get_asset(x["id"]) for x in units]
    document = tr.build_document([], home, now=NOW)
    (record,) = [x for x in document["appliances"] if x["name"] == "Mower"]
    record["parts"][0] |= {"stock_source": _link(cellar), "consume_quantity": 2}
    del record["parts"][0]["stock"]
    record["parts"][0]["stock_unit"] = "bottles"
    plan = tr.plan_import(
        document, tasks=store._tasks, assets={x["id"]: x for x in home}, now=LATER
    )
    assert plan.ok
    write = [(r.record_id, r.payload, False) for r in plan.records]
    _run(store.async_import_records(assets_to_write=write, tasks_to_write=[]))
    part = {**_parts(store, mower)[0], "stock": 3, "stock_unit": "bottles"}
    _edit(store, mower, {**part, "stock_source": None})
    _run(store.delete_completion(task["id"], ts))
    assert _parts(store, mower)[0]["stock"] == 3


def test_a_task_with_its_own_amount_stops_a_link_to_another_unit(store, units):
    cellar, mower = units
    task = _link_task(store, mower, 100)
    _link_task(store, mower, None)
    part = {"id": mower["parts"][0]["id"], "name": "Fuel"}
    part["stock_source"] = _link(cellar)
    with pytest.raises(a.AssetValidationError) as err:
        _edit(store, mower, part)
    assert str(err.value).endswith(
        f"Fuel was in 'ml'. First clear the amount of this part on: {task['name']}."
    )
    document = tr.build_document([], [mower], now=NOW)
    (raw,) = document["appliances"][0]["parts"]
    for key in ("stock", "stock_unit", "consume_quantity"):
        del raw[key]
    raw["stock_source"] = _link(cellar)
    stored = {x["id"]: x for x in (cellar, mower)}
    plan = tr.plan_import(document, tasks=store._tasks, assets=stored, now=LATER)
    (problem,) = plan.problems
    assert "First clear the amount" in problem.message
    _link_task(store, cellar, 3)
    _run(store.set_task_consumables(task["id"], []))
    _edit(store, mower, part)


@pytest.mark.parametrize(
    ("unit", "ok"), [("ml", False), ("bottles", True), (None, True)]
)
def test_an_import_compares_the_unit_that_the_file_states(units, unit, ok):
    cellar, mower = units
    part = {"id": mower["parts"][0]["id"], "name": "Fuel", "consume_quantity": 250}
    part["stock_source"] = _link(cellar)
    if unit:
        part["stock_unit"] = unit
    record = {"id": mower["id"], "name": "Mower", "parts": [part]}
    for stored in ([cellar, mower], [cellar]):
        plan = _plan(_document(record), stored)
        assert plan.ok is ok
        assert [(x.severity, x.path) for x in plan.problems] == (
            [] if ok else [("error", "appliances[0].parts[0].consume_quantity")]
        )


@pytest.mark.parametrize("has_mower", [True, False])
def test_a_file_with_a_new_unit_keeps_only_the_amounts_that_it_has(
    store, units, has_mower
):
    cellar, mower = units
    part = {"id": mower["parts"][0]["id"], "name": "Fuel", "consume_quantity": 2}
    _edit(store, mower, {**part, "stock_source": _link(cellar)})
    _link_task(store, mower, 3)
    home = [store.get_asset(x["id"]) for x in (cellar, mower)]
    document = tr.build_document([], home, now=NOW)
    for record in document["appliances"]:
        if record["name"] == "Cellar":
            record["parts"][0]["stock_unit"] = "flasks"
        elif not has_mower:
            del record["parts"]
    stored = {x["id"]: x for x in home}
    plan = tr.plan_import(document, tasks=store._tasks, assets=stored, now=LATER)
    assert plan.ok
    lost = [] if has_mower else ["Fuel (Mower)"]
    lost.append("the task Replace battery")
    assert len(plan.problems) == len(lost)
    for problem, name in zip(plan.problems, lost, strict=True):
        assert f"is removed from {name}. Enter a new amount." in problem.message
    left = _planned(plan, "Mower")["parts"][0]["consume_quantity"]
    assert left == (2 if has_mower else None)
    written = [(r.record_id, r.payload, False) for r in plan.records]
    _run(store.async_import_records(assets_to_write=written, tasks_to_write=[]))
    assert _parts(store, mower)[0]["consume_quantity"] == left
    (task,) = store._tasks.values()
    assert "quantity" not in task["source"]["parts"][0]


def test_a_file_with_only_the_holder_removes_the_amount_of_the_sharer(store, units):
    cellar, mower = units
    part = {"id": mower["parts"][0]["id"], "name": "Fuel", "consume_quantity": 2}
    _edit(store, mower, {**part, "stock_source": _link(cellar)})
    home = [store.get_asset(x["id"]) for x in (cellar, mower)]
    document = tr.build_document([], home[:1], now=NOW)
    document["appliances"][0]["parts"][0]["stock_unit"] = "flasks"
    stored = {x["id"]: x for x in home}
    plan = tr.plan_import(document, tasks={}, assets=stored, now=LATER)
    (problem,) = plan.problems
    assert (problem.index, problem.severity) == (None, "warning")
    (record,) = plan.records
    written = [(record.record_id, record.payload, False)]
    _run(store.async_import_records(assets_to_write=written, tasks_to_write=[]))
    assert _parts(store, mower)[0]["consume_quantity"] is None


def test_an_old_file_and_a_new_unit_do_not_keep_the_old_amount(store, units):
    """The file is from before the link, so the stored amount stays (#589). The same
    file changes the unit of the holder, so that amount is an old one."""
    cellar, mower = units
    document = tr.build_document([], [cellar, mower], now=NOW)
    by_name = {record["name"]: record["parts"][0] for record in document["appliances"]}
    del by_name["Mower"]["stock_source"]
    by_name["Cellar"]["stock_unit"] = "flasks"
    part = {"id": mower["parts"][0]["id"], "name": "Fuel", "consume_quantity": 2}
    _edit(store, mower, {**part, "stock_source": _link(cellar)})
    plan = _plan(document, [store.get_asset(x["id"]) for x in (cellar, mower)])
    assert plan.ok
    assert _planned(plan, "Mower")["parts"][0]["consume_quantity"] is None


@pytest.mark.parametrize("amount", ["abc", 0])
def test_an_old_file_with_a_bad_amount_keeps_the_stored_amount(store, units, amount):
    cellar, mower = units
    document = tr.build_document([], [mower], now=NOW)
    part = document["appliances"][0]["parts"][0]
    del part["stock_source"]
    part |= {"stock": 3, "consume_quantity": amount}
    fuel = {"id": mower["parts"][0]["id"], "name": "Fuel", "consume_quantity": 2}
    _edit(store, mower, {**fuel, "stock_source": _link(cellar)})
    plan = _plan(document, [store.get_asset(x["id"]) for x in (cellar, mower)])
    assert plan.ok
    assert _planned(plan, "Mower")["parts"][0]["consume_quantity"] == 2


def test_an_old_file_does_not_bring_back_an_amount_in_the_old_unit(store, units):
    cellar, mower = units
    document = tr.build_document([], [mower], now=NOW)
    del document["appliances"][0]["parts"][0]["stock_source"]
    part = {"id": mower["parts"][0]["id"], "name": "Fuel", "consume_quantity": 2}
    _edit(store, mower, {**part, "stock_source": _link(cellar)})
    linked = store.get_asset(mower["id"])
    plan = _plan(document, [cellar, linked])
    assert plan.ok
    (problem,) = plan.problems
    assert "its consume_quantity in the file are not used" in problem.message
    assert _planned(plan, "Mower")["parts"] == linked["parts"]
    raw = document["appliances"][0]["parts"][0]
    raw.pop("stock", None)
    assert len(_plan(document, [cellar, linked]).problems) == 1
    for amount in (2, None):
        raw["consume_quantity"] = amount
        plan = _plan(document, [cellar, linked])
        assert plan.problems == ()
        assert _planned(plan, "Mower")["parts"] == linked["parts"]
    # With no count and no unit, the file is one that somebody wrote for this stock.
    del raw["stock_unit"]
    raw["consume_quantity"] = 3
    plan = _plan(document, [cellar, linked])
    assert plan.problems == ()
    assert _planned(plan, "Mower")["parts"][0]["consume_quantity"] == 3


_LINKS = st.sampled_from([None, "", 0, 1, 2, "gone"])


@pytest.mark.property
@given(holder=st.sampled_from([None, 0, 1, 2]), links=st.tuples(_LINKS, _LINKS, _LINKS))
def test_an_import_that_works_leaves_each_part_with_a_stock(holder, links):
    """3 appliances with 1 part each. Before, all use the stock of *holder*, or each
    has its own. The file gives each a link to any part, to none, or says nothing."""
    home = [_asset(name, {"name": "P", "stock": 3}) for name in "ABC"]
    for index, asset in enumerate(home):
        if holder not in (None, index):
            part = {"id": asset["parts"][0]["id"], "name": "P"}
            part["stock_source"] = _link(home[holder])
            home[index] = a.merge_update(asset, {"parts": [part]}, now=NOW)
    document = tr.build_document([], home, now=NOW)
    for record, link in zip(document["appliances"], links, strict=True):
        (part,) = record["parts"]
        part.pop("stock", None)
        if link in (None, ""):
            part["stock"] = 7
        if link is None:
            del part["stock_source"]
        elif link == "":
            part["stock_source"] = ""
        else:
            part["stock_source"] = _GONE if link == "gone" else _link(home[link])
    plan = _plan(document, home)
    if not any(isinstance(link, int) or link == "gone" for link in links):
        assert plan.ok
    if not plan.ok:
        return
    after = {r.record_id: r.payload for r in plan.records}
    for asset in after.values():
        a.check_stock_sources(after, asset)
        (part,) = asset["parts"]
        assert part["stock_source"] or part["stock"] in (3, 7)


def test_an_unclear_name_is_dropped_too():
    twins = [_asset("Fridge", {"name": "Filter"}) for _ in range(2)]
    link = {"asset_id": "Fridge", "part_id": "Filter"}
    tap = {"name": "Tap", "parts": [{"name": "P", "stock_source": link}]}
    (problem,) = _plan(_document(tap), twins).problems
    assert problem.severity == "warning"


def test_an_import_cannot_remove_a_part_that_a_stored_part_uses():
    fridge, tap = _pair()
    plan = _plan(_document({"id": fridge["id"], "name": "Fridge"}), [fridge, tap])
    assert plan.ok  # the record does not send its parts, so they stay
    gone = {"id": fridge["id"], "name": "Fridge", "parts": []}
    plan = _plan(_document(gone), [fridge, tap])
    assert not plan.ok
    (problem,) = plan.problems
    assert (problem.section, problem.index, problem.path) == (
        "appliances",
        0,
        "appliances[0].parts",
    )
    assert "Cartridge (Tap)" in problem.message
    assert problem.message.endswith("To keep a part, state its id in the file.")


def test_a_file_from_before_shared_stock_keeps_the_link():
    """The file says nothing about the link, so an import does not remove it."""
    fridge, tap = _pair()
    own = copy.deepcopy(tap)
    own["parts"][0].update(stock_source=None, stock=7)
    document = tr.build_document([], [own], now=NOW)
    (stated,) = document["appliances"][0]["parts"]
    assert stated.pop("stock_source") == ""
    plan = _plan(document, [fridge, tap])
    assert _planned(plan, "Tap")["parts"] == tap["parts"]
    (problem,) = plan.problems
    assert (problem.severity, problem.path) == (
        "warning",
        "appliances[0].parts[0].stock",
    )
    # A file with no count has nothing to warn about.
    del stated["stock"]
    plan = _plan(document, [fridge, tap])
    assert plan.problems == ()
    assert _planned(plan, "Tap")["parts"] == tap["parts"]


@pytest.mark.parametrize("parts", [5, "Tap", [5]])
def test_a_part_list_that_is_not_valid_is_an_error_and_not_a_crash(parts):
    _, tap = _pair()
    plan = _plan(_document({"id": tap["id"], "name": "Tap", "parts": parts}), [tap])
    assert not plan.ok


def test_an_import_restores_a_part_with_its_own_stock():
    fridge, tap = _pair()
    own = copy.deepcopy(tap)
    own["parts"][0].update(stock_source=None, stock=7)
    document = tr.build_document([], [own], now=NOW)
    plan = _plan(document, [fridge, tap])
    (part,) = _planned(plan, "Tap")["parts"]
    assert (part["stock_source"], part["stock"]) == (None, 7)
