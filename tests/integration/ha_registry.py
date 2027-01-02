"""Shared websocket helpers for reading HA's device and entity registries.

The registries are not exposed over the REST API, so registry-level assertions have
to go through the websocket API. ``test_device_cleanup.py`` and
``test_entity_cleanup.py`` each grew a private copy of this; ``test_device_attach.py``
would have been the third, so it lives here instead.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

import websockets.sync.client
from conftest import HA_URL

_WS_URL = HA_URL.replace("http://", "ws://") + "/api/websocket"


def ws_send(token: str, payload: dict) -> dict:
    """Run one websocket command as *token* and return the raw reply message.

    The raw reply (not just ``result``) so callers can assert on *failure* too — the
    admin-gate tests need the ``error`` body a non-admin gets back.
    """
    with websockets.sync.client.connect(_WS_URL) as ws:
        # HA sends auth_required first.
        msg = json.loads(ws.recv())
        assert msg["type"] == "auth_required"
        ws.send(json.dumps({"type": "auth", "access_token": token}))
        msg = json.loads(ws.recv())
        assert msg["type"] == "auth_ok", f"auth failed: {msg}"
        ws.send(json.dumps({"id": 1, **payload}))
        return json.loads(ws.recv())


@contextmanager
def entry_reload(ha, domain: str) -> Iterator[Callable[[Callable[[], Any]], None]]:
    """Watch the config entry of *domain* from the start of the block.

    The value is ``wait(call)``. It runs *call* again and again until the entry is
    unloaded and loaded again. A poll of the entry state can miss a reload, because a
    reload takes only tens of milliseconds, so this reads each change of the state.
    """
    token = ha.headers["Authorization"].split(" ", 1)[1]
    with websockets.sync.client.connect(_WS_URL) as ws:
        ws.recv()
        ws.send(json.dumps({"type": "auth", "access_token": token}))
        assert json.loads(ws.recv())["type"] == "auth_ok"
        ws.send(json.dumps({"id": 1, "type": "config_entries/subscribe"}))
        assert json.loads(ws.recv())["success"]

        def wait(call: Callable[[], Any], timeout: float = 90) -> None:
            unloaded = False
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                call()
                try:
                    message = json.loads(ws.recv(timeout=0.005))
                except TimeoutError:
                    continue
                for update in message.get("event", []):
                    if update["entry"]["domain"] != domain:
                        continue
                    if update["entry"]["state"] != "loaded":
                        unloaded = True
                    elif unloaded:
                        return
            raise AssertionError(f"the {domain} entry did not reload in {timeout} s")

        yield wait


def ws_command(ha, command_type: str) -> Any:
    """Run a single no-argument websocket command and return its result."""
    token = ha.headers["Authorization"].split(" ", 1)[1]
    msg = ws_send(token, {"type": command_type})
    assert msg.get("success"), f"{command_type} failed: {msg}"
    return msg["result"]


def device_registry(ha) -> list[dict]:
    """Every device registry entry."""
    return ws_command(ha, "config/device_registry/list")


def entity_registry(ha) -> list[dict]:
    """Every entity registry entry."""
    return ws_command(ha, "config/entity_registry/list")


def has_identifier(device: dict, domain: str, value: str) -> bool:
    """True if *device* carries the ``(domain, value)`` registry identifier.

    Identifiers come back over the websocket as a list of ``[domain, id]`` pairs
    rather than tuples, hence the explicit ``list()`` coercion.
    """
    return any(
        list(ident) == [domain, value] for ident in device.get("identifiers", [])
    )


def find_device(ha, domain: str, value: str) -> dict | None:
    """The device carrying ``(domain, value)``, or None."""
    for device in device_registry(ha):
        if has_identifier(device, domain, value):
            return device
    return None


def entities_for_device(ha, device_id: str) -> list[dict]:
    """Every entity registry entry whose ``device_id`` is *device_id*."""
    return [e for e in entity_registry(ha) if e.get("device_id") == device_id]
