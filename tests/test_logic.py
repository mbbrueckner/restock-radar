"""Filters, comparison, configuration and message texts."""

from decimal import Decimal

import pytest

from restock_radar import config, diff, filters, messages
from restock_radar.config import ConfigError, Watch
from restock_radar.models import EventRef, Offer

URL = "https://www.eventim.de/event/some-concert-12345678/"


def watch(**changes) -> Watch:
    return Watch(**{"name": "Test", "url": URL, **changes})


def offer(**changes) -> Offer:
    defaults = {"id": "1", "category": "Stehplatz Innenraum", "quantity": 2}
    return Offer(**{**defaults, "unit_price": Decimal(80), **changes})


@pytest.mark.parametrize(
    ("settings", "changes", "expected"),
    [
        ({}, {}, True),
        ({"category": "INNENRAUM"}, {}, True),
        ({"category": "innenraum"}, {"category": "Sitzplatz Oberrang"}, False),
        ({"category": "Stehplatz - Tribüne"}, {"category": "Stehplatz Tribüne"}, True),
        ({"category": "stehplatz tribüne"}, {"category": "Stehplatz - Tribüne"}, True),
        ({"min_tickets": 2}, {}, True),
        ({"min_tickets": 3}, {}, False),
        ({"min_tickets": 3}, {"quantity": None}, True),
        ({"max_tickets": 2}, {}, True),
        ({"max_tickets": 1}, {}, False),
        ({"max_tickets": 1}, {"quantity": None}, True),
        ({"max_price_per_ticket": 80}, {}, True),
        ({"max_price_per_ticket": 79.99}, {}, False),
        ({"max_price_per_ticket": 79.99}, {"unit_price": None}, True),
    ],
)
def test_filter(settings, changes, expected):
    assert filters.matches(watch(**settings), offer(**changes)) is expected


def test_compare():
    a, b = offer(id="a"), offer(id="b")
    assert diff.compare(set(), [a]) == diff.Changes(new=(a,), all_gone=False)
    assert diff.compare({"a"}, [a, b]) == diff.Changes(new=(b,), all_gone=False)
    assert diff.compare({"a"}, []) == diff.Changes(new=(), all_gone=True)
    assert diff.compare(set(), []) == diff.Changes(new=(), all_gone=False)


@pytest.mark.parametrize(
    "url",
    [
        URL,
        "https://www.fansale.de/event/some-concert-12345678/?utm_source=x#top",
        " https://eventim.de/event/some-concert-12345678 ",
    ],
)
def test_event_links(url):
    assert EventRef.from_url(url) == EventRef(id="12345678", slug="some-concert-12345678")


@pytest.mark.parametrize(
    "url",
    [
        "https://www.eventim.de/artist/someone/",
        "https://www.eventim.de/event/...",
        "https://example.com/event/some-concert-12345678/",
        "http://www.eventim.de/event/some-concert-12345678/",
        "file:///event/some-concert-12345678/",
    ],
)
def test_rejects_other_links(url):
    with pytest.raises(ValueError):
        EventRef.from_url(url)


def test_created_config_is_valid_private_and_never_overwritten(tmp_path):
    path = tmp_path / "new" / "config.toml"
    topic = config.create(path)
    loaded = config.load(path)
    assert loaded.notify.urls == [f"ntfy://{topic}"]
    assert loaded.watches == []
    assert path.stat().st_mode & 0o077 == 0
    with pytest.raises(ConfigError, match="already exists"):
        config.create(path)


def test_documented_watch_example_is_valid(tmp_path):
    path = tmp_path / "config.toml"
    config.create(path)
    head, example = path.read_text().split("# [[watch]]")
    path.write_text(head + "[[watch]]" + example.replace("\n# ", "\n"))
    (loaded,) = config.load(path).watches
    assert loaded.max_price_per_ticket == 100


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        ("notify = ", "not valid TOML"),
        ("[notify]\nurls = []", "notify.urls"),
        ('[notify]\nurls = ["ntfy://x"]\n[schedule]\nmin_minutes = 1', "schedule.min_minutes"),
        ('[notify]\nurls = ["ntfy://x"]\n[[watch]]\nname = "a"\nurl = "nope"', "watch.0.url"),
        (
            f'[notify]\nurls = ["ntfy://x"]\n[[watch]]\nname = "a"\nurl = "{URL}"\nprice = 3',
            "watch.0.price",
        ),
        (
            (
                f'[notify]\nurls = ["ntfy://x"]\n[[watch]]\nname = "a"\nurl = "{URL}"\n'
                "min_tickets = 3\nmax_tickets = 2"
            ),
            "max_tickets must not be smaller",
        ),
    ],
)
def test_config_errors_name_the_setting(tmp_path, text, problem):
    path = tmp_path / "config.toml"
    path.write_text(text)
    with pytest.raises(ConfigError, match=problem):
        config.load(path)


def test_offer_message_is_sorted_and_shortened():
    offers = [offer(id=str(n), unit_price=Decimal(100 - n)) for n in range(12)]
    lines = messages.offers_found("Test", "fanSALE", offers, URL).body.splitlines()
    assert lines[0] == "2x Stehplatz Innenraum, €89.00 per ticket"
    assert lines[-1] == "and 2 more"
    assert len(lines) == 11
