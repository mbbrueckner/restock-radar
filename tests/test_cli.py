"""The commands as a user runs them, with a fake shop instead of the real ones."""

import asyncio
import os
import signal
import sys

import pytest
from typer.testing import CliRunner

from restock_radar import cli
from restock_radar.browser import BrowserUnavailable
from restock_radar.errors import Blocked

from .test_engine import AVAILABLE, URL, FakeShop

WATCH = f'[[watch]]\nname = "Gig"\nurl = "{URL}"\nsources = ["eventim"]\n'


@pytest.fixture
def shop(monkeypatch):
    shop = FakeShop()
    monkeypatch.setattr(cli, "SOURCES", {"eventim": shop})
    return shop


@pytest.fixture
def radar(tmp_path):
    """Runs a command and returns its exit code and everything it printed."""

    def run(*arguments):
        environment = {"RADAR_DATA_DIR": str(tmp_path)}
        result = CliRunner().invoke(cli.app, arguments, env=environment)
        assert result.exception is None or isinstance(result.exception, SystemExit)
        return result.exit_code, result.output

    return run


def write_config(path, watches=""):
    # Nothing listens on port 1, so no message ever leaves this computer.
    (path / "config.toml").write_text(f'[notify]\nurls = ["json://127.0.0.1:1/"]\n{watches}')


def test_init_creates_the_config_once(radar, tmp_path):
    code, output = radar("init")
    assert code == 0
    topic = output.split("subscribe to: ")[1].split()[0]
    assert topic in (tmp_path / "config.toml").read_text()

    code, output = radar("init")
    assert code == 1
    assert "already exists" in output


@pytest.mark.parametrize("command", ["init", "check"])
def test_folder_of_another_user_is_explained(radar, monkeypatch, command):
    def denied(*args, **kwargs):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr("restock_radar.config.os.open", denied)
    monkeypatch.setattr("restock_radar.config.Path.read_text", denied)
    code, output = radar(command)
    assert code == 1
    assert "No permission to access" in output


@pytest.mark.parametrize("command", ["run", "check", "test-notify"])
def test_missing_config_says_how_to_create_it(radar, command):
    code, output = radar(command)
    assert code == 1
    assert "radar init" in output


@pytest.mark.parametrize("command", ["run", "check"])
def test_config_without_events_says_what_to_add(radar, tmp_path, command):
    write_config(tmp_path)
    code, output = radar(command)
    assert code == 1
    assert "[[watch]]" in output


def test_failed_test_message_is_reported(radar, tmp_path):
    write_config(tmp_path)
    code, output = radar("test-notify")
    assert code == 1
    assert "Destination 1: FAILED" in output


def test_inspect_lists_available_and_sold_out_categories(radar, shop):
    shop.result = AVAILABLE
    code, output = radar("inspect", URL)
    assert code == 0
    assert "available  Innenraum" in output
    assert "sold out   Oberrang" in output


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (Blocked("refused"), "Check failed: refused"),
        (BrowserUnavailable("Firefox is not installed"), "Firefox is not installed"),
    ],
)
def test_inspect_explains_failures(radar, shop, error, expected):
    shop.result = error
    code, output = radar("inspect", URL)
    assert code == 1
    assert expected in output


def test_inspect_rejects_other_links(radar, shop):
    code, output = radar("inspect", "https://example.com/")
    assert code == 1
    assert "expected a link to a single event" in output
    assert shop.calls == 0


def test_check_exit_code_tells_cron_whether_it_worked(radar, shop, tmp_path):
    write_config(tmp_path, WATCH)
    assert radar("check")[0] == 0
    shop.result = Blocked("refused")
    assert radar("check")[0] == 1


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no SIGTERM handler")
async def test_stop_signal_ends_the_program_cleanly():
    cleaned_up = False

    async def work():
        nonlocal cleaned_up
        try:
            await asyncio.sleep(60)
        finally:
            cleaned_up = True

    asyncio.get_running_loop().call_later(0.05, os.kill, os.getpid(), signal.SIGTERM)
    await asyncio.wait_for(cli._until_stopped(work()), timeout=5)
    assert cleaned_up
