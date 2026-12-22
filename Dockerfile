# The HMS application image, used for the monolith now and for each service later.
FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app
# Dependencies first, in a layer that depends only on pyproject.toml, so editing the source
# does not reinstall them. A stub package lets pip resolve and install the dependencies.
COPY pyproject.toml README.md ./
RUN mkdir -p src/hms && touch src/hms/__init__.py \
    && pip install . && pip uninstall -y hms && rm -rf src
COPY alembic.ini alembic_services.ini ./
COPY src ./src
COPY migrations ./migrations
COPY migrations_services ./migrations_services
RUN pip install --no-deps .

RUN useradd --system --uid 10001 --no-create-home hms
USER hms

EXPOSE 8000
# Workers are per-process; override the command to change the count or the entry point.
CMD ["uvicorn", "hms.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--workers", "4"]
