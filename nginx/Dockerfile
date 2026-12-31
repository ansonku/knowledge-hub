FROM node:24-alpine AS frontend
WORKDIR /app
COPY frontend/package*.json ./
RUN if [ -f package-lock.json ]; then npm ci; else npm install; fi
COPY frontend/ .
RUN npm run build
# The web clipper for Chrome, offered in 網站設定 and 個人設定.
COPY extension/ /clipper/knowledge-hub-clipper/
RUN apk add --no-cache zip && mkdir dist/downloads && cd /clipper && zip -qr /app/dist/downloads/knowledge-hub-clipper.zip knowledge-hub-clipper

FROM nginx:stable-alpine
COPY nginx/default.conf /etc/nginx/conf.d/default.conf
COPY nginx/frame-guard.conf /etc/nginx/snippets/frame-guard.conf
# Real visitor IP behind cloudflared, only when HUB_REAL_IP_FROM is set (deploy/nas/compose.yaml).
COPY nginx/25-hub-realip.sh /docker-entrypoint.d/25-hub-realip.sh
# Videos are group-readable by "media", which the backend user also belongs to (backend/Dockerfile).
RUN addgroup -S -g 2101 media && addgroup nginx media && chmod 755 /docker-entrypoint.d/25-hub-realip.sh
COPY --from=frontend /app/dist /usr/share/nginx/html
