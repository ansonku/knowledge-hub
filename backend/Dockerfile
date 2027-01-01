FROM python:3.13-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 RUFF_CACHE_DIR=/tmp/ruff-cache
WORKDIR /app
# poppler reads the text of PDF documents (documents/pdf.py); its data package holds the Chinese, Japanese and Korean maps.
# M7a: pg_dump and psql for backups, the same major version as the postgres:17 service.
RUN apt-get update && apt-get install -y --no-install-recommends postgresql-client-17 poppler-utils poppler-data && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && groupadd --system --gid 2101 media && useradd --system --uid 999 --gid media hub \
    && install -d -m 0700 -o hub /tmp/hub-mail /var/lib/knowledge-hub/documents /srv/deploy /srv/deploy/documents /srv/deploy/backups /srv/deploy/backups/site /srv/deploy/state /var/lib/knowledge-hub/state
COPY . .
# The commit this image was built from (CI passes it); every backup records it.
ARG REVISION=""
ENV HUB_REVISION=$REVISION
USER hub
CMD ["sh", "-ec", "python manage.py migrate --noinput && python manage.py prepare_setup && python manage.py prepare_video_storage && python manage.py createcachetable && python manage.py index_document_search && python manage.py finish_document_deletions && { python manage.py collect_unused_images || true; } && exec gunicorn hub.wsgi:application --bind 0.0.0.0:8000 --timeout 300"]
