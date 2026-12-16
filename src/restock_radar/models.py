"""Plain data types shared by every module. No I/O in here."""

import re
from dataclasses import dataclass
from decimal import Decimal
from enum import IntEnum
from typing import Self
from urllib.parse import urlsplit

_HOSTS = {"eventim.de", "www.eventim.de", "fansale.de", "www.fansale.de"}
_EVENT_PATH = re.compile(r"^/event/(?P<slug>(?:[^/]*-)?(?P<id>\d+))/?$")


@dataclass(frozen=True)
class EventRef:
    """One event. Eventim and fanSALE use the same slug and id, so one link covers both."""

    id: str
    slug: str

    @classmethod
    def from_url(cls, url: str) -> Self:
        parts = urlsplit(url.strip())
        match = _EVENT_PATH.match(parts.path)
        if parts.scheme != "https" or parts.hostname not in _HOSTS or not match:
            raise ValueError(
                "expected a link to a single event, like "
                "https://www.eventim.de/event/some-concert-12345678/"
            )
        return cls(id=match["id"], slug=match["slug"])


@dataclass(frozen=True)
class Offer:
    """Something that can be bought right now."""

    id: str
    category: str
    quantity: int | None = None  # tickets in this one offer, None if the shop does not say
    unit_price: Decimal | None = None  # price per ticket
    price_is_minimum: bool = False  # True: unit_price is the cheapest of several


@dataclass(frozen=True)
class Snapshot:
    """Everything a source saw in one check, before any filtering."""

    offers: tuple[Offer, ...]
    categories: tuple[str, ...]  # may include sold-out categories


class Priority(IntEnum):
    LOW = 2
    NORMAL = 3
    URGENT = 5


@dataclass(frozen=True)
class Message:
    title: str
    body: str
    url: str
    priority: Priority = Priority.NORMAL
