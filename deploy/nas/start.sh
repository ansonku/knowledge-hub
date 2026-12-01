#!/usr/bin/env bash
# Knowledge Hub on a NAS (M7). Keep this file next to compose.yaml and run it with sudo:
#   sudo ./start.sh          install on the first run; afterwards dump the database, pull and restart
#   sudo ./start.sh status   version, services and recent deployments
#   sudo ./start.sh stop     stop the services (data stays in the folders)
#   sudo ./start.sh backup | backup-list | backup-delete NAME   site backups (docs/docs/BACKUP_PLAN.md)
# Roll back by setting HUB_VERSION in .env to an earlier sha-... from backups/deploy-history.log.
# Safe to run again: it never overwrites .env or existing data.
set -euo pipefail
umask 077

here=$(cd "$(dirname "$(readlink -f "$0")")" && pwd)
cd "$here"

die() { echo "start.sh: $*" >&2; exit 1; }
say() { echo "==> $*"; }

KEEP_DUMPS=10
MIN_COMPOSE=2.24.4
history="backups/deploy-history.log"

[[ -f compose.yaml ]] || die "compose.yaml 要和 start.sh 放在同一個資料夾"
[[ $EUID -eq 0 ]] || die "請用 sudo 執行：sudo ./start.sh"
command -v docker >/dev/null || die "找不到 docker"
command -v curl >/dev/null || die "找不到 curl"
compose_version=$(docker compose version --short 2>/dev/null | sed 's/^v//') || die "找不到 docker compose（需要 v$MIN_COMPOSE 以上）"
[[ $(printf '%s\n%s\n' "$MIN_COMPOSE" "$compose_version" | sort -V | head -1) == "$MIN_COMPOSE" ]] \
    || die "docker compose $compose_version 太舊，需要 v$MIN_COMPOSE 以上"

compose() { docker compose --project-directory "$here" -f "$here/compose.yaml" "$@"; }
env_value() { sed -n "s/^$1=//p" .env 2>/dev/null | tail -1; }

random_hex() {  # bytes
    if command -v openssl >/dev/null; then openssl rand -hex "$1"; else head -c "$1" /dev/urandom | od -An -tx1 | tr -d ' \n'; fi
}
fernet_key() {  # 32 random bytes, URL-safe base64, as cryptography.fernet expects
    if command -v openssl >/dev/null; then openssl rand -base64 32; else head -c 32 /dev/urandom | base64; fi | tr '+/' '-_'
}

prepare_folders() {
    # Container users: postgres:17-alpine runs as 70; the backend runs as hub (999) in group media (2101),
    # and nginx reads videos through that group.
    local path mode owner
    while read -r path mode owner; do
        if [[ ! -d $path ]]; then
            install -d -m "$mode" -o "${owner%:*}" -g "${owner#*:}" "$path"
            say "已建立 $path/"
        fi
    done <<'EOF'
postgres 700 70:70
documents 700 999:2101
documents/videos 750 999:2101
backups 711 0:0
backups/site 700 999:2101
EOF
    # M7a: the backup service (uid 999) passes through backups/ to backups/site/; the rest stays root's.
    chmod 711 backups
}

