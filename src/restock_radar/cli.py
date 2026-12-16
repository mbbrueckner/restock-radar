"""The `radar` command."""

import asyncio
import logging
import signal
import subprocess
import sys
from collections.abc import Coroutine
from contextlib import closing, suppress
from pathlib import Path
from typing import Annotated, NoReturn

import typer

from . import config as config_module
from . import messages
from .browser import Browser, BrowserUnavailable
from .config import Config, ConfigError
from .engine import Engine
from .errors import SourceError
from .models import EventRef
from .notify import Notifier
from .sources import SOURCES
from .store import Store

app = typer.Typer(
    help="Watches Eventim and fanSALE and sends a push message. Never buys anything.",
    no_args_is_help=True,
    add_completion=False,
    pretty_exceptions_show_locals=False,  # they could reveal notification passwords
)

DataDir = Annotated[
    Path,
    typer.Option(
        "--data-dir",
        envvar="RADAR_DATA_DIR",
        help="Folder for the configuration, the database and the browser profile.",
    ),
]
DEFAULT_DATA_DIR = Path(typer.get_app_dir("restock-radar"))


@app.command()
def init(data_dir: DataDir = DEFAULT_DATA_DIR) -> None:
    """Create a configuration with a random ntfy topic."""
    path = _config_path(data_dir)
    try:
        topic = config_module.create(path)
    except ConfigError as error:
        _fail(error)
    typer.echo(f"Created {path}")
    typer.echo(f"1. Install the ntfy app and subscribe to: {topic}")
    typer.echo("2. Send a test message: radar test-notify")
    typer.echo("3. Add your events to the configuration, then start: radar run")


@app.command()
def inspect(url: str) -> None:
    """Show the categories and current offers of an event."""
    try:
        event = EventRef.from_url(url)
    except ValueError as error:
        _fail(error)
    if not _run(_inspect(event)):
        raise typer.Exit(1)


@app.command()
def test_notify(data_dir: DataDir = DEFAULT_DATA_DIR) -> None:
    """Send a test message to every destination."""
    _, notifier = _load(data_dir)

    async def send_all() -> list[bool]:
        return [await notifier.send(d, messages.test()) for d in notifier.destinations]

    results = _run(send_all())
    for position, ok in enumerate(results, start=1):
        typer.echo(f"Destination {position}: {'sent' if ok else 'FAILED'}")
    if not all(results):
        raise typer.Exit(1)


@app.command()
def check(data_dir: DataDir = DEFAULT_DATA_DIR) -> None:
    """Check every event once, for example from cron."""
    if not _start(data_dir, forever=False):
        raise typer.Exit(1)


@app.command()
def run(data_dir: DataDir = DEFAULT_DATA_DIR) -> None:
    """Keep checking until stopped."""
    _start(data_dir, forever=True)


@app.command()
def install_browser() -> None:
    """Download the Firefox version that Restock Radar needs."""
    command = [sys.executable, "-m", "playwright", "install", "firefox"]
    raise typer.Exit(subprocess.run(command, check=False).returncode)


async def _inspect(event: EventRef) -> bool:
    all_ok = True
    async with Browser() as browser:
        for source in SOURCES.values():
            typer.echo(f"\n{source.label}: {source.event_url(event)}")
            try:
                snapshot = await source.fetch(event, browser)
            except SourceError as error:
                typer.echo(f"  Check failed: {error}")
                all_ok = False
                continue
            available = {offer.category for offer in snapshot.offers}
            for offer in snapshot.offers:
                typer.echo(f"  available  {messages.describe(offer)}")
            for category in snapshot.categories:
                if category not in available:
                    typer.echo(f"  sold out   {category}")
            if not snapshot.offers and not snapshot.categories:
                typer.echo("  no offers right now")
    return all_ok


def _start(data_dir: Path, *, forever: bool) -> bool:
    logging.basicConfig(format="%(asctime)s %(levelname)-7s %(message)s", level=logging.INFO)
    logging.getLogger("apprise").setLevel(logging.WARNING)
    config, notifier = _load(data_dir)
    if not config.watches:
        _fail(f"No events to watch. Add a [[watch]] block to {_config_path(data_dir)}")
    with closing(Store(data_dir / "radar.db")) as store:
        engine = Engine(config, store, notifier, SOURCES, lambda: Browser(data_dir / "firefox"))
        if forever:
            _run(_until_stopped(engine.run_forever()))
            return True
        return _run(engine.run_once())


async def _until_stopped(work: Coroutine[None, None, None]) -> None:
    """Also stop cleanly on SIGTERM, which is what Docker and systemd send."""
    task = asyncio.ensure_future(work)
    with suppress(NotImplementedError):  # Windows
        asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, task.cancel)
    try:
        await task
    except asyncio.CancelledError:
        logging.getLogger(__name__).info("Stopped")


def _run[T](work: Coroutine[None, None, T]) -> T:
    try:
        return asyncio.run(work)
    except BrowserUnavailable as error:
        _fail(error)
    except KeyboardInterrupt:
        raise typer.Exit(130) from None


def _load(data_dir: Path) -> tuple[Config, Notifier]:
    try:
        config = config_module.load(_config_path(data_dir))
        return config, Notifier(config.notify.urls)
    except ConfigError as error:
        _fail(error)


def _config_path(data_dir: Path) -> Path:
    return data_dir / "config.toml"


def _fail(error: object) -> NoReturn:
    typer.secho(str(error), err=True, fg=typer.colors.RED)
    raise typer.Exit(1)
