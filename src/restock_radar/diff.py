"""Compares the current offers with those of the previous check. Pure function."""

from collections.abc import Iterable
from collections.abc import Set as AbstractSet
from dataclasses import dataclass

from .models import Offer


@dataclass(frozen=True)
class Changes:
    new: tuple[Offer, ...]
    all_gone: bool  # there were offers last time, now there are none


def compare(previous_ids: AbstractSet[str], current: Iterable[Offer]) -> Changes:
    current = tuple(current)
    return Changes(
        new=tuple(offer for offer in current if offer.id not in previous_ids),
        all_gone=bool(previous_ids) and not current,
    )
