"""Pytest configuration for Home Keeper unit tests.

The recurrence engine and task model are pure Python (they import nothing from
Home Assistant), so we load them in isolation here under a synthetic ``hk``
package. This lets the high-value core tests run without the full HA test harness
while still pointing coverage at the real source files in
``custom_components/home_keeper``.

The modules are *executed* under their real dotted name
(``custom_components.home_keeper.<mod>``) with stub parent packages, so the
package ``__init__.py`` — which does import Home Assistant — never runs.
``hk.<mod>`` and the flat ``hk_<mod>`` aliases then point at those same module
objects, which is what the tests import. Executing under the real name matters
for mutation testing: mutmut derives a mutant's key from the file path and
matches it against the function's ``__module__``, so a module executed as
``hk.recurrence`` would leave every mutant looking untested (see
``ci/test-mutation-python.sh``).

Nothing in the suite imports the real ``custom_components.home_keeper`` package
in-process — ``tests/integration`` and ``tests/upgrade`` drive a Docker Home
Assistant over REST/WS — so the stub parents shadow nothing.
"""

from __future__ import annotations

import importlib.util
import sys
import types
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
_CUSTOM_COMPONENTS_DIR = _ROOT / "custom_components"
_COMPONENT_DIR = _CUSTOM_COMPONENTS_DIR / "home_keeper"

_PKG = "custom_components.home_keeper"
_PURE_MODULES = (
    "const",
    "backend_i18n",
    # Why a task is due. Imports only ``const``, and ``recurrence`` imports it.
    "due_cause",
    # The values that a completion replaced. Imports nothing.
    "undo_chain",
    "recurrence",
    "schedule_edit",
    # The arm and dormant gates of a task. Imports only ``const``.
    "lifecycle",
    "models",
    "assets",
    # The rules of the AI agent tools. Imports ``assets``, ``const``, ``recurrence``.
    "agent_tools",
    # The search in the text of documents. Imports only ``agent_tools``.
    "document_search",
    "documents",
    # Imports ``documents`` and ``models``, so it comes after both.
    "task_photos",
    # Pure but for Pillow, which requirements-test.txt names. Not on the mutation
    # allowlist: the thumbnail is Pillow's work, not a rule of ours.
    "photo_thumbs",
    "events",
    # The context of the caller (#467). Imports Home Assistant only for type checking.
    "caller",
    "transitions",
    # The deprecated input forms and their 1 warning per run (#493). Stdlib only.
    "deprecations",
    "reconcile",
    # ``todo_items`` holds the item-matching helpers both to-do syncs share, so it
    # comes before the two planners that import it (``shopping``/``todo_list``): a
    # module first pulled in by a sibling and then re-executed here would leave two
    # copies of it loaded, one of them nobody's tests can reach.
    "todo_items",
    "shopping",
    # The checklist of steps in a task. Stdlib only. ``problem_tasks`` and ``transfer``
    # import it.
    "steps",
    "problem_tasks",
    "sensor_tasks",
    "appliance_report",
    "companions_catalog",
    # The companion panel tab contract. It imports only ``const`` at run time.
    "panel_tabs",
    "profiles",
    # ``task_counts`` imports ``profiles`` and ``recurrence``, so it comes after both:
    # a module first pulled in by a sibling and then re-executed here would leave two
    # copies loaded, one of them nobody's tests can reach.
    "task_counts",
    "notifications",
    "tags",
    # The repeat guard of the tag and notification listeners. Stdlib only.
    "repeats",
    "card_resource",
    "resolve",
    # ``transfer`` (the import/export document) imports ``models``, ``assets``,
    # ``recurrence`` and ``resolve``, so it must come after all four — a module first
    # pulled in by a sibling and then re-executed here would leave two copies loaded.
    "transfer",
    # ``transfer_bundle`` (the zip file, the files and the settings of a bundle)
    # imports ``transfer``, ``documents`` and ``task_photos``, so it comes after them.
    "transfer_bundle",
    # ``device_compat`` imports Home Assistant only under ``TYPE_CHECKING``, so the
    # two device-registry shapes it reconciles are testable here with plain fakes.
    "device_compat",
    # Keep ``todo_list`` after the siblings it imports (shopping/profiles/
    # reconcile/transitions) and before ``options``, which imports *it*: a module
    # first pulled in by a sibling and then re-executed here would leave two
    # copies of it loaded, one of them nobody's tests can reach.
    "todo_list",
    # ``options`` imports Home Assistant only under ``TYPE_CHECKING``, so the merge
    # and normalization rules every write path shares are testable here. Keep it
    # after the siblings it does ``from . import`` (notifications/profiles/shopping).
    "options",
    # Declarative companions: the spec-shape module (``declarative_companions``)
    # and its shipped presets (``declarative_presets``) are pure — the HA-bound
    # reconciler (``declarative_companion_sync``) is not and lives outside this
    # allowlist. Load ``declarative_companions`` after ``models`` since it does
    # ``from . import models``.
    "declarative_companions",
    # The integration presets' data: the catalog and the task names. Pure data, and
    # ``declarative_presets`` imports both, so they come before it.
    "declarative_preset_text",
    "declarative_presets_catalog",
    "declarative_presets",
    # ``preset_registry`` holds the presets that companions register. It imports
    # ``declarative_presets`` and ``declarative_companions``, so it comes after both.
    "preset_registry",
    # ``task_entities`` names the per-task device-page entities. It imports
    # ``declarative_companions`` and ``notifications``, so it comes after both.
    "task_entities",
    # ``trigger_targets`` decides what a trigger target means for an event. It
    # imports only ``const``.
    "trigger_targets",
    # ``api_surface`` is the index of every integrator-facing surface. Pure like the
    # rest, and last because it does ``from . import options``.
    "api_surface",
)


