#!/usr/bin/env bash
# Knowledge Hub on a NAS (M7). Keep this file next to compose.yaml and run it with sudo:
#   sudo ./start.sh          install on the first run; afterwards dump the database, pull and restart
#   sudo ./start.sh code     show the link for the first-run setup again (only while it is not finished)
#   sudo ./start.sh status   version, services and recent deployments
#   sudo ./start.sh stop     stop the services (data stays in the folders)
#   sudo ./start.sh backup | backup-list | backup-delete NAME | backup-restore NAME   site backups (docs/docs/BACKUP_PLAN.md)
#   sudo ./start.sh backup-export NAME FOLDER | backup-import FILE.tar   carry one backup off the NAS and back
#   sudo ./start.sh reset    empty the site and reopen the setup wizard (docs/docs/RESET_RESTORE_PLAN.md)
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

# The project name is fixed in compose.yaml, so running a copy of this script in another folder would take over the
# running site's containers and start them on that folder's empty data. Stop before creating anything.
# `status` and `stop` stay available everywhere: neither touches data, and stop is the way out after moving the folder.
check_folder() {
    local folders other
    folders=$(docker ps -a --filter "label=com.docker.compose.project=${COMPOSE_PROJECT_NAME:-knowledge-hub}" \
        --format '{{.Label "com.docker.compose.project.working_dir"}}') || die "無法查詢 Docker 容器，什麼都沒有變更"
    while read -r other; do
        [[ -z $other || $other == "$here" || $other -ef $here ]] && continue
        echo "start.sh: Knowledge Hub 已經在另一個資料夾安裝，什麼都沒有變更。" >&2
        echo "  目前的資料夾：$here" >&2
        echo "  網站的資料夾：$other" >&2
        echo "  更新或管理網站，請到那個資料夾執行：cd '$other' && sudo ./start.sh" >&2
        echo "  如果是刻意把整個資料夾搬到這裡（postgres/、documents/、.env 都在），先執行 sudo ./start.sh stop，再執行一次。" >&2
        exit 1
    done <<<"$folders"
}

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
state 700 999:2101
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
    # Not the sign-ins of AI tools: importing an old dump must not bring back one stopped since (backups.storage.EMPTIED).
    compose exec -T db sh -ec 'exec pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --no-owner \
        --exclude-table-data=public.allauth_idp_oidc_token' | gzip > "$file.part"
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

# The first-run setup's address with its code, or nothing once an administrator exists. The code goes after the #,
# which browsers keep to themselves: it reaches no server and no log.
setup_link() {
    local code
    code=$(compose exec -T backend cat /var/lib/knowledge-hub/documents/setup-code.txt </dev/null 2>/dev/null | tr -d '\r\n' || true)
    [[ $code =~ ^[A-Z0-9]{4}-[A-Z0-9]{4}-[A-Z0-9]{4}$ ]] || return 0
    echo "$(env_value PUBLIC_ORIGIN)/setup/#code=$code"
}

show_setup_link() {
    local link
    link=$(setup_link)
    [[ -n $link ]] || return 1
    echo "    請用這個連結完成首次設定（拿到連結的人就能成為管理員，不要轉傳）："
    echo "    $link"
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
    # Not in the middle of a backup: the update restarts the backup service.
    take_backup_lock
    dump_database
    if [[ ${KM_NO_PULL:-} != 1 ]]; then
        say "下載映像檔（HUB_VERSION=$version）"
        local pull_log
        pull_log=$(mktemp)
        if ! compose pull 2>&1 | tee "$pull_log"; then
            if grep -q 'no matching manifest' "$pull_log"; then
                rm -f "$pull_log"
                die "下載映像檔失敗，目前的服務沒有變動。HUB_VERSION=$version 沒有這台主機架構（$(uname -m)）的映像檔：只支援 x86-64（amd64）與 ARM64（aarch64），較早的 sha-… 版本只有 amd64。"
            fi
            rm -f "$pull_log"
            die "下載映像檔失敗，目前的服務沒有變動。請確認 HUB_VERSION=$version 存在（main 或 sha-<commit>），以及 GitHub 上的 GHCR 套件（backend、nginx、ai）都已設為公開（registry 回應 denied 通常是這兩個原因）。"
        fi
        rm -f "$pull_log"
    fi
    say "啟動"
    release_backup_lock
    if compose up -d --wait --wait-timeout 300 && healthy; then
        local revision digest
        revision=$(running_revision)
        digest=$(docker image inspect --format '{{index .RepoDigests 0}}' "$(compose config --images | grep backend)" 2>/dev/null || true)
        printf '%s ok HUB_VERSION=%s revision=%s %s\n' "$(date '+%Y-%m-%dT%H:%M:%S%z')" "$version" "${revision:-?}" "$digest" >> "$history"
        say "完成：HUB_VERSION=$version，commit ${revision:-未知}"
        show_setup_link || true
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
    compose exec -T backup python manage.py backup "$@" </dev/null
}

