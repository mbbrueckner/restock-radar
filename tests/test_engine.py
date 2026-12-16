"""The whole round with a fake shop and a fake notification service."""

from dataclasses import replace

import pytest

from restock_radar.browser import Browser, BrowserUnavailable
from restock_radar.config import Config
from restock_radar.engine import Engine
from restock_radar.errors import Blocked, Temporary, Unreadable
from restock_radar.models import Offer, Snapshot
from restock_radar.notify import Notifier
from restock_radar.store import Store

URL = "https://www.eventim.de/event/some-concert-12345678/"
TICKET = Offer(id="a", category="Innenraum")
AVAILABLE = Snapshot(offers=(TICKET,), categories=("Innenraum", "Oberrang"))
SOLD_OUT = Snapshot(offers=(), categories=("Innenraum", "Oberrang"))


class FakeShop:
    label = "Shop"
    lists_sold_out = True
    announce_gone = True

    def __init__(self):
        self.result: Snapshot | Exception = SOLD_OUT
        self.calls = 0

    def event_url(self, event):
        return f"https://shop.test/{event.slug}"

    async def fetch(self, event, browser):
        self.calls += 1
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


class FakeNotifier(Notifier):
    def __init__(self):
        super().__init__(["ntfy://phone"])
        self.online = True
        self.titles: list[str] = []

    async def deliver_pending(self, store):
        for entry in store.pending():
            if self.online:
                self.titles.append(entry.message.title)
                store.delivered(entry)


class World:
    """One engine plus the knobs the tests turn."""

    def __init__(self, path, *watches):
        self.path = path
        self.now = 1_000_000.0
        self.shop = FakeShop()
        self.notifier = FakeNotifier()
        self.config = Config.model_validate(
            {"notify": {"urls": ["ntfy://x"]}, "watch": list(watches)}
        )
        self.restart()

    def restart(self):
        self.store = Store(self.path, clock=lambda: self.now)
        self.engine = Engine(
            self.config,
            self.store,
            self.notifier,
            {"eventim": self.shop},
            Browser,  # never starts, because FakeShop opens no page
            clock=lambda: self.now,
            sleep=self._sleep,
        )

    async def _sleep(self, seconds):
        self.now += seconds

    async def round(self, result):
        """Run one round and return the titles of the messages it delivered."""
        self.shop.result = result
        self.notifier.titles.clear()
        await self.engine.run_once()
        return list(self.notifier.titles)


def watch(**changes):
    return {"name": "Gig", "url": URL, "sources": ["eventim"], "category": "innenraum", **changes}


@pytest.fixture
def world(tmp_path):
    return World(tmp_path / "radar.db", watch())


async def test_reports_each_change_once(world):
    assert await world.round(SOLD_OUT) == []
    assert await world.round(AVAILABLE) == ["Tickets on Shop: Gig"]
    assert await world.round(AVAILABLE) == []
    assert await world.round(SOLD_OUT) == ["Gone on Shop: Gig"]
    assert await world.round(SOLD_OUT) == []


async def test_failed_check_does_not_change_what_is_known(world):
    await world.round(AVAILABLE)
    assert await world.round(Temporary("timeout")) == []
    assert await world.round(AVAILABLE) == []
    await world.round(Temporary("timeout"))
    assert await world.round(SOLD_OUT) == ["Gone on Shop: Gig"]


async def test_undelivered_alert_survives_a_restart(world):
    world.notifier.online = False
    assert await world.round(AVAILABLE) == []
    world.store.close()
    world.restart()
    world.notifier.online = True
    assert await world.round(AVAILABLE) == ["Tickets on Shop: Gig"]


async def test_alert_is_retried_while_waiting_for_the_next_round(world):
    world.notifier.online = False
    await world.round(AVAILABLE)
    world.notifier.online = True
    await world.engine._wait(60)
    assert world.notifier.titles == ["Tickets on Shop: Gig"]


async def test_short_hiccups_are_not_reported_and_long_ones_only_once(world):
    error = Temporary("timeout")
    assert [await world.round(error) for _ in range(5)] == [[], [], ["Cannot check Shop"], [], []]
    await world.round(SOLD_OUT)
    assert await world.round(error) == []
    assert [await world.round(Unreadable("queue")) for _ in range(3)] == [
        ["Cannot check Shop"],
        [],
        [],
    ]


async def test_refusal_pauses_the_shop_with_growing_delay_even_after_restart(world):
    blocked = Blocked("HTTP 403")
    assert await world.round(blocked) == ["Cannot check Shop"]
    world.store.close()
    world.restart()
    world.now += 29 * 60
    await world.round(AVAILABLE)
    assert world.shop.calls == 1

    world.now += 2 * 60
    assert await world.round(blocked) == []
    world.now += 59 * 60
    await world.round(AVAILABLE)
    assert world.shop.calls == 2

    world.now += 2 * 60
    assert await world.round(AVAILABLE) == ["Tickets on Shop: Gig"]
    await world.round(blocked)
    world.now += 31 * 60
    assert await world.round(SOLD_OUT) == ["Gone on Shop: Gig"]


async def test_unknown_category_is_reported_once(tmp_path):
    world = World(tmp_path / "radar.db", watch(category="inenraum"))
    assert await world.round(SOLD_OUT) == ["Check your category: Gig"]
    assert await world.round(SOLD_OUT) == []


async def test_watches_on_the_same_event_share_one_page_load(tmp_path):
    world = World(tmp_path / "radar.db", watch(), watch(name="Cheap seats", category="oberrang"))
    seat = replace(TICKET, id="b", category="Oberrang")
    result = await world.round(replace(AVAILABLE, offers=(TICKET, seat)))
    assert result == ["Tickets on Shop: Gig", "Tickets on Shop: Cheap seats"]
    assert world.shop.calls == 1


async def test_bug_in_a_source_does_not_stop_the_round(world):
    assert await world.round(RuntimeError("bug")) == []
    assert await world.round(AVAILABLE) == ["Tickets on Shop: Gig"]


async def test_lasting_refusal_is_reported_again_every_day(world):
    titles = []
    for _ in range(9):  # 9 rounds, 6 hours apart
        titles.append(await world.round(Blocked("HTTP 403")))
        world.now += 6 * 60 * 60
    still = ["Still cannot check Shop"]
    assert titles == [["Cannot check Shop"], [], [], [], still, [], [], [], still]

    await world.round(SOLD_OUT)
    assert await world.round(Blocked("HTTP 403")) == ["Cannot check Shop"]


async def test_missing_browser_is_reported_and_stops_the_program(world):
    async def failing_start():
        with pytest.raises(BrowserUnavailable):
            await world.round(BrowserUnavailable("Firefox is not installed.\nlong log"))
        return list(world.notifier.titles)

    stopped = ["Restock Radar has stopped"]
    assert await failing_start() == stopped
    world.store.close()
    world.restart()  # what Docker does
    assert await failing_start() == []
    world.now += 24 * 60 * 60
    assert await failing_start() == stopped

    await world.round(SOLD_OUT)
    assert await failing_start() == stopped
