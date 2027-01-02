"""The name of a UI item is a short noun phrase (rule U-07 of the shared style guide).

A label such as "Reset or run when done" is a sentence part, not the name of a thing.
This scan finds such a label when it is added, before a person reviews the screen.

* ``locales/en.json``: ``KEY_GROUPS`` says which keys are names. A key that fits no row
  fails, so a new group of keys gets a row.
* ``strings.json`` and ``services.yaml``: each form field and service field is a name.
* ``card-editor-text.json``: each field of the card editor is a name.

The fields of 1 form have different names in each language. The forms of the panel have
the same test in ``frontend/test/form-field-names.test.js``. The user docs do not use a
name that the screen no longer shows.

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

_REPO = Path(__file__).resolve().parents[2]
_COMPONENT = _REPO / "custom_components" / "home_keeper"
_EN = "frontend/src/locales/en.json"
_CARD = "frontend/src/card-editor-text.json"
_SOURCES = (_EN, _CARD, "strings.json", "services.yaml")

MAX_WORDS = 3

# A word of a condition or a question, in any position.
_CONDITION = re.compile(
    r"\b(when|whenever|if|unless|until|whether|or|who|what|which"
    r"|where|why|how|do you)\b",
    re.IGNORECASE,
)
# A name that stops on one of these words is the start of a sentence: "Reorder at".
_OPEN_END = re.compile(
    r"\b(as|at|by|every|for|from|in|of|on|only|to|with)$", re.IGNORECASE
)
# A name that starts with one of these words is the end of a sentence: "On completion".
_OPEN_START = re.compile(r"^(at|by|during|for|from|in|on|only|with)\b", re.IGNORECASE)
# A name that starts with one of these verbs is a command: "Allow snooze". These are not
# commands: a verb that says which button or time it is ("Skip button", "Start month").
_COMMAND = re.compile(
    r"^(?:auto-)?(?!start (?:date|day|month|time)$)"
    r"(add|allow|also|attach|clear|confirm|create|delete|enable|exclude|filter|hide"
    r"|include|keep|limit|notify|read|remove|require|reset|rotate|save|send|set|show"
    r"|skip|start|sync|track|treat|turn)(?! (?:button|time|timestamp)$) ",
    re.IGNORECASE,
)
# 1 word that is only a verb or an adjective does not say what the item is: "Include".
_BARE = re.compile(
    r"^(add|allow|clear|due|enable|exclude|hide|include|keep|notify|remove|require"
    r"|seasonal|send|show)$",
    re.IGNORECASE,
)
# A verb inside the label: "Last completed", "Used per completion".
_VERB = re.compile(
    r"(?<=\w )(completed|replaced)\b|\b(takes|used) per\b", re.IGNORECASE
)
# A word that only a developer knows, or a sign in place of a word.
_JARGON = re.compile(r"\b(backstop|retention|windows?)\b|#", re.IGNORECASE)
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
    ("chip.note", NAME),
    # All groups: a suffix that says what the text is
    ("*.label", NAME),
    ("*.showAll", BUTTON),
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
    ("history.usage*", NAME),
    ("history.*", STATUS),
    ("part.*", STATUS),
    ("profile.*", STATUS),
    ("recurrence.*", STATUS),
    ("sensor.*", STATUS),
    ("upcoming.*", STATUS),
    ("appliance.*", TEXT),
    ("appliances.*", TEXT),
    ("card.showMore", BUTTON),
    ("card.*", TEXT),
    ("doc.*", TEXT),
    ("done.*", TEXT),
    ("duplicate.*", TEXT),
    ("error.*", TEXT),
    ("help.*", TEXT),
    ("hint.*", TEXT),
    ("managed.*", TEXT),
    ("panelTab.*", TEXT),
    ("tasks.presets.title", NAME),
    ("tasks.presets.dialogTitle", DIALOG),
    ("tasks.presets.add.*", BUTTON),
    ("tasks.presets.notNow", BUTTON),
    ("tasks.presets.seeAll", BUTTON),
    ("tasks.presets.setUp", BUTTON),
    ("tasks.intro.dismiss", BUTTON),
    ("tasks.*", TEXT),
    ("toast.*", TEXT),
    ("undo.*", TEXT),
    # companions
    ("companions.chip.*", STATUS),
    ("companions.option.*", OPTION),
    ("companions.discover", TEXT),
    ("companions.showTab", BUTTON),
    ("companions.connected", NAME),
    ("companions.suggested", NAME),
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
    ("parts.status.*", STATUS),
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
    ("transfer.bundle*", STATUS),
    ("transfer.exportMissing", TEXT),
    ("transfer.fileTooLarge", TEXT),
    ("transfer.importOk", TEXT),
    ("transfer.importPartial", TEXT),
    ("transfer.notText", TEXT),
    ("transfer.previewOk", TEXT),
    ("transfer.tooLarge", TEXT),
    ("transfer.*", NAME),
)

# The names of strings.json, by the path of the key. A repair issue is a dialog.
STRINGS_NAMES = (
    "config.step.*.title",
    "config.step.*.data.*",
    "options.step.*.title",
    "options.step.*.data.*",
    "services.*.fields.*.name",
)

# Names that the screen had before. The scan finds each one, and the user docs do not
# use them.
OLD_NAMES = (
    "Add a document",
    "Allow due today",
    "Allow skip",
    "Allow snooze",
    "Also come due on a schedule",
    "Also print a label for each task of these appliances ({n} task)",
    "Also print a label for each task of these appliances ({n} tasks)",
    "Appliance name or ID",
    "Appliance name or ID (deprecated)",
    "Appliances in the list",
    "Appliances or parts",
    "Attach to device",
    "Auto-clear when the condition recovers",
    "Auto-create buy task",
    "Backstop unit",
    "Clear when back to normal",
    "Combine with",
    "Completed at",
    "Confirm before completing",
    "Count uses as",
    "Delete completed one-offs after (days, 0 = never)",
    "Document name or ID",
    "Due",
    "Enable task entities on device pages",
    "Every",
    "Exclude areas",
    "Exclude companions",
    "Exclude devices",
    "Exclude labels",
    "Exclude shopping",
    "Filter by profile (saved filter)",
    "Filter parts",
    "For your devices",
    "Group by",
    "Hide card when empty",
    "Hide integration-managed tasks",
    "Include",
    "Include disabled tasks",
    "Include settings",
    "Include use tasks",
    "Keys of your {integration} entities",
    "Last completed",
    "Last completed (optional)",
    "Last replaced (optional, seeds the schedule)",
    "Limit to areas",
    "Limit to devices",
    "Limit to labels",
    "Limit to recurrence types",
    "Line text on the list",
    "Link in the code",
    "Links to show on card",
    "Max tasks shown (0 = unlimited)",
    "Monthly on",
    "New completed at",
    "New date and time",
    "On completion",
    "On these days",
    "One-off retention (days)",
    "Only in these areas",
    "Only these devices",
    "Only with these labels",
    "Or every",
    "Part #",
    "Part name or ID",
    "Part name or ID (deprecated)",
    "Presets for your home",
    "Preview only",
    "Read from a file",
    "Reorder at",
    "Replace every",
    "Require a tag scan to complete",
    "Require tag scan",
    "Rotate the label 90°",
    "Save to a file",
    "Seasonal",
    "Send to",
    "Send when due soon",
    "Send when overdue",
    "Set due time",
    "Shopping list line text",
    "Show",
    "Show add button",
    "Show area / device",
    "Show completion count",
    "Show labels",
    "Show notes",
    "Show schedule",
    "Show spend above the task list",
    "Show spend in the panel",
    "Show tasks due within (days, 0 = no limit)",
    "Skip if late",
    "Skip used labels",
    "Snooze until",
    "Snooze, skip and due today",
    "Sort by",
    "Spend windows (days)",
    "Start a group closed above (tasks, 0 = off)",
    "Start groups closed",
    "Start these groups closed",
    "State to watch for",
    "Step text or ID",
    "Subdevice of (parent appliance)",
    "Sync buy reminders to this list",
    "Sync problem sensors",
    "Sync problem sensors as tasks",
    "Sync to a to-do list",
    "Target (units past baseline)",
    "Task name or ID",
    "Tasks in the list",
    "Text on the label",
    "The sensors stay when this is off.",
    "Track as a sensor (for automations)",
    "Treat removed items as completed",
    "Two-way sync (check off to complete)",
    "Until",
    "Used per completion",
    "Vendor / where to rebuy",
    "What this creates",
    "When due",
    "When nothing matches",
    "When tasks are due",
    "Which entities?",
    "Who",
    "Who did it",
    "{part}: takes per completion",
)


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
    if match := _OPEN_START.search(name):
        found.append(f'it starts as a sentence part, with "{match.group()}"')
    if match := _OPEN_END.search(name):
        found.append(f'it stops on "{match.group()}"')
    if _BARE.search(name):
        found.append("it is only a verb or an adjective")
    if match := _VERB.search(name):
        found.append(f'"{match.group()}" is the verb of a sentence')
    if match := _JARGON.search(name):
        found.append(f'"{match.group()}" is not a word for a user')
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
    if source == _CARD:
        return _read(source)["names"]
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


@pytest.mark.parametrize("source", _SOURCES)
def test_each_name_is_a_short_noun_phrase(source):
    names = _names(source)
    assert len(names) > 20, "the scan must read the names"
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
    "label", [*OLD_NAMES, "Who", "Which entities?", "Two-way sync."]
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
        "One-off cleanup (days)",
        "{part}: amount per completion",
        "Store",
        "Work order",
        "Use task name",
        "Skip button",
        "Skip time",
        "Start month",
        "All groups closed",
    ],
)
def test_the_scan_accepts_a_name(label):
    assert problems(label) == []


def _docs_text(path: Path) -> str:
    """The text of *path* on 1 line, because a name can wrap.

    A heading below the title and each part of a path such as "Settings → Due time" get
    the marks of a name.
    """
    text = path.read_text(encoding="utf-8")
    text = re.sub(r"^##+ (.*)$", r"*\1*", text, flags=re.MULTILINE)
    return re.sub(r"\s+", " ", re.sub(r"\s*→\s*", "*→*", text))


def test_the_user_docs_use_the_names_of_the_screen():
    # A short name such as "Show" is also a usual word, so only a name of 2 or more
    # words counts. The docs write a name in bold, in italics or in quotes.
    names = sorted({re.sub(r" \(.*", "", name) for name in OLD_NAMES})
    shown = {label.lower() for source in _SOURCES for label in _names(source).values()}
    marked = re.compile(
        r'(?:\*|["\u201c])('
        + "|".join(
            re.escape(name)
            for name in names
            if " " in name and name.lower() not in shown
        )
        + r')(?:\*|["\u201d])',
        re.IGNORECASE,
    )
    docs = [
        _REPO / "README.md",
        _REPO / "website" / "docs" / "intro.md",
        *sorted((_REPO / "docs").rglob("*.md")),
    ]
    found = [
        f"{path.relative_to(_REPO)}: {match.group(1)}"
        for path in docs
        for match in marked.finditer(_docs_text(path))
    ]
    assert not found, "Use the name on the screen (rule U-08):\n" + "\n".join(found)


def _same_names(names: dict[str, str]) -> list[list[str]]:
    by_name: dict[str, list[str]] = {}
    for field, label in names.items():
        by_name.setdefault(label.casefold(), []).append(field)
    return [fields for fields in by_name.values() if len(fields) > 1]


@pytest.mark.parametrize(
    "locale", sorted(path.stem for path in (_COMPONENT / "translations").glob("*.json"))
)
def test_the_fields_of_a_service_or_a_step_have_different_names(locale):
    tree = _read(f"translations/{locale}.json")
    forms = {
        f"services.{service}": {
            field: spec["name"]
            for field, spec in body.get("fields", {}).items()
            if "name" in spec
        }
        for service, body in tree.get("services", {}).items()
    }
    for flow in ("config", "options"):
        for step, body in tree.get(flow, {}).get("step", {}).items():
            forms[f"{flow}.{step}"] = body.get("data", {})
    same = {
        form: fields for form, names in forms.items() if (fields := _same_names(names))
    }
    assert not same, f"Give each field its own name: {same}"


def test_the_fields_of_the_card_editor_have_different_names():
    assert not _same_names(_names(_CARD))


def test_each_help_text_of_the_card_editor_has_a_field():
    text = _read(_CARD)
    assert set(text["help"]) <= set(text["names"])
