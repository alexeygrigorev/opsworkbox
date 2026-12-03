FROM ghcr.io/astral-sh/uv:0.13.6 AS uv
FROM python:3.12-slim-bookworm

COPY --from=uv /uv /usr/local/bin/uv
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 UV_PYTHON_DOWNLOADS=never UV_LINK_MODE=copy
WORKDIR /app

COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev

COPY config/ config/
COPY work/ work/
COPY manage.py .
COPY deploy/run_recurring.py deploy/
RUN install -d -o 10001 -g 10001 -m 0700 /data \
    && DJANGO_DEBUG=1 .venv/bin/python manage.py collectstatic --noinput

ENV PATH="/app/.venv/bin:$PATH"
USER 10001:10001
EXPOSE 8743