backup_list() {
    backup_run list
    local dumps kept
    dumps=$(ls -1t backups/pre-deploy-*.sql.gz 2>/dev/null || true)
    if [[ -n $dumps ]]; then
        echo "更新前的資料庫匯出：backups/pre-deploy-*.sql.gz 共 $(wc -l <<<"$dumps") 份，最新 $(head -1 <<<"$dumps" | sed 's/.*pre-deploy-//; s/\.sql\.gz$//')"
    fi
    for kept in documents.before-restore-*/ documents.before-reset-*/; do
        [[ -d $kept ]] && echo "還原或重設前保留的檔案：$kept"
    done
    return 0
}

# Ask for the exact text before doing something that cannot be undone. Reads stdin, so a script can pipe it.
confirm() {  # prompt expected
    local typed
    echo
    read -r -p "$1" typed || die "沒有輸入確認，什麼都沒有變更"
    [[ $typed == "$2" ]] || die "輸入的「$typed」和「$2」不相符，什麼都沒有變更"
}

backup_delete() {
    local name=$1
    [[ $name =~ ^(full|pre-restore|pre-reset)-[0-9]{8}-[0-9]{6}$ ]] \
        || die "用法：sudo ./start.sh backup-delete <備份名稱>（名稱用 sudo ./start.sh backup-list 查看）"
    backup_run info "$name"
    confirm "刪除後無法復原。輸入備份名稱確認：" "$name"
    backup_run delete "$name"
}

# The lock the backup service holds while it makes or deletes a backup (backups.storage.exclusive).
take_backup_lock() {
    command -v flock >/dev/null || { echo "（找不到 flock，略過等待備份完成）"; return 0; }
    [[ -d backups/site ]] || return 0
    # The backup service (uid 999) opens it too, so it must not be created as root's.
    [[ -e backups/site/.lock ]] || install -m 600 -o 999 -g 2101 /dev/null backups/site/.lock
    exec 9>>backups/site/.lock
    if ! flock -n 9; then
        say "等待進行中的備份或刪除完成…"
        flock -w 1800 9 || die "等了 30 分鐘，備份或刪除還沒有完成；請稍後再試"
    fi
}
release_backup_lock() { exec 9>&- 2>/dev/null || true; }

restore_failed() {
    # A failing command inside a pipeline trips the trap in its subshell too; report once, from the script itself.
    [[ $BASHPID == "$$" ]] || exit 1
    trap - ERR
    local op=${op_label:-還原}
    echo "!! ${op}在「$restore_step」這一步失敗。" >&2
    if [[ -n ${restore_kept:-} && -d $restore_kept ]]; then
        rm -rf documents.restoring
        [[ -d documents ]] && mv documents documents.restoring
        mv "$restore_kept" documents && echo "   documents/ 已換回${op}前的檔案。" >&2
    fi
    if [[ -n ${restore_pre:-} ]]; then
        echo "   ${op}前的狀態存成 $restore_pre。資料庫可能已經換掉一半，要回到${op}前請執行：" >&2
        echo "   sudo ./start.sh backup-restore $restore_pre" >&2
    elif [[ $op == 重設 ]]; then
        echo "   這次重設沒有先備份；資料庫可能已經清空。" >&2
    fi
    echo "   網站可能停著；上面的指令會自動啟動，或執行 sudo ./start.sh。" >&2
    exit 1
}

