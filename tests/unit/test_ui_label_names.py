"""The name of a UI item is a short noun phrase (rule U-07 of the shared style guide).

A label such as "Reset or run when done" is a sentence part, not the name of a thing.
This scan finds such a label when it is added, before a person reviews the screen.

* ``locales/en.json``: ``KEY_GROUPS`` says which keys are names. A key that fits no row
  fails, so a new group of keys gets a row.
* ``strings.json`` and ``services.yaml``: each form field and service field is a name.

There is no list of exceptions. If the scan finds a label, write a better label and
put what the item does in its help text (``.amazonq/rules/writing-style.md``).
"""

from __future__ import annotations

import json
import re
from fnmatch import fnmatchcase
from pathlib import Path

import pytest
import yaml

_COMPONENT = Path(__file__).resolve().parents[2] / "custom_components" / "home_keeper"

MAX_WORDS = 3

# A word of a condition or a question, in any position.
_CONDITION = re.compile(
    r"\b(when|whenever|if|unless|until|whether|or|who|what|which"
    r"|where|why|how|do you)\b",
    re.IGNORECASE,
)
# A name that stops on one of these words is the start of a sentence: "Reorder at".
_OPEN_END = re.compile(r"\b(as|at|by|every|for|from|in|of|on|to|with)$", re.IGNORECASE)
# A name that starts with one of these words is a command: "Allow snooze". A verb that
# is also a noun in a name, such as the "use" of "Use task name", is not here.
_COMMAND = re.compile(
    r"^(add|allow|also|attach|clear|create|delete|enable|hide|include|only|remove"
    r"|require|rotate|send|show|sync|track|treat|turn) ",
    re.IGNORECASE,
)
_PLACEHOLDER = re.compile(r"\{\w+\}")
# A unit or a mark of 1 word is not a part of the name: "(days)", "(optional)".
_UNIT = re.compile(r"\(\S+\)")
_WORD = re.compile(r"\w+(?:['\u2019/-]\w+)*")

NAME = "name"
BUTTON = "button or menu command"
DIALOG = "text of a dialog"
OPTION = "choice of a list"
STATUS = "status, count or value"
TEXT = "help, hint or message"

