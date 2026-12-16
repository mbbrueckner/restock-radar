"""The wording of every push message, in one place."""

from collections.abc import Sequence
from decimal import Decimal

from .models import Message, Offer, Priority

_MAX_LINES = 10


def describe(offer: Offer) -> str:
    text = offer.category if offer.quantity is None else f"{offer.quantity}x {offer.category}"
    if offer.unit_price is None:
        return text
    prefix = "from " if offer.price_is_minimum else ""
    return f"{text}, {prefix}{_euro(offer.unit_price)} per ticket"


def offers_found(watch: str, shop: str, offers: Sequence[Offer], url: str) -> Message:
    ordered = sorted(offers, key=lambda o: (o.unit_price is None, o.unit_price or Decimal(0)))
    lines = [describe(offer) for offer in ordered[:_MAX_LINES]]
    if len(ordered) > _MAX_LINES:
        lines.append(f"and {len(ordered) - _MAX_LINES} more")
    return Message(f"Tickets on {shop}: {watch}", "\n".join(lines), url, Priority.URGENT)


def all_gone(watch: str, shop: str, url: str) -> Message:
    return Message(f"Gone on {shop}: {watch}", "No matching tickets left.", url, Priority.LOW)


def check_failing(
    shop: str, reason: str, pause_seconds: float, url: str, *, reminder: bool
) -> Message:
    pause = f" Next try in {pause_seconds / 60:.0f} minutes." if pause_seconds else ""
    body = f"Availability is unknown: {reason}.{pause}"
    return Message(f"{'Still cannot' if reminder else 'Cannot'} check {shop}", body, url)


def browser_unavailable(reason: str, url: str) -> Message:
    body = f"No events are being checked. {reason.splitlines()[0]}"
    return Message("Restock Radar has stopped", body, url)


def unknown_category(watch: str, wanted: str, available: Sequence[str], url: str) -> Message:
    body = f'No category contains "{wanted}". The event has: {", ".join(available)}'
    return Message(f"Check your category: {watch}", body, url)


def test() -> Message:
    return Message("Restock Radar test", "Messages arrive here.", "https://www.eventim.de/")


def _euro(amount: Decimal) -> str:
    return f"€{amount:.2f}"
