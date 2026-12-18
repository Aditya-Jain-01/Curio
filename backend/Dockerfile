FROM ghcr.io/astral-sh/uv:0.13.1 AS uv
FROM python:3.12-slim-bookworm

COPY --from=uv /uv /usr/local/bin/uv
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 libgomp1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
ENV UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:${PATH}"

COPY pyproject.toml uv.lock README.md ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-dev --no-install-project

COPY backend/ backend/
COPY web/__init__.py web/
COPY web/legacy/ web/legacy/
COPY fixtures/books.json fixtures/books.json
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-dev \
    && useradd --create-home --uid 10001 curio \
    && install -d -o curio -g curio /var/lib/curio/uploads /home/curio/.paddlex

USER curio
EXPOSE 8000
CMD ["uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8000"]
