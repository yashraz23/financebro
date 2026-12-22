# API image for Render (SPEC §11). Build from the REPO ROOT so brand.json is included:
#   docker build -f apps/api/Dockerfile -t api .
FROM python:3.13-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv

COPY --from=ghcr.io/astral-sh/uv:0.12.12 /uv /usr/local/bin/uv

WORKDIR /srv/apps/api
# Dependencies first (cached), then the code. No dev tools in the image.
COPY apps/api/pyproject.toml apps/api/uv.lock apps/api/.python-version ./
RUN uv sync --locked --no-dev --no-install-project

COPY brand.json /srv/brand.json
COPY apps/api/ /srv/apps/api/

RUN useradd --create-home --uid 10001 app
USER app

ENV PATH="/opt/venv/bin:$PATH" ENV=production
EXPOSE 8000
# Access logs stay off: request lines can carry ids, and SPEC §9 says never log user data.
CMD ["sh", "-c", "uvicorn main:app --host 0.0.0.0 --port ${PORT:-8000} --no-access-log --proxy-headers"]
