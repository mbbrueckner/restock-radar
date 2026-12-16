"""Everything that has to survive a restart, kept in one SQLite file."""

import sqlite3
import time
from collections.abc import Callable, Generator, Iterable, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from .models import Message, Priority

_SCHEMA = """
CREATE TABLE IF NOT EXISTS seen (
    watch TEXT NOT NULL, source TEXT NOT NULL, event TEXT NOT NULL, offer TEXT NOT NULL,
    PRIMARY KEY (watch, source, event, offer)
);
-- Only holds things that are currently failing.
CREATE TABLE IF NOT EXISTS problems (
    key TEXT PRIMARY KEY, failures INTEGER NOT NULL, retry_at REAL NOT NULL,
    reported INTEGER NOT NULL -- when the user was last told, 0 = never
);
-- One row per message and destination, deleted once delivered.
CREATE TABLE IF NOT EXISTS outbox (
    id INTEGER PRIMARY KEY, destination TEXT NOT NULL, created_at REAL NOT NULL,
    title TEXT NOT NULL, body TEXT NOT NULL, url TEXT NOT NULL, priority INTEGER NOT NULL
);
"""


@dataclass(frozen=True)
class SeenKey:
    """Includes the event, so pointing a watch at another event starts afresh."""

    watch: str
    source: str
    event: str


@dataclass(frozen=True)
class Problem:
    failures: int = 0  # in a row
    retry_at: float = 0
    reported_at: float = 0  # when the user was last told, 0 = never


@dataclass(frozen=True)
class OutboxEntry:
    id: int
    destination: str
    message: Message


class Store:
    def __init__(self, path: Path | str, clock: Callable[[], float] = time.time) -> None:
        self._db = sqlite3.connect(path, isolation_level=None)
        self._db.executescript(_SCHEMA)
        self._clock = clock

    def close(self) -> None:
        self._db.close()

    @contextmanager
    def _transaction(self) -> Generator[None]:
        self._db.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self._db.execute("ROLLBACK")
            raise
        self._db.execute("COMMIT")

    # ---- offers ----

    def seen(self, key: SeenKey) -> set[str]:
        rows = self._db.execute(
            "SELECT offer FROM seen WHERE watch = ? AND source = ? AND event = ?",
            (key.watch, key.source, key.event),
        )
        return {offer for (offer,) in rows}

    def save_check(
        self,
        key: SeenKey,
        offer_ids: Iterable[str],
        messages: Sequence[Message],
        destinations: Sequence[str],
    ) -> None:
        """Remember the offers and queue their messages together, so neither can get lost."""
        with self._transaction():
            self._db.execute(
                "DELETE FROM seen WHERE watch = ? AND source = ? AND event = ?",
                (key.watch, key.source, key.event),
            )
            self._db.executemany(
                "INSERT OR IGNORE INTO seen VALUES (?, ?, ?, ?)",
                [(key.watch, key.source, key.event, offer) for offer in offer_ids],
            )
            self._queue(messages, destinations)

    # ---- problems ----

    def problem(self, key: str) -> Problem:
        row = self._db.execute(
            "SELECT failures, retry_at, reported FROM problems WHERE key = ?", (key,)
        ).fetchone()
        return Problem(*row) if row else Problem()

    def save_problem(
        self,
        key: str,
        problem: Problem,
        messages: Sequence[Message],
        destinations: Sequence[str],
    ) -> None:
        with self._transaction():
            self._db.execute(
                "INSERT OR REPLACE INTO problems VALUES (?, ?, ?, ?)",
                (key, problem.failures, problem.retry_at, problem.reported_at),
            )
            self._queue(messages, destinations)

    def clear_problem(self, key: str) -> None:
        self._db.execute("DELETE FROM problems WHERE key = ?", (key,))

    # ---- outbox ----

    def _queue(self, messages: Sequence[Message], destinations: Sequence[str]) -> None:
        self._db.executemany(
            "INSERT INTO outbox (destination, created_at, title, body, url, priority)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            [
                (destination, self._clock(), m.title, m.body, m.url, int(m.priority))
                for m in messages
                for destination in destinations
            ],
        )

    def pending(self) -> list[OutboxEntry]:
        rows = self._db.execute(
            "SELECT id, destination, title, body, url, priority FROM outbox ORDER BY id"
        )
        return [
            OutboxEntry(id_, destination, Message(title, body, url, Priority(priority)))
            for id_, destination, title, body, url, priority in rows
        ]

    def delivered(self, entry: OutboxEntry) -> None:
        self._db.execute("DELETE FROM outbox WHERE id = ?", (entry.id,))

    def drop_older_than(self, seconds: float) -> int:
        """Forget messages that could not be delivered in time. Returns how many."""
        return self._db.execute(
            "DELETE FROM outbox WHERE created_at < ?", (self._clock() - seconds,)
        ).rowcount
