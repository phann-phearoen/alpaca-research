FROM ghcr.io/astral-sh/uv:0.13.14 AS uv
FROM python:3.12.12-slim

COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project --no-editable
COPY src ./src
RUN uv sync --frozen --no-dev --no-editable \
    && useradd --create-home --uid 10001 trader \
    && mkdir -p /app/var \
    && chown trader:trader /app/var
USER trader
ENTRYPOINT ["alpaca-research"]
CMD ["account"]