backup_restore() {
    local target=${1:-} mode label stamp output missing extra
    if [[ $target =~ ^(full|pre-restore|pre-reset)-[0-9]{8}-[0-9]{6}$ ]]; then
        mode=full
    elif [[ $target =~ ^(\./)?backups/pre-deploy-[0-9]{8}-[0-9]{6}\.sql\.gz$ ]]; then
        mode=database; target=${target#./}
    else
        die "用法：sudo ./start.sh backup-restore <備份名稱>（sudo ./start.sh backup-list 查看），或 backup-restore backups/pre-deploy-<時間>.sql.gz 只還原資料庫"
    fi
    if [[ -z "$(compose ps --status running -q backup 2>/dev/null)" ]]; then
        say "服務沒有在執行，先啟動"
        compose up -d --wait --wait-timeout 300 || die "無法啟動服務，請先解決上面的問題"
    fi

    if [[ $mode == full ]]; then
        say "檢查備份 $target"
        backup_run check "$target" || die "這份備份不能用來還原，原因見上面；什麼都沒有變更"
        backup_run info "$target"
        label=$target
        echo
        echo "還原會把網站換回這份備份當時的樣子：資料庫和所有文件、圖片、影片。"
    else
        [[ -f $target ]] || die "找不到 $target"
        gzip -t "$target" 2>/dev/null || die "$target 不是完整的 gzip 檔，不能用來還原"
        label=$(basename "$target")
        echo "只還原資料庫：$target"
        echo "documents/ 不變；之後新增的檔案會變成沒有資料庫紀錄的檔案，check_document_storage 會列出來。"
        echo "通常搭配把 .env 的 HUB_VERSION 改回更新前的版本（見 backups/deploy-history.log）。"
    fi
    echo "備份之後新增的文件、成員和設定都會消失，所有人要重新登入。還原前會先自動備份目前的狀態。"
    confirm "輸入「$label」確認還原：" "$label"

    stamp=$(date +%Y%m%d-%H%M%S)
    op_label=還原 restore_pre="" restore_kept=""
    set -o errtrace
    trap restore_failed ERR

    restore_step="備份目前的狀態"
    local protect=()
    [[ $mode == full ]] && protect=(--protect "$target")
    output=$(backup_run create --source pre_restore "${protect[@]}" | tee /dev/stderr)
    restore_pre=$(sed -n 's/^完成：//p' <<<"$output")
    [[ -n $restore_pre ]]

    restore_step="停止網站"
    say "停止網站"
    compose stop nginx backend backup
    take_backup_lock

    restore_step="還原資料庫"
    say "還原資料庫"
    compose exec -T db sh -ec 'psql -q -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d postgres \
        -c "DROP DATABASE IF EXISTS \"$POSTGRES_DB\" WITH (FORCE)" -c "CREATE DATABASE \"$POSTGRES_DB\""'
    if [[ $mode == full ]]; then
        gunzip -c "backups/site/$target/db.sql.gz"
    else
        gunzip -c "$target"
    fi | compose exec -T db sh -ec 'exec psql -q -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"' >/dev/null

    if [[ $mode == full ]]; then
        restore_step="換回檔案"
        say "換回檔案（目前的 documents/ 改名成 documents.before-restore-$stamp/）"
        restore_kept="documents.before-restore-$stamp"
        mv documents "$restore_kept"
        if ! cp -al "backups/site/$target/documents" documents 2>/dev/null; then
            rm -rf documents
            cp -a "backups/site/$target/documents" documents
        fi
        chown 999:2101 documents
        chmod 700 documents
    fi
    release_backup_lock

    restore_step="啟動網站"
    say "啟動網站"
    prepare_folders
    compose up -d --wait --wait-timeout 300
    healthy
    trap - ERR
    set +o errtrace

    say "檢查檔案和資料庫是否一致"
    output=$(compose exec -T backend python manage.py check_document_storage 2>&1 </dev/null) || true
    missing=$(grep -c '^Missing:' <<<"$output" || true)
    extra=$(grep -c '^Unreferenced:' <<<"$output" || true)
    printf '%s restore %s pre-restore=%s\n' "$(date '+%Y-%m-%dT%H:%M:%S%z')" "$target" "$restore_pre" >> "$history"

    say "還原完成：$target"
    echo "    缺少的檔案 $missing 個，沒有資料庫紀錄的檔案 $extra 個。"
    [[ $missing == 0 ]] || echo "    !! 有檔案缺少：在主機上執行 sudo docker compose exec backend python manage.py check_document_storage 查看是哪些。"
    [[ $extra == 0 ]] || echo "    多出的檔案無害；要移到隔離區，執行 sudo docker compose exec backend python manage.py check_document_storage --quarantine"
    echo "    還原前的狀態：$restore_pre（要回到還原前：sudo ./start.sh backup-restore $restore_pre）"
    if [[ -n $restore_kept ]]; then
        echo "    還原前的檔案保留在 $restore_kept/，確認網站正常後可以刪除：sudo rm -rf $restore_kept"
    fi
}

# ---- Export and import (docs/docs/BACKUP_PLAN.md, 匯出與匯入) ------------------------------------------------
# One backup as a plain tar: the database dump is gzip already and pictures and videos are compressed, so gzip
# would only cost time. The tar holds password hashes and encrypted two-factor secrets: root's, mode 600.

backup_name_re='^(full|pre-restore|pre-reset)-[0-9]{8}-[0-9]{6}$'

# Bytes free on the file system holding $1.
free_bytes() { df -PB1 "$1" | awk 'NR == 2 {print $4}'; }
human() { numfmt --to=iec --suffix=B --format=%.1f "$1" 2>/dev/null || echo "$1 bytes"; }

# backup check, accepting a backup newer than this code (exit 3) with the warning it already printed.
check_backup() {  # name
    local status=0
    backup_run check "$1" || status=$?
    [[ $status == 0 || $status == 3 ]] || return 1
    return 0
}

backup_export() {
    local name=${1:-} dest=${2:-} file size free expected count
    [[ $name =~ $backup_name_re && -n $dest ]] \
        || die "用法：sudo ./start.sh backup-export <備份名稱> <目的資料夾>（名稱用 sudo ./start.sh backup-list 查看）"
    [[ -d $dest ]] || die "找不到資料夾 $dest；USB 或另一顆硬碟要先掛載好"
    dest=$(cd "$dest" && pwd -P)
    case "$dest/" in
        "$(cd backups && pwd -P)/"*) die "目的資料夾不能在 backups/ 裡面；請選 NAS 以外的磁碟或掛載點" ;;
    esac
    file="$dest/knowledge-hub-$name.tar"
    [[ ! -e $file && ! -e $file.part ]] || die "$file 已經存在；要重新匯出請先刪除或改名"

    say "檢查備份 $name"
    check_backup "$name" || die "這份備份不完整，不能匯出；原因見上面"
    take_backup_lock
    [[ -d backups/site/$name ]] || die "備份 $name 在檢查之後被刪除了"
    size=$(du -sb "backups/site/$name" | cut -f1)
    free=$(free_bytes "$dest")
    (( free > size + size / 100 + 64 * 1024 * 1024 )) \
        || die "$dest 剩餘 $(human "$free")，這份備份約 $(human "$size")，空間不夠"
    expected=$(sed -n 's/^ *"files": \([0-9][0-9]*\).*/\1/p' "backups/site/$name/manifest.json" | head -1)
    [[ -n $expected ]] || die "讀不到 $name/manifest.json 的檔案數"

    say "打包到 $file（約 $(human "$size")）"
    if ! tar -C backups/site --numeric-owner --hard-dereference --exclude="$name/imported.json" \
            -cf "$file.part" "$name"; then
        rm -f "$file.part"
        die "打包失敗，什麼都沒有留下；原因見上面"
    fi
    release_backup_lock

    say "確認打包結果"
    # Everything but folders: manifest.json, db.sql.gz and the files under documents/.
    count=$(tar -tf "$file.part" | grep -vc '/$' || true)
    if [[ $count != $((expected + 2)) ]]; then
        rm -f "$file.part"
        die "打包結果有 $count 個檔案，應該是 $((expected + 2)) 個；已刪除，請再試一次"
    fi
    mv "$file.part" "$file"
    (cd "$dest" && sha256sum "knowledge-hub-$name.tar") > "$file.sha256.part"
    mv "$file.sha256.part" "$file.sha256"
    say "匯出完成"
    echo "    $file"
    echo "    $(human "$(stat -c %s "$file")")，SHA-256 存在 $file.sha256"
    echo "    裡面有密碼雜湊和加密過的雙因素密鑰，請放在安全的地方。.env 另外保存，不要放在一起。"
    echo "    放回 NAS 或另一台主機：sudo ./start.sh backup-import $file"
}

