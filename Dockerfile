# hishob "prod" image: the app only. Your data, .env and rules.local.toml are never copied in (see .dockerignore);
# compose.yaml mounts them at run time.
FROM python:3.13-slim-bookworm
COPY --from=ghcr.io/astral-sh/uv:0.12.5 /uv /bin/uv

ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH="/opt/venv/bin:$PATH" PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    MPLCONFIGDIR=/tmp/matplotlib HISHOB_IN_CONTAINER=1

WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY rules.toml README.md LICENSE ./
COPY examples/rules.demo.toml ./examples/
COPY hishob ./hishob

RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin hishob
USER hishob
EXPOSE 8000
HEALTHCHECK --interval=60s --timeout=5s --start-period=20s \
  CMD python -c "import urllib.request as u; u.urlopen(u.Request('http://127.0.0.1:8000/', headers={'Host': '127.0.0.1'}), timeout=4)"
CMD ["python", "-m", "hishob", "serve", "--db", "/data/hishob.db", "--env", "/config/.env", "--port", "8000"]
