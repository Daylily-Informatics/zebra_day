# syntax=docker/dockerfile:1.7
ARG PYTHON_VERSION=3.12

FROM ghcr.io/astral-sh/uv:0.5.30-python${PYTHON_VERSION}-bookworm-slim AS builder

ARG SETUPTOOLS_SCM_PRETEND_VERSION=0.0.0
ENV SETUPTOOLS_SCM_PRETEND_VERSION_FOR_ZEBRA_DAY=${SETUPTOOLS_SCM_PRETEND_VERSION} \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app
RUN sed -i 's|^URIs: http://|URIs: https://|' /etc/apt/sources.list.d/debian.sources \
    && apt-get update \
    && apt-get install -y --no-install-recommends git ca-certificates \
    && rm -rf /var/lib/apt/lists/*
COPY pyproject.toml uv.lock README.md ./
RUN unset SETUPTOOLS_SCM_PRETEND_VERSION && uv sync --frozen --no-dev --no-install-project

COPY config ./config
COPY zebra_day ./zebra_day
# The isolated simulator runs as 1000:1000. A private checkout can supply
# owner-only modes. Share the installed code and assets without write access.
RUN unset SETUPTOOLS_SCM_PRETEND_VERSION && uv sync --frozen --no-dev \
    && chmod -R go=rX /app/.venv /app/zebra_day

FROM python:${PYTHON_VERSION}-slim-bookworm AS runtime

ADD https://www.postgresql.org/media/keys/ACCC4CF8.asc /etc/apt/keyrings/pgdg.asc
ENV PATH="/usr/lib/postgresql/18/bin:$PATH"
RUN chmod 0644 /etc/apt/keyrings/pgdg.asc \
    && sed -i 's|^URIs: http://|URIs: https://|' /etc/apt/sources.list.d/debian.sources \
    && echo 'deb [signed-by=/etc/apt/keyrings/pgdg.asc,B97B0AFCAA1A47F044F244A07FCC7D46ACCC4CF8] https://apt-archive.postgresql.org/pub/repos/apt bookworm-pgdg-archive main' > /etc/apt/sources.list.d/pgdg.list \
    && apt-get update \
    && apt-get install -y --no-install-recommends fonts-dejavu-core libpq5=18.6-1.pgdg12+2 postgresql-client-18=18.6-1.pgdg12+2 \
    && rm -f /etc/apt/sources.list.d/pgdg.list /etc/apt/keyrings/pgdg.asc \
    && rm -rf /var/lib/apt/lists/*

ENV PATH="/app/.venv/bin:${PATH}" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN addgroup --system lsmc && adduser --system --ingroup lsmc --home /app lsmc
WORKDIR /app
COPY --from=builder --chown=lsmc:lsmc /app /app
COPY --chown=lsmc:lsmc docker/entrypoint.sh /entrypoint.sh
RUN chmod 0755 /app /entrypoint.sh
USER lsmc

EXPOSE 8118
ENTRYPOINT ["/entrypoint.sh"]
CMD ["python", "-m", "zebra_day.container_entry"]
