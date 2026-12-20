# The HMS application image, used for the monolith now and for each service later.
FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app
COPY pyproject.toml README.md alembic.ini ./
COPY src ./src
COPY migrations ./migrations
RUN pip install .

RUN useradd --system --uid 10001 --no-create-home hms
USER hms

EXPOSE 8000
# Workers are per-process; override the command to change the count or the entry point.
CMD ["uvicorn", "hms.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--workers", "4"]
