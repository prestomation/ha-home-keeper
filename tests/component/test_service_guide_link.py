"""The guide link in a service description gets its address from the registration."""

from __future__ import annotations

import json
import re
from pathlib import Path

from homeassistant.core import HomeAssistant

from custom_components.home_keeper.const import SERVICES_GUIDE_URL

ROOT = Path(__file__).resolve().parents[2]
STRINGS = ROOT / "custom_components" / "home_keeper" / "strings.json"


async def test_each_placeholder_of_a_description_has_a_value(
    hass: HomeAssistant, hk
) -> None:
    text = await hass.async_add_executor_job(STRINGS.read_text, "utf-8")
    services = json.loads(text)["services"]
    registered = hass.services.async_services()["home_keeper"]
    linked = {}
    for name, strings in services.items():
        wanted = set(re.findall(r"\{(\w+)\}", strings["description"]))
        values = registered[name].description_placeholders or {}
        assert wanted == set(values), name
        if wanted:
            linked[name] = values["guide_url"]
    assert linked == {"add_task": SERVICES_GUIDE_URL, "add_asset": SERVICES_GUIDE_URL}


async def test_the_link_goes_to_a_page_of_the_guide(hass: HomeAssistant, hk) -> None:
    slug = SERVICES_GUIDE_URL.rsplit("/", 1)[1]
    page = ROOT / "docs" / "guide" / "automation" / f"{slug}.md"
    assert await hass.async_add_executor_job(page.is_file)
