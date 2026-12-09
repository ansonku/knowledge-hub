# The ai service (docs/docs/AI_SERVICE_PLAN.md): computes only, keeps nothing but downloaded models.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 AI_MODELS=/models
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
 && groupadd --system --gid 999 ai && useradd --system --uid 999 --gid ai --no-create-home ai \
 && mkdir /models && chown ai:ai /models
COPY app ./app
COPY tests ./tests
USER ai
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=4s --retries=6 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3)"
CMD ["python", "-m", "app.server"]
