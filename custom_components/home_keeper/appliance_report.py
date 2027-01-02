"""Pure aggregation for the appliance report.

Rolls the appliance records (and their spare parts) up into a flat report plus
rolled-up totals — the descriptive/ownership facts an insurance claim needs
(make/model/serial, replacement cost, the value of the spares on hand) — and
renders the same report as CSV for download.

This is the *report*, not the backup. ``transfer.py`` already exports every raw
field this module reads, so what earns this one its place is the arithmetic
(``spares_value`` per asset and the totals block) and the CSV rendering. Add a
descriptive field to an asset and it travels through ``transfer.py`` for free;
add one here only when the report should *total* or *print* it.

Imports nothing from Home Assistant so it stays unit-testable; the websocket
handler injects the area-name lookup and the current date.
"""

from __future__ import annotations

import csv
import io
import math
from datetime import date
from typing import Any

from .backend_i18n import resolve_string
from .declarative_companions import effective_area_id


def _num(value: Any) -> float:
    """Best-effort float, treating unset / unparseable values as 0.

    NaN and the infinities also read as 0, so one bad stored value cannot make the
    totals NaN (B06-7).
    """
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    return number if math.isfinite(number) else 0.0


def _spares_value(part: dict[str, Any]) -> float:
    """On-hand value of a part: unit cost * stock (0 when either is unknown).

    Stock can be fractional (half a bottle of softener), so the cost is per *unit of
    stock* — whatever unit the part counts itself in — and half a unit is worth half.
    """
    cost = part.get("cost")
    stock = part.get("stock")
    if cost is None or stock is None:
        return 0.0
    return _num(cost) * _num(stock)


def _metadata_details(asset: dict[str, Any]) -> str:
    """Flatten an asset's free-form metadata into a ``label: value; …`` summary.

    Keeps the descriptive facts (warranty, purchase date, provider…) — now
    user-defined rather than fixed columns — discoverable in the export without a
    prescriptive column per field. Serial number has its own first-class column; a
    legacy free-form "Serial" *metadata* entry (if the user added one before the field
    existed) still rides here too, so it can appear in both places.
    """
    parts = []
    for entry in asset.get("metadata") or []:
        value = entry.get("value")
        label = entry.get("label")
        if label and value:
            parts.append(f"{label}: {value}")
    return "; ".join(parts)


def build_report(
    assets: list[dict[str, Any]],
    *,
    area_names: dict[str, str] | None = None,
    device_areas: dict[str, str] | None = None,
    today: date | None = None,
) -> dict[str, Any]:
    """Return a flat appliance report: one row per appliance plus rolled-up totals.

    ``area_names`` maps ``area_id`` -> human-readable name, and ``device_areas`` maps a
    device id -> its area id. An appliance with no area of its own has the one of its
    device, as in the panel (``effectiveAreaId``). Rows are sorted by name
    so the export is stable. ``today`` is accepted for signature stability but no
    longer used (warranty is free-form metadata now, not a fixed column).
    """
    area_names = area_names or {}
    rows: list[dict[str, Any]] = []
    total_cost = 0.0
    total_spares = 0.0
    for asset in assets:
        parts = asset.get("parts") or []
        # Accumulate the raw spares sum into the total (round once at the end), so the
        # grand total can't drift a cent from re-rounding already-rounded rows.
        raw_spares = sum(_spares_value(p) for p in parts)
        spares_value = round(raw_spares, 2)
        cost = asset.get("cost")
        device_area = (device_areas or {}).get(asset.get("device_id") or "")
        area_id = effective_area_id(asset.get("area_id"), device_area)
        rows.append(
            {
                "id": asset.get("id"),
                "name": asset.get("name") or "",
                "kind": asset.get("kind"),
                "area": area_names.get(area_id) if area_id else None,
                "manufacturer": asset.get("manufacturer") or "",
                "model": asset.get("model") or "",
                "serial_number": asset.get("serial_number") or "",
                "cost": cost,
                "spares_value": spares_value,
                "part_count": len(parts),
                "details": _metadata_details(asset),
            }
        )
        total_cost += _num(cost)
        total_spares += raw_spares
    # The `.upper()` mutant of this line is equivalent: the call is here to fold
    # case, and either direction folds it consistently, so no pair of names can
    # order differently under the two. Only the presence of a fold is observable,
    # and `test_rows_sorted_by_name_case_insensitive` asserts on that.
    rows.sort(key=lambda r: (r["name"] or "").lower())  # pragma: no mutate
    totals = {
        "asset_count": len(rows),
        "total_cost": round(total_cost, 2),
        "spares_value": round(total_spares, 2),
        "grand_total": round(total_cost + total_spares, 2),
    }
    return {"assets": rows, "totals": totals}


# (row key, backend_strings header key) — the columns most useful on an insurance
# schedule. ``serial_number`` is a first-class identity column; the remaining
# free-form descriptive facts (warranty, dates, provider…) ride in the trailing
# Details column rather than a fixed column each.
_CSV_COLUMNS = (
    ("name", "report.csv.name"),
    ("area", "report.csv.area"),
    ("manufacturer", "report.csv.manufacturer"),
    ("model", "report.csv.model"),
    ("serial_number", "report.csv.serial_number"),
    ("cost", "report.csv.cost"),
    ("spares_value", "report.csv.spares_value"),
    ("details", "report.csv.details"),
)


def _cell(value: Any) -> str:
    """Stringify a CSV cell, neutralizing spreadsheet formula injection.

    A cell that a spreadsheet would treat as a formula (leading ``= + - @`` or a
    leading tab/CR) is prefixed with an apostrophe so Excel/Sheets/LibreOffice show
    it as literal text rather than evaluating it. Our numeric columns are
    non-negative, so this never mangles a real number.
    """
    if value is None:
        return ""
    text = str(value)
    if text and text[0] in "=+-@\t\r":
        return "'" + text
    return text


def report_to_csv(
    report: dict[str, Any],
    *,
    # Two mutants of this line survive on purpose, and no assertion can kill
    # either: ``resolve_string`` falls back to English for a language it cannot
    # resolve, so any other default string behaves exactly like "en". mutmut
    # scores the default anyway — ``# pragma: no mutate`` does not suppress a
    # mutant on an argument default the way it does on a statement.
    lang: str = "en",
) -> str:
    """Render :func:`build_report` output as CSV (a row per asset + a TOTAL row).

    Column headers and the ``TOTAL`` row label are localized to *lang* (the
    caller's ``hass.config.language``) via ``backend_strings/<lang>.json`` — this
    module has no HA import, so the resolved language is threaded in as a plain
    string rather than read from ``hass`` directly.
    """
    buf = io.StringIO()
    writer = csv.writer(buf)
    headers = [resolve_string(lang, key) for _key, key in _CSV_COLUMNS]
    writer.writerow(headers)
    for row in report.get("assets", []):
        writer.writerow([_cell(row.get(key)) for key, _header_key in _CSV_COLUMNS])
    totals = report.get("totals", {})
    # Blank spacer, then a TOTAL row with the totals placed under their own columns.
    keys = [key for key, _header_key in _CSV_COLUMNS]
    total_row = [""] * len(_CSV_COLUMNS)
    total_row[0] = resolve_string(lang, "report.csv.total")
    total_row[keys.index("cost")] = _cell(totals.get("total_cost"))
    total_row[keys.index("spares_value")] = _cell(totals.get("spares_value"))
    writer.writerow([])
    writer.writerow(total_row)
    return buf.getvalue()
