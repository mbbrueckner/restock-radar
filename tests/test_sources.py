"""Parsers, plus real Firefox against invented pages.

The fixtures follow the selectors and field names of the original scripts. They are
not recordings of the real sites, so they cannot prove that those still look like this.
"""

import asyncio
import json
import os
from contextlib import asynccontextmanager
from decimal import Decimal
from unittest.mock import AsyncMock

import pytest
from playwright.async_api import Error as PlaywrightError

from restock_radar.browser import Browser, BrowserUnavailable, _explain, linger, open_page
from restock_radar.errors import Blocked, Temporary, Unreadable
from restock_radar.models import EventRef
from restock_radar.sources import eventim, fansale

EVENT = EventRef(id="12345678", slug="some-concert-12345678")
API = "https://api.test/v4/platforms/1/events/12345678/offers"

OFFERS = [
    {
        "id": 7,
        "tdlPriceLevelName": "Stehplatz Innenraum",
        "numberOfTickets": 2,
        "buyerPayableAmountOffer": 171.1,
    }
]


def ticket_type(price: str, available: bool) -> str:
    hint = "" if available else '<i data-qa="ticket-type-availability-hint">Nicht verfügbar</i>'
    return (
        f'<div data-qa="tickettype"><b data-qa="tickettypeItem-price">€\n {price}</b>{hint}</div>'
    )


EVENTIM_PAGE = f"""<meta charset="utf-8">
<form data-qa="pc-list-number-1"><h3 class="pc-list-title"> Stehplatz
  Innenraum </h3>{ticket_type("1.085,50", False)}{ticket_type("75,00", False)}</form>
<form data-qa="pc-list-number-2"><h3 class="pc-list-title">Oberrang</h3>
  {ticket_type("65,50", True)}{ticket_type("55,00", False)}</form>
"""


@pytest.mark.parametrize(
    ("text", "expected"),
    [("€ 85,50", "85.50"), ("ab € 1.085,50 *", "1085.50"), ("kostenlos", None)],
)
def test_german_prices(text, expected):
    assert eventim.parse_price(text) == (expected and Decimal(expected))


def test_fansale_price_is_per_ticket():
    (offer,) = fansale.parse(json.loads(json.dumps(OFFERS), parse_float=Decimal)).offers
    assert (offer.id, offer.quantity, offer.unit_price) == ("7", 2, Decimal("85.55"))


@pytest.mark.parametrize("data", [{"offers": []}, [{"numberOfTickets": 1}], ["x"], None])
def test_fansale_rejects_unknown_formats(data):
    with pytest.raises(Unreadable):
        fansale.parse(data)


class LocalBrowser(Browser):
    """Answers every request from a dictionary of URL -> (status, content type, body)."""

    def __init__(self, answers):
        super().__init__(headless=True, visit_seconds=(0.0, 0.0))
        self.answers = answers

    @asynccontextmanager
    async def page(self):
        async with super().page() as page:

            async def answer(route):
                url = route.request.url
                status, kind, body = self.answers.get(url, (404, "text/plain", ""))
                headers = {"Access-Control-Allow-Origin": "*"}
                await route.fulfill(status=status, content_type=kind, body=body, headers=headers)

            await page.route("**/*", answer)
            yield page


async def fetch(source, answers):
    try:
        async with LocalBrowser(answers) as browser:
            return await source.fetch(EVENT, browser)
    except BrowserUnavailable as error:
        if "CI" in os.environ:  # there, a missing browser must not go unnoticed
            raise
        pytest.skip(str(error))


async def test_visit_scrolls_the_page():
    tall_page = """<body style="height: 5000px">
    <script>addEventListener("scroll", () => { document.title = "scrolled" })</script>"""
    try:
        async with (
            LocalBrowser({"https://shop.test/": (200, "text/html", tall_page)}) as browser,
            browser.page() as page,
        ):
            await open_page(page, "https://shop.test/", "the shop")
            await linger(page, asyncio.get_running_loop().time() + 0.5)
            assert await page.evaluate("scrollY") > 0
            assert await page.title() == "scrolled"
    except BrowserUnavailable as error:
        if "CI" in os.environ:
            raise
        pytest.skip(str(error))


async def fetch_eventim(status, body):
    source = eventim.Eventim()
    return await fetch(source, {source.event_url(EVENT): (status, "text/html", body)})


async def fetch_fansale(status, body):
    source = fansale.Fansale()
    page = f"<script>fetch('{API}?sort=price')</script>"
    answers = {
        source.event_url(EVENT): (200, "text/html", page),
        f"{API}?sort=price": (status, "application/json", body),
    }
    return await fetch(source, answers)


async def test_eventim_page():
    snapshot = await fetch_eventim(200, EVENTIM_PAGE)
    assert snapshot.categories == ("Stehplatz Innenraum", "Oberrang")
    (offer,) = snapshot.offers
    assert (offer.category, offer.unit_price) == ("Oberrang", Decimal("55.00"))
    assert offer.price_is_minimum


async def test_eventim_page_without_categories(monkeypatch):
    monkeypatch.setattr(eventim, "_LIST_TIMEOUT_MS", 300)
    with pytest.raises(Unreadable):
        await fetch_eventim(200, "<h1>Warteschlange</h1>")


async def test_refusal_that_replaces_a_loaded_page(monkeypatch):
    monkeypatch.setattr(eventim, "_LIST_TIMEOUT_MS", 300)
    with pytest.raises(Blocked):
        await fetch_eventim(200, "<title>Access Denied</title><h1>Access Denied</h1>")


@pytest.mark.parametrize(
    ("status", "error"), [(403, Blocked), (429, Blocked), (404, Unreadable), (503, Temporary)]
)
async def test_eventim_http_errors(status, error):
    with pytest.raises(error):
        await fetch_eventim(status, "no")


@pytest.mark.parametrize(
    ("code", "error"),
    [("NS_ERROR_NET_HTTP2_SENT_GOAWAY", Blocked), ("NS_ERROR_UNKNOWN_HOST", PlaywrightError)],
)
async def test_dropped_connection_counts_as_refusal(code, error):
    page = AsyncMock()
    page.goto.side_effect = PlaywrightError(f"Page.goto: {code}")
    with pytest.raises(error):
        await open_page(page, "https://shop.test/", "the shop")


@pytest.mark.parametrize(
    ("raw", "hint"),
    [
        ("Executable doesn't exist at /x/firefox", "radar install-browser"),
        ("launched a headed browser without having a XServer running.", "needs a screen"),
        ("Firefox is already running, but is not responding.", "Is another `radar`"),
        ("something else", "something else"),
    ],
)
def test_launch_errors_tell_the_user_what_to_do(raw, hint):
    assert hint in _explain(PlaywrightError(raw))


async def test_fansale_page():
    snapshot = await fetch_fansale(200, json.dumps(OFFERS))
    assert snapshot.offers[0].unit_price == Decimal("85.55")


async def test_fansale_without_offers():
    assert (await fetch_fansale(200, "[]")).offers == ()


async def test_fansale_errors(monkeypatch):
    with pytest.raises(Blocked):
        await fetch_fansale(403, "{}")
    with pytest.raises(Unreadable):
        await fetch_fansale(200, "<html>")
    monkeypatch.setattr(fansale, "_OFFERS_TIMEOUT_MS", 500)
    monkeypatch.setattr(fansale.Fansale, "event_url", lambda self, event: "https://shop.test/")
    with pytest.raises(Unreadable):
        async with LocalBrowser({"https://shop.test/": (200, "text/html", "")}) as browser:
            await fansale.Fansale().fetch(EVENT, browser)
