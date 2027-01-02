"""The text of the uploaded PDF files, for the document search of an AI agent.

A process with limits reads each file 1 time (``pdf_text.py``). The text goes beside the
file, so a delete of the document, the part or the appliance also deletes it. It is not
in the JSON store and not in an export. Nothing is read before the first question.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import logging
import signal
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.requirements import async_process_requirements
from homeassistant.util.hass_dict import HassKey

from . import manuals, pdf_text
from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

#: Home Assistant installs the reader at the first question. It is not in the manifest:
#: a home with no internet access then still loads Home Keeper after an update.
REQUIREMENTS = ["pypdf>=6.0"]
#: How long 1 file can take. The process also has a limit on its CPU time.
READ_TIMEOUT = 120
#: How long a question waits. The reading goes on after that.
ANSWER_TIMEOUT = 25
# A change of the reader raises this number, and each file is read again.
_FORMAT = 1

UNREADABLE = "unreadable"
NO_TEXT = "no_text"
SLOW = "slow"
READING = "reading"
NO_READER = "no_reader"


@dataclass(frozen=True, slots=True)
class StoredFile:
    """An uploaded file of an appliance."""

    asset_id: str
    key: str
    """The document id, or the storage key of a part file."""
    filename: str


@dataclass
class _State:
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    """1 file at a time, so a question does not fill a small computer."""
    running: dict[tuple[StoredFile, tuple[int, ...]], asyncio.Task[dict[str, Any]]] = (
        field(default_factory=dict)
    )
    """The readings that go on now. The stamp is in the key, so a question about a new
    file does not get the text of the old one."""


_STATE: HassKey[_State] = HassKey(f"{DOMAIN}_document_text")


def _stamp(path: Path) -> list[int]:
    """What changes when a new file takes the place of the old one."""
    info = path.stat()
    return [_FORMAT, info.st_size, info.st_mtime_ns]


def _stamps(hass: HomeAssistant, files: list[StoredFile]) -> list[tuple[int, ...]]:
    """The stamp of each file. Empty for a file that is not there. Blocking."""

    def stamp(file: StoredFile) -> tuple[int, ...]:
        try:
            path = manuals.stored_path(hass, file.asset_id, file.key, file.filename)
            return tuple(_stamp(path))
        except (OSError, ValueError):
            return ()

    return [stamp(file) for file in files]


def _load(hass: HomeAssistant, file: StoredFile) -> tuple[Path, dict[str, Any] | None]:
    """The path of the file, and its text if it was read before. Blocking."""
    path = manuals.stored_path(hass, file.asset_id, file.key, file.filename)
    try:
        saved = json.loads(
            manuals.text_path(hass, file.asset_id, file.key).read_text("utf-8")
        )
        if saved["stamp"] == _stamp(path):
            result: dict[str, Any] = saved["text"]
            return path, result
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return path, None


def _save(
    hass: HomeAssistant, file: StoredFile, stamp: list[int], text: dict[str, Any]
) -> None:
    """Keep *text* beside the file, unless the file is gone. Blocking.

    *stamp* is from before the reading, so :func:`_load` does not use the text of an old
    file for a new one.
    """
    path = manuals.stored_path(hass, file.asset_id, file.key, file.filename)
    target = manuals.text_path(hass, file.asset_id, file.key)
    try:
        target.write_text(json.dumps({"stamp": stamp, "text": text}), "utf-8")
        # A delete removes the file first and then the text, so check again.
        if not path.exists():
            target.unlink(missing_ok=True)
    except OSError as err:
        _LOGGER.debug("The text of a document was not saved: %s", err)


def _library() -> str:
    """The folder that has pypdf. Home Assistant can keep it outside site-packages."""
    spec = importlib.util.find_spec("pypdf")
    if spec is None or spec.origin is None:
        raise OSError("pypdf is not installed")
    return str(Path(spec.origin).parent.parent)


async def _run_reader(path: Path, library: str) -> dict[str, Any]:
    """Read *path* in a process of its own."""
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-I",
        pdf_text.__file__,
        str(path),
        library,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        async with asyncio.timeout(READ_TIMEOUT):
            output, _ = await process.communicate()
    except TimeoutError:
        return {"error": SLOW}
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
    try:
        result: dict[str, Any] = json.loads(output)
    except ValueError:
        # The limit on CPU time is a fact about the file. Another stop is not: when the
        # computer has no memory left, the system stops this process first.
        too_large = process.returncode == -signal.SIGXCPU
        if not too_large:
            _LOGGER.warning(
                "The reader of PDF files stopped with code %s", process.returncode
            )
        return {"error": UNREADABLE if too_large else SLOW}
    if refused := result.pop("refused_limits", None):
        _LOGGER.debug("The system refused limits of the PDF reader: %s", refused)
    if "pages" in result and not any(page.strip() for page in result["pages"]):
        return {"error": NO_TEXT}
    return result


async def _read(hass: HomeAssistant, file: StoredFile) -> dict[str, Any]:
    """The saved text of *file*, or its text from a new reading."""
    async with _state(hass).lock:
        try:
            path, saved = await hass.async_add_executor_job(_load, hass, file)
            if saved is not None:
                return saved
            try:
                await async_process_requirements(hass, DOMAIN, REQUIREMENTS, False)
            except HomeAssistantError as err:
                _LOGGER.warning("Home Keeper cannot read PDF files: %s", err)
                return {"error": NO_READER}
            stamp = await hass.async_add_executor_job(_stamp, path)
            try:
                library = await hass.async_add_executor_job(_library)
                text = await _run_reader(path, library)
            except OSError as err:
                # The computer could not start the reader. The file can be good.
                _LOGGER.debug("The reader of PDF files did not start: %s", err)
                return {"error": SLOW}
        except (OSError, ValueError) as err:
            # 1 bad file must not hide the text of the others.
            _LOGGER.debug("A document was not read: %s", err)
            return {"error": UNREADABLE}
        # Keep only what is true about the file. Else the next question tries again.
        if text.get("error") in (None, UNREADABLE, NO_TEXT):
            await hass.async_add_executor_job(_save, hass, file, stamp, text)
        return text


def _state(hass: HomeAssistant) -> _State:
    return hass.data.setdefault(_STATE, _State())


async def async_read_files(
    hass: HomeAssistant, files: list[StoredFile]
) -> dict[StoredFile, dict[str, Any]]:
    """The text of each file: ``pages`` and ``total_pages``, or an ``error``.

    A file that is not ready after :data:`ANSWER_TIMEOUT` gives ``reading``. Its text
    is then there for a later question.
    """
    if not files:
        return {}
    running = _state(hass).running
    stamps = await hass.async_add_executor_job(_stamps, hass, files)
    tasks = {
        file: running.get((file, stamp)) or _start(hass, file, stamp)
        for file, stamp in zip(files, stamps, strict=True)
    }
    await asyncio.wait(tasks.values(), timeout=ANSWER_TIMEOUT)
    return {
        file: task.result() if task.done() else {"error": READING}
        for file, task in tasks.items()
    }


def _start(
    hass: HomeAssistant, file: StoredFile, stamp: tuple[int, ...]
) -> asyncio.Task[dict[str, Any]]:
    """Read *file* in a task that goes on if the question ends before it."""
    running = _state(hass).running
    task = hass.async_create_background_task(
        _read(hass, file), f"{DOMAIN}_read_document", eager_start=False
    )
    running[(file, stamp)] = task

    def forget(_task: asyncio.Task[dict[str, Any]]) -> None:
        running.pop((file, stamp), None)

    task.add_done_callback(forget)
    return task
