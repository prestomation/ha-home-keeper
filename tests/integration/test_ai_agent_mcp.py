"""The document tools over a real MCP connection (#161).

The test acts as an app outside Home Assistant: it connects over MCP, searches a
manual, gets a link, and downloads the file with no login.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

import pytest
import requests
from conftest import HA_URL, call_service
from pdf_files import MANUAL
from test_documents import _provision

LINK = "get_document_link"


def _mcp(ha: requests.Session, method: str, params: dict[str, Any]) -> dict[str, Any]:
    response = ha.post(
        f"{HA_URL}/api/mcp/assist",
        headers={"Accept": "application/json"},
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
        timeout=60,
    )
    response.raise_for_status()
    result: dict[str, Any] = response.json()["result"]
    return result


def _tool(ha: requests.Session, name: str, **args: Any) -> dict[str, Any]:
    call = {"name": f"home_keeper__{name}", "arguments": args}
    result = _mcp(ha, "tools/call", call)
    assert not result.get("isError"), result
    data: dict[str, Any] = json.loads(result["content"][0]["text"])
    return data


@pytest.fixture
def mcp(ha: requests.Session) -> requests.Session:
    """The MCP server of Home Assistant, which is added if it is not there."""
    config = ha.get(f"{HA_URL}/api/config", timeout=10).json()
    version = tuple(int(part) for part in config["version"].split(".")[:2])
    if version < (2026, 8):
        pytest.skip("Home Assistant gives tools of an integration from 2026.8")
    url = f"{HA_URL}/api/config/config_entries"
    entries = ha.get(f"{url}/entry", timeout=10).json()
    if not any(entry["domain"] == "mcp_server" for entry in entries):
        flow = ha.post(f"{url}/flow", json={"handler": "mcp_server"}, timeout=60).json()
        if flow["type"] == "form":
            fields = {field["name"] for field in flow.get("data_schema") or []}
            data = {"llm_hass_api": ["assist"]} if "llm_hass_api" in fields else {}
            flow = ha.post(
                f"{url}/flow/{flow['flow_id']}", json=data, timeout=60
            ).json()
        assert flow["type"] == "create_entry", flow
    return ha


def test_an_app_searches_and_downloads_a_manual(mcp: requests.Session) -> None:
    name = f"Dishwasher {uuid.uuid4().hex[:8]}"
    asset = _provision(mcp, name)
    upload = requests.post(
        f"{HA_URL}/api/home_keeper/document/{asset['id']}/new",
        headers={"Authorization": mcp.headers["Authorization"]},
        files={"file": ("manual.pdf", MANUAL, "application/pdf")},
        timeout=30,
    )
    upload.raise_for_status()

    names = {tool["name"] for tool in _mcp(mcp, "tools/list", {})["tools"]}
    assert "home_keeper__get_document_link" in names

    call_service(mcp, "home_keeper", "set_options", {"ai_read_documents": False})
    for tool, args in (("search_documents", {"question": "E15"}), (LINK, {})):
        call = {
            "name": f"home_keeper__{tool}",
            "arguments": {"appliance": name, **args},
        }
        off = _mcp(mcp, "tools/call", call)
        assert "AI document access" in off["content"][0]["text"]
        assert name not in off["content"][0]["text"]
    call_service(mcp, "home_keeper", "set_options", {"ai_read_documents": True})

    found = _tool(mcp, "search_documents", question="error E15", appliance=name)
    assert found["passages"][0]["page"] == 3, found
    assert "E15 The water protection" in found["passages"][0]["text"]

    (row,) = _tool(mcp, LINK, appliance=name)["documents"]
    link = row["links"]["this_connection"]
    assert link.startswith(f"{HA_URL}/"), link
    answer = requests.get(link, timeout=10)
    assert answer.status_code == 200
    assert answer.content == MANUAL
    # The link opens only its own file.
    other = link.replace(asset["id"], "another")
    assert requests.get(other, timeout=10).status_code == 401

    call_service(mcp, "home_keeper", "set_options", {"ai_read_documents": False})
    call_service(mcp, "home_keeper", "delete_asset", {"asset_id": asset["id"]})
