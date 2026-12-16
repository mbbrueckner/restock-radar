"""fanSALE, the resale platform.

Opens the public event page and reads the list of offers that the page itself
loads in the background.
"""

import json
from decimal import Decimal
from typing import Any

from playwright.async_api import Response
from playwright.async_api import TimeoutError as PlaywrightTimeout

from ..browser import Browser, check_not_refused, check_status, open_page
from ..errors import Unreadable
from ..models import EventRef, Offer, Snapshot

_OFFERS_TIMEOUT_MS = 60_000  # includes loading the page


class Fansale:
    label = "fanSALE"
    lists_sold_out = False
    announce_gone = False  # resale offers come and go all the time

    def event_url(self, event: EventRef) -> str:
        return f"https://www.fansale.de/event/{event.slug}/"

    async def fetch(self, event: EventRef, browser: Browser) -> Snapshot:
        def is_offer_list(response: Response) -> bool:
            path = response.url.partition("?")[0]
            return response.request.method == "GET" and path.endswith(f"/events/{event.id}/offers")

        async with browser.page() as page:
            try:
                async with page.expect_response(is_offer_list, timeout=_OFFERS_TIMEOUT_MS) as info:
                    await open_page(page, self.event_url(event), "the fanSALE page")
                response = await info.value
            except PlaywrightTimeout:
                await check_not_refused(page, "the fanSALE page")
                raise Unreadable(
                    "the fanSALE page did not load its offers (queue, captcha or redesign?)"
                ) from None
            check_status(response.status, "the fanSALE offer list")
            body = await response.text()
        try:
            return parse(json.loads(body, parse_float=Decimal))
        except json.JSONDecodeError:
            raise Unreadable("the fanSALE offer list is not valid JSON") from None


def parse(data: Any) -> Snapshot:
    if not isinstance(data, list):
        raise Unreadable("the fanSALE offer list has an unknown format")
    try:
        offers = tuple(_parse_offer(item) for item in data)
    except (AttributeError, KeyError, TypeError, ArithmeticError) as error:
        raise Unreadable(f"a fanSALE offer has an unknown format ({error!r})") from error
    return Snapshot(offers=offers, categories=tuple(dict.fromkeys(o.category for o in offers)))


def _parse_offer(item: dict[str, Any]) -> Offer:
    quantity = item.get("numberOfTickets") or None
    total = item.get("buyerPayableAmountOffer")  # for all tickets of the offer together
    return Offer(
        id=str(item["id"]),
        category=item.get("tdlPriceLevelName") or "unknown category",
        quantity=quantity,
        unit_price=Decimal(total) / quantity if total and quantity else None,
    )