# The keys of en.json. The first row that fits a key decides. In a group that has form
# labels, such as settings, the last row is NAME. A new key there is a name until a row
# says that it is not.
KEY_GROUPS: tuple[tuple[str, str], ...] = (
    # A form field is always a name, so this row is first: `field.note` is not a note.
    ("field.*", NAME),
    # All groups: a suffix that says what the text is
    ("*.label", NAME),
    ("*[._]heading", NAME),
    ("*Heading", NAME),
    ("*[._]help", TEXT),
    ("*Help", TEXT),
    ("*Hint", TEXT),
    ("*HintRoll", TEXT),
    ("*[._]empty", TEXT),
    ("*Empty", TEXT),
    ("*[._]note", TEXT),
    ("*.tip", TEXT),
    ("*Failed", TEXT),
    ("*.noMatch", TEXT),
    # Groups of 1 kind
    ("section.*", NAME),
    ("form.section.*", NAME),
    ("group.*", NAME),
    ("meta.seed.*", NAME),
    ("tab.*", NAME),
    ("app.*", NAME),
    ("btn.*", BUTTON),
    ("tree.*", BUTTON),
    ("completion.*", DIALOG),
    ("confirm.*", DIALOG),
    ("defer.*", DIALOG),
    ("form.*.edit", DIALOG),
    ("form.*.new", DIALOG),
    ("move.*", DIALOG),
    ("note.*", DIALOG),
    ("opt.*", OPTION),
    ("view.*", OPTION),
    ("asset.*", STATUS),
    ("chip.*", STATUS),
    ("counted.*", STATUS),
    ("due.*", STATUS),
    ("form.*", STATUS),
    ("history.*", STATUS),
    ("part.*", STATUS),
    ("profile.*", STATUS),
    ("recurrence.*", STATUS),
    ("sensor.*", STATUS),
    ("upcoming.*", STATUS),
    ("appliance.*", TEXT),
    ("appliances.*", TEXT),
    ("card.*", TEXT),
    ("doc.*", TEXT),
    ("done.*", TEXT),
    ("duplicate.*", TEXT),
    ("error.*", TEXT),
    ("help.*", TEXT),
    ("hint.*", TEXT),
    ("managed.*", TEXT),
    ("panelTab.*", TEXT),
    ("tasks.*", TEXT),
    ("toast.*", TEXT),
    ("undo.*", TEXT),
    # companions
    ("companions.chip.*", STATUS),
    ("companions.option.*", OPTION),
    ("companions.discover", TEXT),
    ("companions.showTab", BUTTON),
    ("companions.*", BUTTON),
    # declarative.companions
    ("declarative.companions.add*", BUTTON),
    ("declarative.companions.edit*", BUTTON),
    ("declarative.companions.delete", BUTTON),
    ("declarative.companions.remove_key", BUTTON),
    ("declarative.companions.exclude", BUTTON),
    ("declarative.companions.include", BUTTON),
    ("declarative.companions.preset_show_all.*", BUTTON),
    ("declarative.companions.preset_hide_other", BUTTON),
    ("declarative.companions.summary_reset", BUTTON),
    ("declarative.companions.delete_confirm", DIALOG),
    ("declarative.companions.preset_picker_title", DIALOG),
    ("declarative.companions.any_integration", OPTION),
    ("declarative.companions.custom", OPTION),
    ("declarative.companions.platform.*", OPTION),
    ("declarative.companions.shape.*", OPTION),
    ("declarative.companions.trigger_mode.*", OPTION),
    ("declarative.companions.chip_*", STATUS),
    ("declarative.companions.excluded_heading.*", STATUS),
    ("declarative.companions.keys_entities.*", STATUS),
    ("declarative.companions.keys_without", STATUS),
    ("declarative.companions.matches", STATUS),
    ("declarative.companions.preset_from", STATUS),
    ("declarative.companions.preview_*", STATUS),
    ("declarative.companions.summary_*", STATUS),
    ("declarative.companions.*_none", TEXT),
    ("declarative.companions.*_placeholder", TEXT),
    ("declarative.companions.*_search", TEXT),
    ("declarative.companions.requires_integration", TEXT),
    ("declarative.companions.*", NAME),
    # detail
    ("detail.archivedOn", STATUS),
    ("detail.gone", TEXT),
    ("detail.noNotes", TEXT),
    ("detail.*", NAME),
    # filter
    ("filter.clear*", BUTTON),
    ("filter.toggleCount", STATUS),
    ("filter.*", NAME),
    # labels (the QR labels)
    ("labels.button", BUTTON),
    ("labels.cop*", BUTTON),
    ("labels.downloadPng", BUTTON),
    ("labels.print*", BUTTON),
    ("labels.select*", BUTTON),
    ("labels.paper.*", OPTION),
    ("labels.textPos.*", OPTION),
    ("labels.dpiOption", OPTION),
    ("labels.line.*", OPTION),
    ("labels.appWarning*", TEXT),
    ("labels.base*", TEXT),
    ("labels.nothingListed", TEXT),
    ("labels.*", NAME),
    # layout
    ("layout.short.*", STATUS),
    ("layout.cardAria", STATUS),
    ("layout.*", NAME),
    # notify (notifications and profiles)
    ("notify.add*", BUTTON),
    ("notify.delete", BUTTON),
    ("notify.profile_edit", BUTTON),
    ("notify.test*", BUTTON),
    ("notify.opt.*", OPTION),
    ("notify.profile_scope", STATUS),
    ("notify.scope.*", STATUS),
    ("notify.no_targets", TEXT),
    ("notify.triggers_docs", TEXT),
    ("notify.*", NAME),
    # parts
    ("parts.buy*", BUTTON),
    ("parts.*", NAME),
    # photos
    ("photos.add", BUTTON),
    ("photos.makeCover", BUTTON),
    ("photos.open", BUTTON),
    ("photos.remove", BUTTON),
    ("photos.confirmRemove", DIALOG),
    ("photos.count", STATUS),
    ("photos.*Alt", TEXT),
    ("photos.full", TEXT),
    ("photos.notImage", TEXT),
    ("photos.uploadPartial.*", TEXT),
    ("photos.*", NAME),
    # rule
    ("rule.reset", BUTTON),
    ("rule.monthDay", OPTION),
    ("rule.nth.*", OPTION),
    ("rule.notSimple", TEXT),
    ("rule.*", NAME),
    # season
    ("season.window", NAME),
    ("season.*", BUTTON),
    # settings
    ("settings.due_time_mode_*", OPTION),
    ("settings.shopping_line_style_*", OPTION),
    ("settings.*_none", STATUS),
    ("settings.cost_summary", STATUS),
    ("settings.duetime_o*", STATUS),
    ("settings.retention_*", STATUS),
    ("settings.saved", STATUS),
    ("settings.shopping_o*", STATUS),
    ("settings.shopping_preview_*", STATUS),
    ("settings.skipsnooze_available", STATUS),
    ("settings.state_*", STATUS),
    ("settings.status_*", STATUS),
    ("settings.sync_o*", STATUS),
    ("settings.transfer_summary", STATUS),
    ("settings.adminOnly.*", TEXT),
    ("settings.*", NAME),
    # spend
    ("spend.button", BUTTON),
    ("spend.*.one", STATUS),
    ("spend.*.other", STATUS),
    ("spend.*", NAME),
    # steps
    ("steps.title", NAME),
    ("steps.ask*", DIALOG),
    ("steps.removeConfirm.*", DIALOG),
    ("steps.removeMany.*", DIALOG),
    ("steps.count*", STATUS),
    ("steps.stepN", STATUS),
    ("steps.needsText", TEXT),
    ("steps.too*", TEXT),
    ("steps.*", BUTTON),
    # todo_sync
    ("todo_sync.chip", STATUS),
    ("todo_sync.*", NAME),
    # transfer (import and export)
    ("transfer.count_history", STATUS),
    ("transfer.exported", STATUS),
    ("transfer.unchanged", STATUS),
    ("transfer.working", STATUS),
    ("transfer.exportMissing", TEXT),
    ("transfer.fileTooLarge", TEXT),
    ("transfer.importOk", TEXT),
    ("transfer.importPartial", TEXT),
    ("transfer.notText", TEXT),
    ("transfer.previewOk", TEXT),
    ("transfer.tooLarge", TEXT),
    ("transfer.*", NAME),
)