backup_import() {
    local file=${1:-} name names types expected actual size free min part status=0
    [[ -n $file ]] || die "用法：sudo ./start.sh backup-import <knowledge-hub-….tar>"
    [[ -f $file ]] || die "找不到 $file"
    file=$(readlink -f "$file")

    if [[ -f $file.sha256 ]]; then
        say "核對 SHA-256"
        expected=$(awk 'NR == 1 {print $1}' "$file.sha256")
        actual=$(sha256sum "$file" | cut -d' ' -f1)
        [[ $expected == "$actual" ]] || die "$file 的 SHA-256 和 $file.sha256 不符，檔案可能不完整或被改過；什麼都沒有變更"
    else
        echo "（找不到 $file.sha256，略過整個檔案的核對；之後仍會檢查資料庫匯出的 SHA-256 與檔案數）"
    fi

    say "檢查內容"
    names=$(tar -tf "$file" 2>/dev/null) || die "$file 不是完整的 tar 檔；什麼都沒有變更"
    name=$(sed 's|/.*||' <<<"$names" | sort -u)
    [[ $(wc -l <<<"$name") == 1 && $name =~ $backup_name_re ]] \
        || die "這不是 backup-export 匯出的備份：最上層應該只有一個備份資料夾；什麼都沒有變更"
    ! grep -qE '(^/|(^|/)\.\.(/|$))' <<<"$names" || die "tar 裡有絕對路徑或 ..，拒絕匯入；什麼都沒有變更"
    types=$(tar -tvf "$file" | cut -c1 | sort -u | tr -d '\n')
    [[ $types =~ ^[-d]+$ ]] || die "tar 裡有連結或特殊檔案，拒絕匯入；什麼都沒有變更"
    grep -qx "$name/manifest.json" <<<"$names" && grep -qx "$name/db.sql.gz" <<<"$names" \
        || die "tar 裡缺少 manifest.json 或 db.sql.gz；什麼都沒有變更"
    [[ ! -e backups/site/$name ]] || die "已經有 $name 這份備份；要換成這個檔案，先 sudo ./start.sh backup-delete $name"

    [[ -n "$(compose ps --status running -q backup 2>/dev/null)" ]] \
        || die "backup 服務沒有在執行。請先執行 sudo ./start.sh。"
    take_backup_lock
    size=$(stat -c %s "$file")
    free=$(free_bytes backups/site)
    min=$(env_value UPLOAD_MIN_FREE_BYTES); min=${min:-$((2 * 1024 * 1024 * 1024))}
    (( free > size + min )) \
        || die "磁碟剩餘 $(human "$free")；匯入約 $(human "$size")，之後還要留 $(human "$min") 給網站使用"

    say "放進 backups/site/$name"
    # A .part folder left by an interruption is removed when the backup service next starts.
    part="backups/site/$name.part"
    rm -rf "$part"
    install -d -m 700 -o 999 -g 2101 "$part"
    if ! tar -C "$part" --strip-components=1 --numeric-owner --no-overwrite-dir -xf "$file" "$name"; then
        rm -rf "$part"
        die "解開失敗，什麼都沒有留下；原因見上面"
    fi
    rm -f "$part/imported.json"
    chown -R 999:2101 "$part"
    chmod -R u+rwX,o-rwx,ug-s,-t "$part"
    chmod 700 "$part"
    mv "$part" "backups/site/$name"

    say "登記並檢查"
    if ! backup_run adopt "$name" --file "$(basename "$file")" || ! check_backup "$name"; then
        rm -rf "backups/site/$name"
        backup_run list >/dev/null 2>&1 || true
        die "$name 不完整，已移除；原因見上面"
    fi
    release_backup_lock
    backup_run info "$name"
    say "匯入完成：$name"
    echo "    匯入的備份不算在保留份數裡，也不會自動刪除；不需要時：sudo ./start.sh backup-delete $name"
    echo "    還原：管理中心「維護與備份」的「還原」、首次設定精靈的「從備份還原」，或 sudo ./start.sh backup-restore $name"
}

