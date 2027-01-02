"""Test helpers for integrations that contribute tasks to Home Keeper.

Import this from *your* integration's test suite (it needs a real Home Assistant
test environment, e.g. ``pytest-homeassistant-custom-component``) to exercise the
cross-integration contract — creating tasks, completing and un-completing them, and
receiving the ``home_keeper_task_completed`` / ``home_keeper_task_uncompleted``
events — **without** standing up Home Keeper's panel, storage, or entities.

The fake is built on Home Keeper's own model/recurrence code and the shared event
payload builder (:mod:`home_keeper.events`), so it stays in lockstep with the real
integration: if the contract changes, this fake changes with it. See
``docs/INTEGRATING.md``.

Example
-------
    from home_keeper.testing import async_setup_fake_home_keeper

    async def test_my_integration_syncs(hass):
        hk = await async_setup_fake_home_keeper(hass)

        # ... set up your integration; it calls home_keeper.add_task ...
        task = hk.get_task_by_source("my_integration", thing_id="abc")

        # Simulate the user checking the task off in Home Keeper (origin=None):
        hk.fire_user_completion(task["id"])
        await hass.async_block_till_done()
        # ... assert your integration mirrored the completion ...

        # Simulate the user undoing that completion again:
        ts = hk.tasks[task["id"]]["completions"][-1]["ts"]
        hk.fire_user_uncompletion(task["id"], ts)
        await hass.async_block_till_done()
        # ... assert your integration dropped its mirrored record ...
"""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.util import dt as dt_util

from . import assets as assets_model
from . import events, models, recurrence, steps
from .const import (
    DOMAIN,
    EVENT_ASSET_CREATED,
    EVENT_ASSET_UPDATED,
    EVENT_PART_LOW_STOCK,
    EVENT_PART_OUT_OF_STOCK,
    EVENT_PART_RESTOCKED,
    EVENT_TASK_COMPLETED,
    EVENT_TASK_CREATED,
    EVENT_TASK_DELETED,
    EVENT_TASK_STEP_CHECKED,
    EVENT_TASK_TRIGGERED,
    EVENT_TASK_UNCOMPLETED,
    EVENT_TASK_UPDATED,
    REC_SENSOR,
    REC_TRIGGERED,
    TASK_SOURCE_PARTS,
)
from .reconcile import (
    drop_old_amounts,
    forget_old_stock,
    is_use_task,
    old_stocks,
    own_amounts,
    stock_links,
)
from .resolve import resolve_step_id
from .sensor_tasks import is_latest_decision, latest_decision_ts
from .service_errors import store_errors
from .store import _changed_fields as _store_changed_fields
from .store import _check_deletable, _reject_completion_blocked

# Permissive schema: the fake mirrors behaviour, not field validation. Your
# integration's real calls still flow through Home Keeper's strict schemas in
# production.
_ANY = vol.Schema({}, extra=vol.ALLOW_EXTRA)

# Stock transition -> the bus event it fires, as ``store.py`` maps them.
_STOCK_EVENT = {
    assets_model.STOCK_LOW: EVENT_PART_LOW_STOCK,
    assets_model.STOCK_OUT: EVENT_PART_OUT_OF_STOCK,
    assets_model.STOCK_RESTOCKED: EVENT_PART_RESTOCKED,
}


