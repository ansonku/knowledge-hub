#!/usr/bin/env bash
# Prepare the NAS data folder (M7). Run on the NAS with sudo, from an unpacked release:
#   sudo scripts/nas-init.sh <HUB_DATA_DIR> <public origin>
#   e.g. sudo scripts/nas-init.sh /volume1/docker/<app> https://hub.example.org
# Safe to run again: it only creates what is missing and never touches an existing .env or existing data.
set -euo pipefail
umask 077

die() { echo "nas-init: $*" >&2; exit 1; }

dir=${1:-}
origin=${2:-}
[[ -n $dir && -n $origin ]] || die "用法：sudo scripts/nas-init.sh <HUB_DATA_DIR> <https://公開網址>"
[[ $dir == /* ]] || die "HUB_DATA_DIR 必須是絕對路徑：$dir"
[[ $origin =~ ^https://[A-Za-z0-9.-]+$ ]] || die "公開網址要像 https://hub.example.org（不含路徑和結尾的 /）：$origin"
[[ $EUID -eq 0 ]] || die "請用 sudo 執行"
owner=${SUDO_USER:-root}
command -v openssl >/dev/null || die "找不到 openssl"
example="$(dirname "$0")/../.env.prod.example"
[[ -f $example ]] || die "找不到 .env.prod.example，請在解開的 release 目錄裡執行"

# Container users: postgres:17-alpine runs as 70; the backend runs as hub (999) in group media (2101),
# and nginx reads videos through that group (backend/Dockerfile, nginx/Dockerfile).
make_dir() {  # path mode owner:group, only when missing
    if [[ -d $1 ]]; then echo "已存在：$1"; else install -d -m "$2" -o "${3%:*}" -g "${3#*:}" "$1"; echo "已建立：$1"; fi
}
install -d "$dir"
chmod 755 "$dir"
make_dir "$dir/releases" 755 "$owner:$(id -gn "$owner")"
make_dir "$dir/postgres" 700 70:70
make_dir "$dir/documents" 700 999:2101
make_dir "$dir/documents/videos" 750 999:2101
make_dir "$dir/backups" 700 root:root

env_file="$dir/.env"
if [[ -e $env_file ]]; then
    echo "已存在：$env_file（不變更）"
else
    host=${origin#https://}
    postgres_password=$(openssl rand -hex 32)
    django_secret=$(openssl rand -hex 48)
    mfa_key=$(openssl rand -base64 32 | tr '+/' '-_')
    tmp=$(mktemp "$dir/.env.XXXXXX")
    sed -e "s|^HUB_DATA_DIR=.*|HUB_DATA_DIR=$dir|" \
        -e "s|^POSTGRES_PASSWORD=.*|POSTGRES_PASSWORD=$postgres_password|" \
        -e "s|^DJANGO_SECRET_KEY=.*|DJANGO_SECRET_KEY=$django_secret|" \
        -e "s|^MFA_ENCRYPTION_KEY=.*|MFA_ENCRYPTION_KEY=$mfa_key|" \
        -e "s|^PUBLIC_ORIGIN=.*|PUBLIC_ORIGIN=$origin|" \
        -e "s|^DJANGO_ALLOWED_HOSTS=.*|DJANGO_ALLOWED_HOSTS=$host,localhost,127.0.0.1|" \
        "$example" > "$tmp"
    chown "$owner" "$tmp"
    chmod 600 "$tmp"
    mv -n "$tmp" "$env_file"
    echo "已建立：$env_file（權限 600，密鑰已產生）"
    echo "下一步：編輯 $env_file 填入 SMTP 與 Google OAuth，並把 MFA_ENCRYPTION_KEY 另外安全保存一份。"
fi
