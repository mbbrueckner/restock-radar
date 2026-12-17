# Restock Radar

Watches events on fanSALE (resale) and optionally Eventim (first sale), and sends a push
message when tickets that match your filters become available. It never buys anything.

It runs on your own computer or server. There is no central service and no account.

## Install with Docker

```sh
mkdir -p restock-radar/data && cd restock-radar
curl -O https://raw.githubusercontent.com/mbbrueckner/restock-radar/main/compose.yaml
printf 'RADAR_UID=%s\nRADAR_GID=%s\n' "$(id -u)" "$(id -g)" > .env   # who owns ./data
docker compose run --rm radar init          # creates data/config.toml
docker compose run --rm radar test-notify
docker compose up -d                        # after adding your events, see below
docker compose logs -f
```

If you see "No permission to access", the `data` folder belongs to another user. Fix it with
`sudo chown -R "$(id -u):$(id -g)" data`.

The shops may refuse rented servers more often than a home connection. Try
`docker compose run --rm radar inspect <url>` there first.

Update with `docker compose pull && docker compose up -d`.

## Install without Docker

Needs [uv](https://docs.astral.sh/uv/) and Git:

```sh
uv tool install git+https://github.com/mbbrueckner/restock-radar
radar install-browser
radar init                                  # prints where the configuration is
radar test-notify
radar run
```

A browser window opens during each check, because the shops refuse browsers
without one. Each page stays open for 6 to 15 seconds and is scrolled a little. On a
server without a screen, use Docker.

## Configure

`radar init` creates a random [ntfy](https://ntfy.sh) topic. Install the ntfy app and
subscribe to it. Then add one block per event to `config.toml`:

```toml
[[watch]]
name = "My concert"
url = "https://www.eventim.de/event/some-concert-12345678/"
sources = ["fansale"]
category = "innenraum"
min_tickets = 2
max_tickets = 4
max_price_per_ticket = 100
```

| Setting | Meaning | Default |
|---|---|---|
| `name` | Shown in messages, must be unique | required |
| `url` | Event link from Eventim or fanSALE; one link covers both shops | required |
| `sources` | Shops to check: `"fansale"`, `"eventim"` or both | `["fansale"]` |
| `category` | Part of the category name, case and punctuation do not matter | any |
| `min_tickets` | Smallest size of a single offer; only fanSALE shows a quantity | 1 |
| `max_tickets` | Largest size of a single offer; only fanSALE shows a quantity | no limit |
| `max_price_per_ticket` | In euros | no limit |

`radar inspect <url>` lists the categories of an event. Offers with an unknown price
always match. If an Eventim category has several prices, the cheapest one counts.

**Eventim is experimental.** It refuses some automated browsers and may refuse this one at
any time. You then get a "Cannot check Eventim" message, and fanSALE keeps being checked.
Do not rely on it alone: also set up Eventim's own ticket alert if your event has one.

Restart after changing the configuration (`docker compose restart`).

Messages can also go to Telegram, Discord, email and many more: put any
[Apprise URL](https://github.com/caronc/apprise/wiki) into `notify.urls`.

## Commands

| Command | Purpose |
|---|---|
| `radar init` | Create the configuration |
| `radar inspect <url>` | Show categories and current offers |
| `radar test-notify` | Send a test message |
| `radar check` | Check once |
| `radar run` | Keep checking |
| `radar install-browser` | Download Firefox (not needed with Docker) |

## When a check fails

"Cannot check" means that the availability is unknown, not that the event is sold out.
While the problem lasts, you are reminded about once a day.

If a shop refuses access, Restock Radar stays away for 30 minutes, then longer each time,
up to 6 hours. It uses an ordinary Firefox window and does not disguise itself, use proxies
or solve captchas. Please also read the shops' terms of use on automated access.

"Restock Radar has stopped" means that Firefox could not start, so nothing is checked.

## Develop

```sh
uv sync
uv run playwright install firefox    # otherwise the browser tests are skipped
uv run pytest
uv run mypy                          # type check
uv run ruff check --fix              # lint
uv run ruff format
```

Build and try the Docker image with
`docker build -t ghcr.io/mbbrueckner/restock-radar . && docker compose up`.

To release, raise the version with `uv version --bump minor`, commit it, and push a tag
with the same number, such as `v0.2.0`. GitHub then tests and publishes the image.

To add a shop, see `src/restock_radar/sources/base.py`.
