"""Runs the checks: fetch, filter, compare, queue messages, deliver."""

import asyncio
import logging
import random
import time
from collections.abc import Awaitable, Callable, Mapping

from . import diff, filters, messages
from .browser import Browser, BrowserUnavailable
from .config import Config, Watch
from .errors import Blocked, SourceError, Temporary, Unreadable
from .models import EventRef, Message, Snapshot
from .notify import Notifier
from .sources.base import Source
from .store import Problem, SeenKey, Store

log = logging.getLogger(__name__)

BLOCK_PAUSE_SECONDS = 30 * 60  # doubles with every further refusal
MAX_BLOCK_PAUSE_SECONDS = 6 * 60 * 60
PAUSE_BETWEEN_PAGES = (3.0, 8.0)
OUTBOX_RETRY_SECONDS = 60
REMINDER_SECONDS = 24 * 60 * 60  # for problems that do not go away

_BROWSER = "browser"  # key of the problem "the browser does not start"


class Engine:
    def __init__(
        self,
        config: Config,
        store: Store,
        notifier: Notifier,
        sources: Mapping[str, Source],
        new_browser: Callable[[], Browser],
        *,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._config = config
        self._store = store
        self._notifier = notifier
        self._sources = sources
        self._new_browser = new_browser
        self._clock = clock
        self._sleep = sleep

    async def run_forever(self) -> None:
        while True:
            await self.run_once()
            schedule = self._config.schedule
            pause = random.uniform(schedule.min_minutes, schedule.max_minutes) * 60
            log.info("Next check in %.1f minutes", pause / 60)
            await self._wait(pause)

    async def run_once(self) -> bool:
        """Check every event once. Returns False if any check failed or was skipped."""
        await self._notifier.deliver_pending(self._store)
        all_ok = True
        async with self._new_browser() as browser:
            for position, ((name, event), watches) in enumerate(self._targets().items()):
                if position:
                    await self._sleep(random.uniform(*PAUSE_BETWEEN_PAGES))
                all_ok &= await self._check(name, event, watches, browser)
                await self._notifier.deliver_pending(self._store)
        return all_ok

    def _targets(self) -> dict[tuple[str, EventRef], list[Watch]]:
        """Group the watches so that each page is loaded only once per round."""
        targets: dict[tuple[str, EventRef], list[Watch]] = {}
        for watch in self._config.watches:
            for name in dict.fromkeys(watch.sources):
                targets.setdefault((name, watch.event), []).append(watch)
        return targets

    async def _check(
        self, name: str, event: EventRef, watches: list[Watch], browser: Browser
    ) -> bool:
        source = self._sources[name]
        wait = self._store.problem(name).retry_at - self._clock()
        if wait > 0:
            log.info("%s: paused for another %.0f minutes", source.label, wait / 60)
            return False
        try:
            snapshot = await source.fetch(event, browser)
        except SourceError as error:
            self._store.clear_problem(_BROWSER)
            self._record_failure(name, event, error)
            return False
        except BrowserUnavailable as error:
            # Nothing can be checked without it: tell the user, then stop the program.
            self._record_browser_failure(error, source.event_url(event))
            await self._notifier.deliver_pending(self._store)
            raise
        except Exception:
            # A bug in one source must not stop the other checks.
            log.exception("%s: unexpected error", source.label)
            self._record_failure(name, event, Unreadable("unexpected error, see the log"))
            return False

        self._store.clear_problem(_BROWSER)
        self._store.clear_problem(name)
        self._store.clear_problem(f"{name}:{event.id}")
        for watch in watches:
            self._evaluate(name, event, watch, snapshot)
        return True

    def _evaluate(self, name: str, event: EventRef, watch: Watch, snapshot: Snapshot) -> None:
        source = self._sources[name]
        url = source.event_url(event)
        key = SeenKey(watch=watch.name, source=name, event=event.id)
        offers = filters.select(watch, snapshot.offers)
        changes = diff.compare(self._store.seen(key), offers)

        queue: list[Message] = []
        if changes.new:
            queue.append(messages.offers_found(watch.name, source.label, changes.new, url))
        elif changes.all_gone and source.announce_gone:
            queue.append(messages.all_gone(watch.name, source.label, url))
        self._store.save_check(
            key, [offer.id for offer in offers], queue, self._notifier.destinations
        )
        log.info(
            "%s, %s: %d matching, %d new", watch.name, source.label, len(offers), len(changes.new)
        )
        if source.lists_sold_out:
            self._check_category(watch, snapshot, url)

    def _check_category(self, watch: Watch, snapshot: Snapshot, url: str) -> None:
        """A typo in the category would otherwise look like "sold out" forever."""
        key = f"category:{watch.name}"
        if watch.category is None or any(
            filters.category_matches(watch, category) for category in snapshot.categories
        ):
            self._store.clear_problem(key)
            return
        message = messages.unknown_category(watch.name, watch.category, snapshot.categories, url)
        log.warning("%s: %s", watch.name, message.body)
        if not self._store.problem(key).reported_at:
            self._store.save_problem(
                key,
                Problem(failures=1, reported_at=self._clock()),
                [message],
                self._notifier.destinations,
            )

    def _record_failure(self, name: str, event: EventRef, error: SourceError) -> None:
        source = self._sources[name]
        blocked = isinstance(error, Blocked)
        # A refusal concerns the whole shop, other failures only this event.
        key = name if blocked else f"{name}:{event.id}"
        before = self._store.problem(key)
        failures = before.failures + 1
        pause = (
            min(BLOCK_PAUSE_SECONDS * 2 ** min(before.failures, 10), MAX_BLOCK_PAUSE_SECONDS)
            if blocked
            else 0
        )
        log.warning("%s: %s", source.label, error)

        now = self._clock()
        report = failures >= _failures_before_report(error) and self._should_report(before)
        queue = []
        if report:
            url = source.event_url(event)
            reminder = before.reported_at > 0
            queue.append(
                messages.check_failing(source.label, str(error), pause, url, reminder=reminder)
            )
        self._store.save_problem(
            key,
            Problem(failures, now + pause if pause else 0, now if report else before.reported_at),
            queue,
            self._notifier.destinations,
        )

    def _record_browser_failure(self, error: BrowserUnavailable, url: str) -> None:
        """Docker restarts the program again and again, so this must not report every time."""
        before = self._store.problem(_BROWSER)
        report = self._should_report(before)
        self._store.save_problem(
            _BROWSER,
            Problem(before.failures + 1, 0, self._clock() if report else before.reported_at),
            [messages.browser_unavailable(str(error), url)] if report else [],
            self._notifier.destinations,
        )

    def _should_report(self, problem: Problem) -> bool:
        """Once at first, then once a day for as long as the problem lasts."""
        return self._clock() - problem.reported_at >= REMINDER_SECONDS

    async def _wait(self, seconds: float) -> None:
        """Sleep until the next round, but keep retrying undelivered messages."""
        while seconds > 0:
            step = min(seconds, OUTBOX_RETRY_SECONDS)
            await self._sleep(step)
            seconds -= step
            if self._store.pending():
                await self._notifier.deliver_pending(self._store)


def _failures_before_report(error: SourceError) -> int:
    """Short hiccups are not worth a message."""
    if isinstance(error, Blocked):
        return 1
    return 3 if isinstance(error, Temporary) else 2
