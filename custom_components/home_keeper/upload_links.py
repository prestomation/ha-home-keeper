"""The open upload links: 1 link stores 1 document or 1 part file.

``home_keeper.sign_document_upload_url`` opens a link, and a ``PUT`` to
``manuals.HomeKeeperUploadLinkView`` uses it with no login. Home Assistant checks a
signed URL only on ``GET`` and ``HEAD``, so a link that writes needs this token.

The links are in memory only. A restart closes them all. The dict holds the hash of
each token and not the token, so no log, dump or diagnostics file of this state can
show a link that works.

Pure: no Home Assistant import, and the caller passes ``now`` in seconds of a clock
that only goes forward (``time.monotonic``).
"""

from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass

#: How long a link stays open.
LINK_LIFETIME_S = 10 * 60
#: How many links can be open at the same time.
MAX_OPEN_LINKS = 10
_TOKEN_BYTES = 32


class TooManyLinksError(Exception):
    """:data:`MAX_OPEN_LINKS` links are open."""


@dataclass(frozen=True, slots=True)
class UploadTarget:
    """What 1 link can store, and who asked for it."""

    asset_id: str
    #: The part that gets the file, or None for a document of the appliance.
    part_id: str | None
    filename: str
    #: The SHA-256 of the file in lower-case hex, or None for any content.
    sha256: str | None
    #: The admin who opened the link, or None for an automation.
    user_id: str | None
    #: The context of the service call, so the store event names its origin.
    context_id: str | None


class UploadLinks:
    """The links that are open now."""

    def __init__(self) -> None:
        self._open: dict[str, tuple[float, UploadTarget]] = {}

    def open(self, target: UploadTarget, now: float) -> str:
        """Open a link to *target* and return its token.

        Raises :class:`TooManyLinksError` at the limit. An expired link does not count.
        """
        self._open = {key: link for key, link in self._open.items() if now < link[0]}
        if len(self._open) >= MAX_OPEN_LINKS:
            raise TooManyLinksError
        token = secrets.token_urlsafe(_TOKEN_BYTES)
        self._open[_key(token)] = (now + LINK_LIFETIME_S, target)
        return token

    def take(self, token: str, now: float) -> UploadTarget | None:
        """Close the link of *token* and return its target.

        Returns None for a token that is used, expired or wrong. The link closes
        before the caller reads the body, so 2 requests can never use 1 link.
        """
        expires, target = self._open.pop(_key(token), (now, None))
        return target if now < expires else None


def _key(token: str) -> str:
    # A query string can hold text that is not valid UTF-8, hence "replace".
    return hashlib.sha256(token.encode("utf-8", "replace")).hexdigest()
