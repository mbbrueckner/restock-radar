"""Sends through the real Apprise library to a local HTTP server."""

import json
import threading
from email.message import Message as Headers
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any

import pytest

from restock_radar import messages
from restock_radar.config import ConfigError
from restock_radar.models import Message, Priority
from restock_radar.notify import MAX_AGE_SECONDS, Notifier
from restock_radar.store import SeenKey, Store

KEY = SeenKey("Gig", "eventim", "1")
ALERT = Message("Tickets: Müller", "2x Innenraum", "https://shop.test/?a=1&b=2", Priority.URGENT)


class Server(HTTPServer):
    """Records the messages it receives and answers with `status`."""

    def __init__(self):
        super().__init__(("127.0.0.1", 0), Handler)
        self.requests: list[dict[str, Any]] = []
        self.last_headers: Headers[str, str] = Headers()
        self.status = 200


class Handler(BaseHTTPRequestHandler):
    server: Server

    def do_POST(self):
        size = int(self.headers.get("Content-Length", 0))
        self.server.requests.append(json.loads(self.rfile.read(size)))
        self.server.last_headers = self.headers
        self.send_response(self.server.status)
        self.end_headers()
        self.wfile.write(b"{}")

    def log_message(self, *args):
        pass


@pytest.fixture
def server():
    server = Server()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


async def test_ntfy_message_has_link_and_priority(server):
    notifier = Notifier([f"ntfy://127.0.0.1:{server.server_port}/topic"])
    assert await notifier.send(notifier.destinations[0], ALERT)
    (request,) = server.requests
    assert request["topic"] == "topic"
    assert request["title"] == ALERT.title
    assert request["message"] == ALERT.body
    assert server.last_headers["X-Click"] == ALERT.url
    assert server.last_headers["X-Priority"] in ("5", "max")


async def test_other_services_get_the_link_in_the_text(server):
    notifier = Notifier([f"json://127.0.0.1:{server.server_port}/"])
    assert await notifier.send(notifier.destinations[0], ALERT)
    assert server.requests[0]["message"] == f"{ALERT.body}\n{ALERT.url}"


async def test_only_the_failed_destination_is_retried(server):
    good = f"json://127.0.0.1:{server.server_port}/"
    notifier = Notifier([good, "json://127.0.0.1:1/"])
    store = Store(":memory:")
    store.save_check(KEY, ["a"], [ALERT], notifier.destinations)
    await notifier.deliver_pending(store)
    await notifier.deliver_pending(store)
    assert len(server.requests) == 1
    assert [entry.destination for entry in store.pending()] == [notifier.destinations[1]]


async def test_rejected_message_stays_queued_until_it_is_too_old(server):
    server.status = 500
    now = 0.0
    store = Store(":memory:", clock=lambda: now)
    notifier = Notifier([f"json://127.0.0.1:{server.server_port}/"])
    store.save_check(KEY, ["a"], [ALERT], notifier.destinations)
    await notifier.deliver_pending(store)
    assert len(store.pending()) == 1
    now = MAX_AGE_SECONDS + 1.0
    await notifier.deliver_pending(store)
    assert store.pending() == []


def test_invalid_url_is_reported_without_printing_it():
    with pytest.raises(ConfigError, match="entry 2") as error:
        Notifier(["ntfy://topic", "nonsense://secret"])
    assert "secret" not in str(error.value)


def test_test_message():
    assert messages.test().title == "Restock Radar test"