class FakeHomeKeeper:
    """In-memory stand-in for Home Keeper's services + completion event.

    Registers the real service names (``add_task``/``update_task``/``delete_task``/
    ``complete_task``/``delete_completion``/``list_tasks``) on the test ``hass`` and
    fires the genuine ``home_keeper_task_completed`` /
    ``home_keeper_task_uncompleted`` events as completions are recorded and undone.

    The appliance half is here too (``add_asset``/``update_asset``/
    ``update_managed_asset``/``list_assets``/``set_task_consumable``/
    ``adjust_part_stock``), for an integration that keeps an appliance of its own and
    draws stock off its parts. Completing a linked task consumes the spares, so a
    glue asserts on the count the same way it would against the real Home Keeper.
    """

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.tasks: dict[str, dict[str, Any]] = {}
        # Appliances, the same way: real records built by ``assets.build_asset`` and
        # edited by the real merge helpers, so an integration that keeps an appliance
        # of its own (a battery pool, a filter cupboard) tests against the rules that
        # ship rather than against a second description of them.
        self.assets: dict[str, dict[str, Any]] = {}

    # -- service handlers (names + shapes match the real integration) ---------

    async def _add_task(self, call: ServiceCall) -> dict[str, Any]:
        models.refuse_step_checks(dict(call.data))
        task = models.build_task(dict(call.data), now=dt_util.now())
        self.tasks[task["id"]] = task
        self.hass.bus.async_fire(EVENT_TASK_CREATED, events.task_event_data(task))
        return {"task_id": task["id"]}

    async def _update_task(self, call: ServiceCall) -> None:
        data = dict(call.data)
        task_id = data.pop("task_id")
        before = self.tasks[task_id]
        models.refuse_step_checks(data)
        merged = models.merge_update(before, data, now=dt_util.now())
        # Compute changed_fields as a real before/after diff — matching the store — so
        # the fake fires the update event only "when a task actually changes" (an
        # unchanged field must not produce a spurious event the real integration
        # wouldn't). The whole point of this module is that it can't drift.
        changed = _store_changed_fields(before, merged)
        self.tasks[task_id] = merged
        if changed:
            self.hass.bus.async_fire(
                EVENT_TASK_UPDATED,
                events.task_event_data(merged, extra={"changed_fields": changed}),
            )

    async def _delete_task(self, call: ServiceCall) -> None:
        # The store's own guard, so a delete that the real service refuses is refused
        # here with the same error: a ``deletion_protected`` task whose owner is loaded
        # needs ``force``.
        task = self.tasks.get(call.data["task_id"])
        if task is not None:
            with store_errors():
                _check_deletable(self.hass, task, force=call.data.get("force", False))
            del self.tasks[task["id"]]
            self.hass.bus.async_fire(EVENT_TASK_DELETED, events.task_event_data(task))

    async def _complete_task(self, call: ServiceCall) -> None:
        self._complete(
            call.data["task_id"],
            call.data.get("completed_at"),
            call.data.get("origin"),
        )

    async def _delete_completion(self, call: ServiceCall) -> None:
        self._uncomplete(
            call.data["task_id"],
            call.data["ts"],
            call.data.get("origin"),
        )

    async def _check_step(self, call: ServiceCall) -> None:
        # 1 step to an absolute value, like ``store.check_step``: a call that changes
        # nothing fires nothing.
        task = dict(self.tasks[call.data["task_id"]])
        step_id = resolve_step_id(task, call.data["step_id"])
        if not steps.check(task, step_id, call.data["done"]):
            return
        self.tasks[task["id"]] = task
        extra = events.step_checked_extra(
            steps.find_step(task, step_id) or {},
            steps.step_counts(task),
            origin=call.data.get("origin"),
        )
        self.hass.bus.async_fire(
            EVENT_TASK_STEP_CHECKED, events.task_event_data(task, extra=extra)
        )

    async def _trigger_task(self, call: ServiceCall) -> None:
        # Arm a condition-driven task: next_due -> now (due). Mirrors the real
        # store.trigger_task — including which recurrence types it accepts — so glue
        # tests catch a caller that arms a floating/fixed task by mistake. Sensor tasks
        # are accepted for the same reason the real store accepts them: Home Keeper's
        # own watcher arms them through this path.
        task = self.tasks.get(call.data["task_id"])
        if task is None:
            return
        if task.get("recurrence_type") not in (REC_TRIGGERED, REC_SENSOR):
            raise models.TaskValidationError(
                "trigger_task is only valid for triggered or sensor-based tasks"
            )
        task["next_due"] = dt_util.now().isoformat()
        self.hass.bus.async_fire(EVENT_TASK_TRIGGERED, events.task_event_data(task))

    async def _list_tasks(self, call: ServiceCall) -> dict[str, Any]:
        return {"tasks": [dict(t) for t in self.tasks.values()]}

    # -- appliances -----------------------------------------------------------

    async def _add_asset(self, call: ServiceCall) -> None:
        # No response, because the real ``add_asset`` has none: a caller finds the
        # appliance it just made with ``list_assets`` (or ``get_asset_by_source``).
        asset = assets_model.build_asset(dict(call.data), now=dt_util.now())
        after = {**self.assets, asset["id"]: asset}
        assets_model.check_stock_sources(after, asset)
        sent = call.data.get("parts") or []
        assets_model.check_shared_amounts(self.assets, after, asset["id"], sent, {})
        self.assets[asset["id"]] = asset
        self.hass.bus.async_fire(EVENT_ASSET_CREATED, events.asset_event_data(asset))

    async def _update_asset(self, call: ServiceCall) -> None:
        data = dict(call.data)
        asset_id = data.pop("asset_id")
        before = self.assets[asset_id]
        merged = assets_model.merge_update(before, data, now=dt_util.now())
        after = {**self.assets, asset_id: merged}
        kept = {part["id"] for part in merged["parts"]}
        gone = [p for p in before.get("parts") or [] if p["id"] not in kept]
        assets_model.refuse_used_stock(after, merged, gone)
        assets_model.check_stock_sources(after, merged)
        assets_model.check_shared_amounts(
            self.assets,
            after,
            asset_id,
            data.get("parts") or [],
            own_amounts(self.tasks.values()),
        )
        moved = assets_model.parts_with_new_unit(self.assets, after)
        resized = assets_model.drop_old_amounts(self.assets, after, moved)
        units = assets_model.parts_with_new_unit(self.assets, after, linked=True)
        stocks = old_stocks(units, self.assets, self.tasks.values())
        self.tasks.update(forget_old_stock(self.tasks, stocks))
        for changed_id, record in {asset_id: merged, **resized}.items():
            was, self.assets[changed_id] = self.assets[changed_id], record
            self._announce_asset(was, record)
        for task_id, task in drop_old_amounts(self.tasks, moved).items():
            self.tasks[task_id] = task
            self.hass.bus.async_fire(
                EVENT_TASK_UPDATED,
                events.task_event_data(task, extra={"changed_fields": ["source"]}),
            )

    async def _update_managed_asset(self, call: ServiceCall) -> None:
        data = dict(call.data)
        asset = self.assets[data["asset_id"]]
        if not assets_model.asset_is_managed(asset):
            raise assets_model.AssetValidationError(
                "update_managed_asset only writes an appliance an integration owns; "
                "use update_asset."
            )
        before = dict(asset)
        if data.get("name") is not None:
            renamed = str(data["name"]).strip()
            if not renamed:
                raise assets_model.AssetValidationError("name must not be empty")
            asset["name"] = renamed
        if data.get("parts") is not None:
            asset["parts"] = assets_model.apply_managed_parts(
                before.get("parts") or [],
                data["parts"],
                used=frozenset(assets_model.stock_users(self.assets, asset["id"])),
                today=dt_util.now().date(),
            )
        self._announce_asset(before, asset)

    async def _list_assets(self, call: ServiceCall) -> dict[str, Any]:
        return {"assets": [dict(a) for a in self.assets.values()]}

    async def _set_task_consumable(self, call: ServiceCall) -> None:
        data = dict(call.data)
        task = self.tasks[data["task_id"]]
        # ``parts`` sets the whole list; the asset_id/part_id pair sets a list of 1.
        if "parts" in data:
            raw_links = list(data["parts"] or [])
        elif data.get("asset_id") and data.get("part_id"):
            raw_links = [data]
        else:
            raw_links = []
        links: list[dict[str, Any]] = []
        for raw in raw_links:
            asset_id, part_id = str(raw["asset_id"]), str(raw["part_id"])
            if assets_model.find_part(self.assets[asset_id], part_id) is None:
                raise models.TaskValidationError(
                    f"asset {asset_id!r} has no part {part_id!r}"
                )
            link: dict[str, Any] = {"asset_id": asset_id, "part_id": part_id}
            amount = assets_model.normalize_link_quantity(raw.get("quantity"))
            if amount is not None:
                link["quantity"] = amount
            links.append(link)
        # Merge, exactly like the real store: another integration's namespace on the
        # same task survives a user linking or clearing a consumable.
        source = dict(task.get("source") or {})
        if links:
            source[TASK_SOURCE_PARTS] = links
        else:
            source.pop(TASK_SOURCE_PARTS, None)
        task["source"] = source or None
        self.hass.bus.async_fire(
            EVENT_TASK_UPDATED,
            events.task_event_data(task, extra={"changed_fields": ["source"]}),
        )

    async def _adjust_part_stock(self, call: ServiceCall) -> dict[str, Any]:
        asset = self.assets[call.data["asset_id"]]
        part = assets_model.find_part(asset, call.data["part_id"])
        if part is None:
            raise assets_model.AssetValidationError(
                f"asset {call.data['asset_id']!r} has no part {call.data['part_id']!r}"
            )
        asset, part = assets_model.stock_owner(self.assets, asset, part)
        before = part.get("stock")
        self._emit_stock_event(
            assets_model.adjust_part_stock(part, float(call.data["delta"])),
            asset,
            part,
        )
        # The same report the real service returns, so a glue can keep the delta it
        # really applied and undo exactly that.
        return assets_model.stock_report(
            part, assets_model.stock_delta(before, part.get("stock"))
        )

    def _announce_asset(self, before: dict[str, Any], after: dict[str, Any]) -> None:
        """Fire ``home_keeper_asset_updated`` only when something really moved."""
        changed = _store_changed_fields(before, after)
        if changed:
            self.hass.bus.async_fire(
                EVENT_ASSET_UPDATED,
                events.asset_event_data(after, extra={"changed_fields": changed}),
            )
        for transition, part in assets_model.stock_crossings(
            before.get("parts") or [], after.get("parts") or []
        ):
            self._emit_stock_event(transition, after, part)

    def _emit_stock_event(
        self, transition: str, asset: dict[str, Any], part: dict[str, Any]
    ) -> None:
        event = _STOCK_EVENT.get(transition)
        if event is not None:
            self.hass.bus.async_fire(event, events.stock_event_data(asset, part))

    def _stamp_part_replacement(self, task: dict[str, Any], when: Any) -> None:
        """Draw a completed task's consumables off their parts, like the real store.

        The twin of ``store._stamp_part_replacement``: for each linked part, the
        link's own ``quantity`` when it states one, the part's per-use amount
        otherwise. It is what lets a glue assert that completing "Replace battery"
        really took 2 AAA cells off the count.
        """
        if is_use_task(task):
            # A counted wear item's use task carries a part source of its own. It
            # records a use, not a renewal, so it stamps nothing and draws nothing.
            return
        ts = when.isoformat() if hasattr(when, "isoformat") else str(when)
        entry = next(
            (c for c in task.get("completions", []) if c.get("ts") == ts), None
        )
        for link in stock_links(task):
            asset = self.assets.get(str(link.get("asset_id")))
            if asset is None:
                continue
            part = assets_model.find_part(asset, str(link.get("part_id")))
            if part is None:
                continue
            part["last_replaced"] = (
                dt_util.as_local(when).date().isoformat()
                if hasattr(when, "date")
                else str(when)[:10]
            )
            amount = assets_model.part_draw(part, link.get("quantity"))
            asset, part = assets_model.stock_owner(self.assets, asset, part)
            before = part.get("stock")
            self._emit_stock_event(
                assets_model.consume_part_stock(part, quantity=amount), asset, part
            )
            # Record what was really taken on the completion, like the real store,
            # so an undo gives exactly that back.
            drawn = assets_model.stock_delta(before, part.get("stock"))
            if before is not None and drawn < 0 and entry is not None:
                entry.setdefault("stock_drawn", []).append(
                    {
                        "asset_id": asset.get("id"),
                        "part_id": part.get("id"),
                        "quantity": -drawn,
                    }
                )

    def _return_stock_drawn(self, entry: dict[str, Any]) -> None:
        """Give back what a deleted completion took, like the real store does."""
        drawn = entry.get("stock_drawn")
        for record in drawn if isinstance(drawn, list) else [drawn]:
            if not isinstance(record, dict):
                continue
            asset = self.assets.get(str(record.get("asset_id")))
            if asset is None:
                continue
            part = assets_model.find_part(asset, str(record.get("part_id")))
            if part is None or not assets_model.part_tracks_stock(part):
                continue
            self._emit_stock_event(
                assets_model.adjust_part_stock(
                    part, float(record.get("quantity") or 0)
                ),
                asset,
                part,
            )

    # -- test helpers ---------------------------------------------------------

    def _complete(
        self, task_id: str, completed_at: Any | None, origin: str | None
    ) -> dict[str, Any]:
        task = self.tasks.get(task_id)
        if task is None:
            raise KeyError(task_id)
        # Only the owner's ``origin`` completes a ``completion_blocked`` task. A user
        # cannot, so ``fire_user_completion`` is refused too.
        with store_errors():
            _reject_completion_blocked(task, origin)
        now = dt_util.now()
        when = completed_at or now
        # The real complete_task service coerces completed_at via cv.datetime before
        # the store sees it; mirror that so callers can pass an ISO string (as a
        # contributing integration naturally would).
        if isinstance(when, str):
            when = dt_util.parse_datetime(when) or now
        if when.tzinfo is None:
            when = when.replace(tzinfo=now.tzinfo)
        updated = recurrence.apply_completion(dict(task), when, now=now)
        # The latest Done clears the steps, like the real store.
        latest = is_latest_decision(task, when)
        steps.clear_for_next_time(updated, when.isoformat(), before=task, latest=latest)
        self.tasks[task_id] = updated
        # Completing a task linked to a consumable draws the spares off the part, at
        # Home Keeper's own chokepoint — so it happens whatever the ``origin`` is, and
        # a glue can assert on the count rather than on its own bookkeeping.
        self._stamp_part_replacement(updated, when)
        self.hass.bus.async_fire(
            EVENT_TASK_COMPLETED, events.completion_event_data(updated, when, origin)
        )
        return updated

    def _uncomplete(self, task_id: str, ts: str, origin: str | None) -> dict[str, Any]:
        task = self.tasks.get(task_id)
        if task is None:
            raise KeyError(task_id)
        # Mirror the real store: a ``ts`` that isn't in the history is a no-op, and no
        # event announces an undo that didn't happen.
        removed = next(
            (e for e in task.get("completions", []) if e.get("ts") == ts), None
        )
        if removed is None:
            return task
        updated = recurrence.remove_completion(dict(task), ts, now=dt_util.now())
        if ts == latest_decision_ts(task):
            steps.restore(updated, removed)
        self.tasks[task_id] = updated
        self._return_stock_drawn(removed)
        self.hass.bus.async_fire(
            EVENT_TASK_UNCOMPLETED,
            events.task_event_data(updated, extra={"ts": ts, "origin": origin}),
        )
        return updated

    def fire_user_completion(
        self, task_id: str, completed_at: Any | None = None
    ) -> dict[str, Any]:
        """Simulate a user checking the task off in the UI (``origin`` None)."""
        return self._complete(task_id, completed_at, None)

    def fire_user_uncompletion(self, task_id: str, ts: str) -> dict[str, Any]:
        """Simulate a user undoing a completion in the UI (``origin`` None)."""
        return self._uncomplete(task_id, ts, None)

    def get_task_by_source(self, namespace: str, **match: Any) -> dict[str, Any] | None:
        """Return the first task whose ``source[namespace]`` matches all kwargs."""
        for task in self.tasks.values():
            src = (task.get("source") or {}).get(namespace)
            if isinstance(src, dict) and all(src.get(k) == v for k, v in match.items()):
                return task
        return None

    def get_asset_by_source(
        self, namespace: str, **match: Any
    ) -> dict[str, Any] | None:
        """Return the first appliance whose ``source[namespace]`` matches all kwargs."""
        for asset in self.assets.values():
            src = (asset.get("source") or {}).get(namespace)
            if isinstance(src, dict) and all(src.get(k) == v for k, v in match.items()):
                return asset
        return None

    def part_named(self, asset_id: str, name: str) -> dict[str, Any] | None:
        """Return the part of *asset_id* called *name*, or None."""
        asset = self.assets.get(asset_id)
        for part in (asset or {}).get("parts") or []:
            if part.get("name") == name:
                return part
        return None

    # -- lifecycle ------------------------------------------------------------

    def register(self) -> None:
        reg = self.hass.services.async_register
        reg(
            DOMAIN,
            "add_task",
            self._add_task,
            _ANY,
            supports_response=SupportsResponse.OPTIONAL,
        )
        reg(DOMAIN, "update_task", self._update_task, _ANY)
        reg(DOMAIN, "delete_task", self._delete_task, _ANY)
        reg(DOMAIN, "complete_task", self._complete_task, _ANY)
        reg(DOMAIN, "delete_completion", self._delete_completion, _ANY)
        reg(DOMAIN, "check_step", self._check_step, _ANY)
        reg(DOMAIN, "trigger_task", self._trigger_task, _ANY)
        reg(
            DOMAIN,
            "list_tasks",
            self._list_tasks,
            _ANY,
            supports_response=SupportsResponse.ONLY,
        )
        reg(DOMAIN, "add_asset", self._add_asset, _ANY)
        reg(DOMAIN, "update_asset", self._update_asset, _ANY)
        reg(DOMAIN, "update_managed_asset", self._update_managed_asset, _ANY)
        reg(DOMAIN, "set_task_consumable", self._set_task_consumable, _ANY)
        reg(
            DOMAIN,
            "adjust_part_stock",
            self._adjust_part_stock,
            _ANY,
            supports_response=SupportsResponse.OPTIONAL,
        )
        reg(
            DOMAIN,
            "list_assets",
            self._list_assets,
            _ANY,
            supports_response=SupportsResponse.ONLY,
        )

    def remove(self) -> None:
        for name in (
            "add_task",
            "update_task",
            "delete_task",
            "complete_task",
            "delete_completion",
            "check_step",
            "trigger_task",
            "list_tasks",
            "add_asset",
            "update_asset",
            "update_managed_asset",
            "set_task_consumable",
            "adjust_part_stock",
            "list_assets",
        ):
            self.hass.services.async_remove(DOMAIN, name)


async def async_setup_fake_home_keeper(hass: HomeAssistant) -> FakeHomeKeeper:
    """Register the fake Home Keeper services on *hass* and return the handle."""
    fake = FakeHomeKeeper(hass)
    fake.register()
    return fake
