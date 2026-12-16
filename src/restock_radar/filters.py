"""Decides which offers a watch is interested in. Pure functions."""

from collections.abc import Iterable

from .config import Watch
from .models import Offer


def category_matches(watch: Watch, category: str) -> bool:
    return watch.category is None or watch.category.casefold() in category.casefold()


def matches(watch: Watch, offer: Offer) -> bool:
    """Unknown quantities and prices pass: a needless alert beats a missed ticket."""
    if not category_matches(watch, offer.category):
        return False
    if offer.quantity is not None:
        if offer.quantity < watch.min_tickets:
            return False
        if watch.max_tickets is not None and offer.quantity > watch.max_tickets:
            return False
    limit = watch.max_price_per_ticket
    return limit is None or offer.unit_price is None or offer.unit_price <= limit


def select(watch: Watch, offers: Iterable[Offer]) -> list[Offer]:
    return [offer for offer in offers if matches(watch, offer)]
