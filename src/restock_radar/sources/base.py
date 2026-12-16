"""What a ticket shop has to provide.

To add a shop, write a module with a class that satisfies `Source` and register it
in `sources/__init__.py`. A source only fetches and parses: it knows nothing about
watches, stored state or notifications. When a check fails it raises a `SourceError`.
"""

from typing import Protocol

from ..browser import Browser
from ..models import EventRef, Snapshot


class Source(Protocol):
    label: str  # shown to users
    lists_sold_out: bool  # True: Snapshot.categories includes sold-out categories
    announce_gone: bool  # True: tell the user when every matching offer is gone

    def event_url(self, event: EventRef) -> str: ...

    async def fetch(self, event: EventRef, browser: Browser) -> Snapshot: ...
