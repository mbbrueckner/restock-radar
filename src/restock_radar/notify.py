"""Delivers messages through Apprise (ntfy, Telegram, Discord, email, ...)."""

import hashlib
import logging
from collections.abc import Sequence
from urllib.parse import urlencode

from apprise import Apprise

from .config import ConfigError
from .models import Message, Priority
from .store import Store

log = logging.getLogger(__name__)

# A ticket alert that is this old would only be misleading.
MAX_AGE_SECONDS = 6 * 60 * 60

_NTFY_PRIORITY = {Priority.LOW: "low", Priority.NORMAL: "default", Priority.URGENT: "max"}


class Notifier:
    def __init__(self, urls: Sequence[str]) -> None:
        # Destinations are stored by fingerprint: the URLs can contain passwords.
        self._urls = {hashlib.sha256(url.encode()).hexdigest()[:16]: url for url in urls}
        for position, url in enumerate(urls, start=1):
            if not Apprise().add(url):
                raise ConfigError(f"notify.urls: entry {position} is not a valid Apprise URL")

    @property
    def destinations(self) -> list[str]:
        return list(self._urls)

    async def send(self, destination: str, message: Message) -> bool:
        url = self._urls[destination]
        body = message.body
        if url.startswith(("ntfy://", "ntfys://")):
            # ntfy opens the link when the notification is tapped.
            extra = {"priority": _NTFY_PRIORITY[message.priority], "click": message.url}
            url += ("&" if "?" in url else "?") + urlencode(extra)
        else:
            body += f"\n{message.url}"
        client = Apprise()
        client.add(url)
        return bool(await client.async_notify(title=message.title, body=body))

    async def deliver_pending(self, store: Store) -> None:
        """Send what is waiting. Failed messages stay queued for the next call."""
        if dropped := store.drop_older_than(MAX_AGE_SECONDS):
            log.warning("Dropped %d message(s) that could not be delivered in time", dropped)
        for entry in store.pending():
            removed_from_config = entry.destination not in self._urls
            if removed_from_config or await self.send(entry.destination, entry.message):
                store.delivered(entry)
            else:
                log.warning("Could not deliver %r, will try again", entry.message.title)
