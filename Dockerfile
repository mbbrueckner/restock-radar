FROM python:3.13-slim

COPY --from=ghcr.io/astral-sh/uv:0.13.9 /uv /usr/local/bin/uv

# DISPLAY is the virtual screen that docker-entrypoint.sh starts.
# HOME must be writable for any user id, see `user:` in compose.yaml.
ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright \
    RADAR_DATA_DIR=/data \
    PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    DISPLAY=:99 \
    HOME=/tmp \
    PATH=/app/.venv/bin:$PATH

WORKDIR /app

# Dependencies and Firefox come first: they rarely change and take the longest.
# Playwright's own Node.js needs libatomic1.
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project --no-cache \
    && apt-get update && apt-get install -y --no-install-recommends libatomic1 xvfb \
    && playwright install --with-deps firefox \
    && rm -rf /var/lib/apt/lists/*

COPY README.md LICENSE ./
COPY src ./src
RUN uv sync --locked --no-dev --no-editable --no-cache \
    && install -d -o 1000 -g 1000 /data \
    && install -d -m 1777 /tmp/.X11-unix # otherwise Xvfb prints an error

COPY docker-entrypoint.sh /usr/local/bin/

USER 1000:1000
VOLUME /data
ENTRYPOINT ["sh", "/usr/local/bin/docker-entrypoint.sh"]
CMD ["run"]