# The names of strings.json, by the path of the key.
STRINGS_NAMES = ("*.step.*.title", "*.step.*.data.*", "services.*.fields.*.name")


def _flat(tree: dict, prefix: str = "") -> dict[str, str]:
    out: dict[str, str] = {}
    for key, value in tree.items():
        if isinstance(value, dict):
            out.update(_flat(value, f"{prefix}{key}."))
        else:
            out[f"{prefix}{key}"] = value
    return out


def _read(path: str) -> dict:
    # JSON is YAML, but the JSON parser is much faster.
    text = (_COMPONENT / path).read_text(encoding="utf-8")
    return yaml.safe_load(text) if path.endswith(".yaml") else json.loads(text)


def _row(key: str) -> tuple[str, str] | None:
    return next((row for row in KEY_GROUPS if fnmatchcase(key, row[0])), None)


def problems(label: str) -> list[str]:
    """Say why *label* is not the name of a thing. An empty list is a correct name."""
    found = []
    name = _UNIT.sub("", label).strip()
    # A placeholder is not a word of the label, but "Managed by {name}" has a full end.
    words = _WORD.findall(_PLACEHOLDER.sub("", name))
    if len(words) > MAX_WORDS:
        found.append(f"{len(words)} words, and the limit is {MAX_WORDS}")
    if match := _CONDITION.search(name):
        found.append(f'"{match.group()}" is a word of a condition or a question')
    if match := _COMMAND.search(name):
        found.append(f'it starts as a command, with "{match.group(1)}"')
    if match := _OPEN_END.search(name):
        found.append(f'it stops on "{match.group()}"')
    # A full stop after 1 word is an abbreviation: "Upd.".
    if label.endswith(("?", "!")) or (label.endswith(".") and len(words) > 1):
        found.append("it has the punctuation of a sentence")
    return found


def _names(source: str) -> dict[str, str]:
    if source == "services.yaml":
        return {
            f"{service}.{field}": spec["name"]
            for service, body in _read(source).items()
            for field, spec in (body.get("fields") or {}).items()
        }
    if source == "strings.json":
        flat = _flat(_read(source))
        return {
            key: label
            for key, label in flat.items()
            if any(fnmatchcase(key, pattern) for pattern in STRINGS_NAMES)
        }
    return {
        key: label
        for key, label in _read(source).items()
        if (row := _row(key)) and row[1] == NAME
    }


_EN = "frontend/src/locales/en.json"


@pytest.mark.parametrize("source", [_EN, "strings.json", "services.yaml"])
def test_each_name_is_a_short_noun_phrase(source):
    names = _names(source)
    assert len(names) > 50, "the scan must read the names"
    bad = [
        f'{key}: "{label}": {"; ".join(found)}'
        for key, label in names.items()
        if (found := problems(label))
    ]
    assert not bad, (
        "Write a noun phrase of 1 to 3 words that names the item (rule U-07), and put "
        "what it does in the help text:\n" + "\n".join(bad)
    )


def test_each_key_of_the_panel_has_a_kind():
    missing = [key for key in _read(_EN) if _row(key) is None]
    assert not missing, f"Add a row to KEY_GROUPS for: {missing}"


def test_each_row_is_in_use():
    used = {_row(key) for key in _read(_EN)}
    stale = [row for row in KEY_GROUPS if row not in used]
    assert not stale, f"Remove or move these rows of KEY_GROUPS: {stale}"


@pytest.mark.parametrize(
    "label",
    [
        "Reset or run when done",
        "Skip if late",
        "Who",
        "Who did it",
        "Or every",
        "Reorder at",
        "Allow snooze",
        "Show spend",
        "Which entities?",
        "Do you restock",
        "Sync buy reminders to this list",
        "Delete one-offs (days, 0 = never)",
        "Two-way sync.",
    ],
)
def test_the_scan_finds_a_label_that_is_not_a_name(label):
    assert problems(label)


@pytest.mark.parametrize(
    "label",
    [
        "Completion action",
        "Automatic skip",
        "Shopping list",
        "To-do list sync",
        "Parts & wear items",
        "One-off retention (days)",
        "{part}: amount per completion",
        "Store",
        "Work order",
        "Use task name",
    ],
)
def test_the_scan_accepts_a_name(label):
    assert problems(label) == []
