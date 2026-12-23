# Offline image: runs the full check (lint, types, tests, smoke, fake runs, gate) with no network and no API key.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

RUN apt-get update \
    && apt-get install -y --no-install-recommends make \
    && rm -rf /var/lib/apt/lists/*

RUN useradd --create-home --uid 10001 harness
WORKDIR /app

COPY pyproject.toml README.md LICENSE ./
COPY src ./src
RUN pip install -e '.[dev]'

COPY cases ./cases
COPY fakes ./fakes
COPY policies ./policies
COPY baselines ./baselines
COPY tests ./tests
COPY scripts ./scripts
COPY promptfoo ./promptfoo
COPY Makefile ./

RUN chown -R harness:harness /app
USER harness

# The venv-less image uses the system interpreter.
ENV PY=python
CMD ["make", "check"]