def _stub_package(name: str, path: Path) -> None:
    """Register an empty package for ``name`` so relative imports resolve.

    Real ``custom_components.home_keeper`` would execute an ``__init__.py`` full
    of Home Assistant imports; the stub gives the pure modules a parent to hang
    ``from .const import ...`` off without it.
    """
    if name in sys.modules:
        return
    pkg = types.ModuleType(name)
    pkg.__path__ = [str(path)]  # type: ignore[attr-defined]
    sys.modules[name] = pkg


def _load_pure_modules() -> None:
    """Load the pure core as ``hk`` / ``hk_*`` aliases (no HA imports)."""
    if "hk" in sys.modules:
        return
    _stub_package("custom_components", _CUSTOM_COMPONENTS_DIR)
    _stub_package(_PKG, _COMPONENT_DIR)
    for name in _PURE_MODULES:
        spec = importlib.util.spec_from_file_location(
            f"{_PKG}.{name}", str(_COMPONENT_DIR / f"{name}.py")
        )
        assert spec and spec.loader
        module = importlib.util.module_from_spec(spec)
        sys.modules[f"{_PKG}.{name}"] = module
        spec.loader.exec_module(module)
    # ``hk.<mod>`` and the flat ``hk_<mod>`` names the tests use are aliases of
    # the very same module objects, so only one copy of the pure core is loaded.
    #
    # ``hk`` stays a *distinct* package object rather than another alias of
    # ``custom_components.home_keeper``. Python resolves ``from . import x``
    # through the parent's ``__name__``, so aliasing the two would make a module
    # loaded as ``hk.coordinator`` (which test_coordinator_purge.py and
    # test_calendar.py do, against fake ``hk.*`` siblings) reach for
    # ``custom_components.home_keeper.companions`` and drag in the real
    # HA-importing module instead of the fake.
    _stub_package("hk", _COMPONENT_DIR)
    for name in _PURE_MODULES:
        module = sys.modules[f"{_PKG}.{name}"]
        sys.modules[f"hk.{name}"] = module
        sys.modules[f"hk_{name}"] = module


_load_pure_modules()
