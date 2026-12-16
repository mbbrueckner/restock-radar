"""Eventim, the first sale. Reads the price category list from the event page."""

import re
from decimal import Decimal
from typing import TypedDict

from playwright.async_api import TimeoutError as PlaywrightTimeout

from ..browser import Browser, check_not_refused, open_page
from ..errors import Unreadable
from ..models import EventRef, Offer, Snapshot

_CATEGORY = 'form[data-qa^="pc-list-number-"]'
_LIST_TIMEOUT_MS = 15_000
# The "not available" hints can appear after the list itself. Reading too early
# would make a sold-out category look available.
_SETTLE_MS = 3_000

_READ_CATEGORIES = """
forms => forms.map(form => {
  const texts = qa => [...form.querySelectorAll(`[data-qa="${qa}"]`)]
    .map(element => element.textContent.replace(/\\s+/g, ' ').trim());
  return {
    title: (form.querySelector('.pc-list-title')?.textContent ?? '').replace(/\\s+/g, ' ').trim(),
    ticket_types: texts('tickettype').length,
    unavailable: texts('ticket-type-availability-hint').length,
    prices: texts('tickettypeItem-price'),
  };
})
"""

_GERMAN_PRICE = re.compile(r"(\d[\d.]*),(\d{2})")


class RawCategory(TypedDict):
    title: str
    ticket_types: int
    unavailable: int
    prices: list[str]


class Eventim:
    label = "Eventim"
    lists_sold_out = True
    announce_gone = True

    def event_url(self, event: EventRef) -> str:
        return f"https://www.eventim.de/event/{event.slug}/"

    async def fetch(self, event: EventRef, browser: Browser) -> Snapshot:
        async with browser.page() as page:
            await open_page(page, self.event_url(event), "the Eventim page")
            try:
                await page.wait_for_selector(_CATEGORY, state="attached", timeout=_LIST_TIMEOUT_MS)
            except PlaywrightTimeout:
                await check_not_refused(page, "the Eventim page")
                raise Unreadable(
                    "no price categories on the Eventim page (queue, captcha or redesign?)"
                ) from None
            await page.wait_for_timeout(_SETTLE_MS)
            return parse(await page.eval_on_selector_all(_CATEGORY, _READ_CATEGORIES))


def parse(categories: list[RawCategory]) -> Snapshot:
    """A category is available when at least one ticket type has no "unavailable" hint."""
    if any(not category["title"] for category in categories):
        raise Unreadable("an Eventim price category has no title (redesign?)")
    return Snapshot(
        offers=tuple(
            Offer(
                id=category["title"].casefold(),
                category=category["title"],
                unit_price=min(map(parse_price, category["prices"]), default=None, key=_none_last),
                price_is_minimum=len(category["prices"]) > 1,
            )
            for category in categories
            if category["ticket_types"] > category["unavailable"]
        ),
        categories=tuple(category["title"] for category in categories),
    )


def parse_price(text: str) -> Decimal | None:
    """Read a German price such as "€ 1.085,50"."""
    match = _GERMAN_PRICE.search(text)
    return Decimal(f"{match[1].replace('.', '')}.{match[2]}") if match else None


def _none_last(price: Decimal | None) -> tuple[bool, Decimal]:
    return (price is None, price or Decimal(0))
