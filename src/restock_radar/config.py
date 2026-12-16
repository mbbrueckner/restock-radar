"""Loads and validates config.toml."""

import os
import secrets
import tomllib
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from .models import EventRef

SourceName = Literal["eventim", "fansale"]

# Lower bound for the pause between checks, so that nobody hammers the shops.
MIN_PAUSE_MINUTES = 3

TEMPLATE = """\
# Restock Radar configuration

[notify]
# Where to send messages. Install the ntfy app and subscribe to the topic below.
# Anyone who knows the topic name can read along, so keep the random part.
# Telegram, Discord, email and more: https://github.com/caronc/apprise/wiki
urls = ["ntfy://{topic}"]

[schedule]
# Random pause between two rounds of checks, in minutes (at least {min_pause}).
min_minutes = 5
max_minutes = 10

# Add one [[watch]] block per event. `radar inspect <url>` lists the categories.
#
# [[watch]]
# name = "My concert"
# url = "https://www.eventim.de/event/some-concert-12345678/"
# sources = ["fansale"]              # add "eventim" for the first sale (experimental)
# category = "innenraum"             # part of the category name; leave out for any
# min_tickets = 2                    # size of one offer; fanSALE only,
# max_tickets = 4                    # because Eventim shows no quantity
# max_price_per_ticket = 100
"""


class ConfigError(Exception):
    """The configuration is missing or invalid. The text is meant for the user."""


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Notify(_Model):
    urls: Annotated[list[str], Field(min_length=1)]


class Schedule(_Model):
    min_minutes: Annotated[float, Field(ge=MIN_PAUSE_MINUTES)] = 5
    max_minutes: float = 10

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        if self.max_minutes < self.min_minutes:
            raise ValueError("max_minutes must not be smaller than min_minutes")
        return self


class Watch(_Model):
    name: Annotated[str, Field(min_length=1)]
    url: str
    sources: Annotated[list[SourceName], Field(min_length=1)] = ["fansale"]
    category: Annotated[str, Field(min_length=1)] | None = None
    min_tickets: Annotated[int, Field(ge=1)] = 1
    max_tickets: int | None = None
    max_price_per_ticket: Annotated[Decimal, Field(gt=0)] | None = None

    @field_validator("url")
    @classmethod
    def _is_event(cls, url: str) -> str:
        EventRef.from_url(url)
        return url

    @model_validator(mode="after")
    def _ticket_range(self) -> Self:
        if self.max_tickets is not None and self.max_tickets < self.min_tickets:
            raise ValueError("max_tickets must not be smaller than min_tickets")
        return self

    @property
    def event(self) -> EventRef:
        return EventRef.from_url(self.url)


class Config(_Model):
    notify: Notify
    schedule: Schedule = Schedule()
    watches: Annotated[list[Watch], Field(alias="watch")] = []

    @model_validator(mode="after")
    def _unique_names(self) -> Self:
        names = [watch.name for watch in self.watches]
        if len(names) != len(set(names)):
            raise ValueError("every watch needs its own name")
        return self


def load(path: Path) -> Config:
    try:
        return Config.model_validate(tomllib.loads(path.read_text(encoding="utf-8")))
    except FileNotFoundError:
        raise ConfigError(f"{path} does not exist. Create it with: radar init") from None
    except PermissionError:
        raise _no_permission(path) from None
    except tomllib.TOMLDecodeError as error:
        raise ConfigError(f"{path} is not valid TOML: {error}") from None
    except ValidationError as error:
        lines = [
            f"  {'.'.join(map(str, item['loc'])) or 'config'}: {item['msg']}"
            for item in error.errors()
        ]
        raise ConfigError("\n".join([f"{path} has problems:", *lines])) from None


def create(path: Path) -> str:
    """Write a starter config and return its random ntfy topic. Never overwrites."""
    topic = f"restock-radar-{secrets.token_hex(8)}"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        # Notification URLs can contain passwords: readable by the owner only.
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        raise ConfigError(f"{path} already exists, leaving it unchanged") from None
    except PermissionError:
        raise _no_permission(path) from None
    with open(descriptor, "w", encoding="utf-8") as file:
        file.write(TEMPLATE.format(topic=topic, min_pause=MIN_PAUSE_MINUTES))
    return topic


def _no_permission(path: Path) -> ConfigError:
    return ConfigError(
        f"No permission to access {path}. With Docker, the data folder must belong to the "
        "user ID in the .env file, see the installation steps in the README."
    )