# ---- M7c: reset (docs/docs/RESET_RESTORE_PLAN.md) ---------------------------------------------------------
# Back up when there is room, empty the database and documents/, start: the setup wizard then offers restoring a
# backup (any of them, the pre-reset one first) or starting a new site.

site_reset() {
    local host stamp output rc skip=""
    host=$(env_value PUBLIC_ORIGIN); host=${host#*://}
    [[ -n $host ]] || die "找不到 .env 的 PUBLIC_ORIGIN"
    if [[ -z "$(compose ps --status running -q backup 2>/dev/null)" ]]; then
        say "服務沒有在執行，先啟動"
        compose up -d --wait --wait-timeout 300 || die "無法啟動服務，請先解決上面的問題"
    fi
    echo "重設會把網站回到剛安裝好的狀態，然後開啟首次設定精靈。"
    echo "  清掉：所有帳號、文件、版本、圖片、影片、集合、標籤、公開文章、網站設定、稽核紀錄"
    echo "  保留：backups/ 裡的所有備份與匯出、.env、程式版本"
    echo "重設後在精靈可以選「從備份還原」換回任一份備份，或「建立新的網站」重新開始。"
    say "檢查磁碟空間"
    if backup_run space; then
        echo "重設前會先自動備份目前的狀態（pre-reset）。"
    else
        rc=$?
        [[ $rc == 4 ]] || die "無法檢查磁碟空間，什麼都沒有變更"
        echo "!! 空間不夠備份，這次會跳過重設前的備份：重設後就無法回到現在的狀態，之前的備份仍然保留。"
        echo "   要保留目前的資料，請先清出空間或用 sudo ./start.sh backup-delete 刪除不需要的備份。"
        confirm "要不備份直接重設，輸入 skip-backup：" "skip-backup"
        skip=1
    fi
    confirm "輸入網站網址「$host」確認重設：" "$host"

    stamp=$(date +%Y%m%d-%H%M%S)
    op_label=重設 restore_pre="" restore_kept=""
    set -o errtrace
    trap restore_failed ERR

    if [[ -z $skip ]]; then
        restore_step="備份目前的狀態"
        output=$(backup_run create --source pre_reset | tee /dev/stderr)
        restore_pre=$(sed -n 's/^完成：//p' <<<"$output")
        [[ -n $restore_pre ]]
    fi

    restore_step="停止網站"
    say "停止網站"
    compose stop nginx backend backup
    take_backup_lock

    restore_step="清空資料庫"
    say "清空資料庫"
    compose exec -T db sh -ec 'psql -q -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d postgres \
        -c "DROP DATABASE IF EXISTS \"$POSTGRES_DB\" WITH (FORCE)" -c "CREATE DATABASE \"$POSTGRES_DB\""' </dev/null

    restore_step="清空檔案"
    say "清空檔案（目前的 documents/ 改名成 documents.before-reset-$stamp/）"
    restore_kept="documents.before-reset-$stamp"
    mv documents "$restore_kept"
    install -d -m 700 -o 999 -g 2101 documents
    release_backup_lock

    restore_step="啟動網站"
    say "啟動網站"
    prepare_folders
    compose up -d --wait --wait-timeout 300
    healthy
    trap - ERR
    set +o errtrace

    printf '%s reset pre-reset=%s\n' "$(date '+%Y-%m-%dT%H:%M:%S%z')" "${restore_pre:-none}" >> "$history"

    say "重設完成"
    show_setup_link || echo "    打開 $(env_value PUBLIC_ORIGIN)/ 進入首次設定精靈。"
    if [[ -n $restore_pre ]]; then
        echo "    重設前的狀態：$restore_pre（在精靈選「從備份還原」，或執行 sudo ./start.sh backup-restore $restore_pre）"
    else
        echo "    這次沒有重設前的備份。"
    fi
    echo "    重設前的檔案保留在 $restore_kept/；確認不需要後可以刪除：sudo rm -rf $restore_kept"
}

case ${1:-start} in
status | stop) ;;
*) check_folder ;;
esac

case ${1:-start} in
start) start ;;
status)
    echo "HUB_VERSION: $(env_value HUB_VERSION)"
    echo "commit:      $(running_revision)"
    compose ps --format 'table {{.Service}}\t{{.Status}}'
    echo "最近的部署："
    tail -n 5 "$history" 2>/dev/null || echo "（還沒有紀錄）"
    ;;
code)
    [[ -n "$(compose ps --status running -q backend 2>/dev/null)" ]] || die "網站沒有在執行。請先執行 sudo ./start.sh"
    show_setup_link || echo "首次設定已經完成，沒有設定碼。"
    ;;
stop) compose down ;;
backup) backup_run create ;;
backup-list) backup_list ;;
backup-delete) backup_delete "${2:-}" ;;
backup-restore) backup_restore "${2:-}" ;;
backup-export) backup_export "${2:-}" "${3:-}" ;;
backup-import) backup_import "${2:-}" ;;
reset) site_reset ;;
*) die "用法：sudo ./start.sh [start|code|status|stop|backup|backup-list|backup-delete <名稱>|backup-restore <名稱>|backup-export <名稱> <資料夾>|backup-import <檔案>|reset]" ;;
esac