write_env() {
    local origin=${HUB_PUBLIC_ORIGIN:-}
    if [[ -z $origin ]]; then
        [[ -t 0 ]] || die "第一次執行要提供公開網址：在終端機執行，或設定 HUB_PUBLIC_ORIGIN"
        read -r -p "公開網址（例如 https://hub.example.org）: " origin
    fi
    [[ $origin =~ ^https://[A-Za-z0-9.-]+$ ]] || die "公開網址要像 https://hub.example.org（不含路徑和結尾的 /）：$origin"
    local host=${origin#https://} tmp
    tmp=$(mktemp .env.XXXXXX)
    cat > "$tmp" <<EOF
# Knowledge Hub settings for deploy/nas/compose.yaml, written by start.sh. Keep this file private (600).
# Image version: main follows the latest build; sha-<commit> pins one (see backups/deploy-history.log).
HUB_VERSION=${HUB_VERSION:-main}
HUB_PORT=${HUB_PORT:-18080}
# Must not overlap another Docker network on this host (sudo docker network inspect ...).
HUB_SUBNET=${HUB_SUBNET:-172.31.250.0/24}

POSTGRES_DB=hub
POSTGRES_USER=hub
POSTGRES_PASSWORD=$(random_hex 32)
DJANGO_SECRET_KEY=$(random_hex 48)
# Encrypts two-factor secrets. Keep a copy somewhere safe: without it every authenticator must be reset.
MFA_ENCRYPTION_KEY=$(fernet_key)

PUBLIC_ORIGIN=$origin
# The public host plus localhost, which start.sh uses for the health check.
DJANGO_ALLOWED_HOSTS=$host,localhost,127.0.0.1

# Email for invitations and password resets. Without SMTP_HOST, mail is not sent.
SMTP_HOST=
SMTP_PORT=587
SMTP_USERNAME=
SMTP_PASSWORD=
SMTP_USE_TLS=true
SMTP_FROM_EMAIL=

# Google sign-in (optional). Add $origin/accounts/google/login/callback/ as a redirect URI.
GOOGLE_CLIENT_ID=
GOOGLE_CLIENT_SECRET=

DOCUMENT_MAX_BATCH=20
EOF
    chown "${SUDO_UID:-0}:${SUDO_GID:-0}" "$tmp"
    chmod 600 "$tmp"
    mv -n "$tmp" .env
    say "已建立 .env（權限 600，密鑰已產生）"
    echo "    請另外安全保存 .env 裡的 MFA_ENCRYPTION_KEY；SMTP 與 Google 登入可以之後再填，填好再執行一次 start.sh。"
}

prepare_env() {
    if [[ ! -e .env ]]; then
        write_env
        return
    fi
    chmod 600 .env
    if ! grep -q '^HUB_VERSION=' .env; then  # .env from before the image-based setup
        printf '\n# Image version: main follows the latest build; sha-<commit> pins one.\nHUB_VERSION=main\n' >> .env
        say "已在 .env 補上 HUB_VERSION=main"
    fi
}

dump_database() {
    [[ -n "$(compose ps --status running -q db 2>/dev/null)" ]] || { say "資料庫沒有在執行，跳過更新前的匯出"; return; }
    local file
    file="backups/pre-deploy-$(date +%Y%m%d-%H%M%S).sql.gz"
    say "匯出資料庫到 $file"
    compose exec -T db sh -ec 'exec pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --no-owner' | gzip > "$file.part"
    mv "$file.part" "$file"
    ls -1t backups/pre-deploy-*.sql.gz | tail -n +$((KEEP_DUMPS + 1)) | xargs -r rm --
}

healthy() {
    local port attempt
    port=$(env_value HUB_PORT)
    for ((attempt = 1; attempt <= 30; attempt++)); do
        [[ "$(curl -fsS --max-time 3 "http://127.0.0.1:${port:-18080}/api/health" 2>/dev/null)" == '{"status":"ok"}' ]] && return 0
        sleep 2
    done
    return 1
}

running_revision() {
    local container
    container=$(compose ps -q backend 2>/dev/null)
    [[ -n $container ]] || return 0
    docker inspect --format '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$container" 2>/dev/null | cut -c1-12 || true
}

last_good() { [[ -f $history ]] || return 0; awk '$2 == "ok" {line=$0} END {print line}' "$history"; }

start() {
    prepare_folders
    prepare_env
    local version previous
    version=${HUB_VERSION:-$(env_value HUB_VERSION)}
    previous=$(last_good)
    dump_database
    if [[ ${KM_NO_PULL:-} != 1 ]]; then
        say "下載映像檔（HUB_VERSION=$version）"
        compose pull || die "下載映像檔失敗，目前的服務沒有變動。請確認 HUB_VERSION=$version 存在（main 或 sha-<commit>），以及 GitHub 上的兩個 GHCR 套件已設為公開（registry 回應 denied 通常是這兩個原因）。"
    fi
    say "啟動"
    if compose up -d --wait --wait-timeout 300 && healthy; then
        local revision digest
        revision=$(running_revision)
        digest=$(docker image inspect --format '{{index .RepoDigests 0}}' "$(compose config --images | grep backend)" 2>/dev/null || true)
        printf '%s ok HUB_VERSION=%s revision=%s %s\n' "$(date '+%Y-%m-%dT%H:%M:%S%z')" "$version" "${revision:-?}" "$digest" >> "$history"
        say "完成：HUB_VERSION=$version，commit ${revision:-未知}"
        return
    fi
    printf '%s failed HUB_VERSION=%s\n' "$(date '+%Y-%m-%dT%H:%M:%S%z')" "$version" >> "$history"
    echo "!! 啟動失敗，最近的日誌：" >&2
    compose logs --tail 60 --no-color >&2 || true
    if [[ -n $previous ]]; then
        echo "!! 上一次成功的部署：$previous" >&2
        echo "   要回滾的話，把 .env 的 HUB_VERSION 改成 sha-<上面那一版的 revision>，再執行 sudo ./start.sh。" >&2
        echo "   新版本若帶有資料庫遷移，換回舊程式不會還原資料庫；需要時用 backups/ 的匯出還原（還原前先確認資料）。" >&2
    fi
    exit 1
}

# ---- M7a: backups (docs/docs/BACKUP_PLAN.md) -------------------------------------------------------------
# The backup service does the work, the same code as the admin pages' button; these only add what needs root.

backup_run() {
    [[ -n "$(compose ps --status running -q backup 2>/dev/null)" ]] \
        || die "backup 服務沒有在執行。請先執行 sudo ./start.sh（compose.yaml 要是包含 backup 服務的版本）。"
    compose exec -T backup python manage.py backup "$@"
}

backup_list() {
    backup_run list
    local dumps kept
    dumps=$(ls -1t backups/pre-deploy-*.sql.gz 2>/dev/null || true)
    if [[ -n $dumps ]]; then
        echo "更新前的資料庫匯出：backups/pre-deploy-*.sql.gz 共 $(wc -l <<<"$dumps") 份，最新 $(head -1 <<<"$dumps" | sed 's/.*pre-deploy-//; s/\.sql\.gz$//')"
    fi
    for kept in documents.before-restore-*/; do
        [[ -d $kept ]] && echo "還原前保留的檔案：$kept"
    done
    return 0
}

backup_delete() {
    local name=$1 typed
    [[ $name =~ ^(full|pre-restore)-[0-9]{8}-[0-9]{6}$ ]] \
        || die "用法：sudo ./start.sh backup-delete <備份名稱>（名稱用 sudo ./start.sh backup-list 查看）"
    backup_run info "$name"
    [[ -t 0 ]] || die "刪除要在終端機執行，才能輸入名稱確認"
    echo
    read -r -p "刪除後無法復原。輸入備份名稱確認：" typed
    [[ $typed == "$name" ]] || die "名稱不相符，沒有刪除"
    backup_run delete "$name"
}

case ${1:-start} in
start) start ;;
status)
    echo "HUB_VERSION: $(env_value HUB_VERSION)"
    echo "commit:      $(running_revision)"
    compose ps --format 'table {{.Service}}\t{{.Status}}'
    echo "最近的部署："
    tail -n 5 "$history" 2>/dev/null || echo "（還沒有紀錄）"
    ;;
stop) compose down ;;
backup) backup_run create ;;
backup-list) backup_list ;;
backup-delete) backup_delete "${2:-}" ;;
*) die "用法：sudo ./start.sh [start|status|stop|backup|backup-list|backup-delete <名稱>]" ;;
esac
