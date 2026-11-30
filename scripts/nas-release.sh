#!/usr/bin/env bash
# Runs on the NAS (M7), called by scripts/deploy.sh over ssh with sudo. Each release is unpacked in
# <HUB_DATA_DIR>/releases/<commit>/; "current" points at the running one and "previous" at the one before.
#   nas-release.sh activate <HUB_DATA_DIR> <commit>   dump the database, build and start <commit>, switch
#   nas-release.sh rollback <HUB_DATA_DIR> [--yes]     go back to "previous"
#   nas-release.sh status   <HUB_DATA_DIR>
set -euo pipefail
umask 077

PROJECT=knowledge-hub
KEEP_RELEASES=3
KEEP_DUMPS=10

die() { echo "nas-release: $*" >&2; exit 1; }
say() { echo "==> $*"; }

action=${1:-}
dir=${2:-}
[[ $dir == /* && -d $dir ]] || die "找不到 HUB_DATA_DIR：$dir"
env_file="$dir/.env"
[[ -f $env_file ]] || die "沒有 $env_file，請先執行 scripts/nas-init.sh"

compose() {  # compose <release dir> args...
    local release=$1; shift
    docker compose -p "$PROJECT" --env-file "$env_file" -f "$release/compose.yaml" -f "$release/compose.prod.yaml" "$@"
}
release_of() { [[ -L $dir/$1 ]] && readlink -f "$dir/$1" || true; }
set_link() {  # name release-dir, as a relative link (releases/<commit>) replaced atomically
    ln -sfn "releases/$(basename "$2")" "$dir/.$1.new" && mv -Tf "$dir/.$1.new" "$dir/$1"
}
port=$(sed -n 's/^HUB_PORT=//p' "$env_file" | tail -1)
port=${port:-18080}

dump_database() {  # tag
    local running
    running=$(docker ps -q --filter "label=com.docker.compose.project=$PROJECT" --filter "label=com.docker.compose.service=db" --filter status=running)
    if [[ -z $running ]]; then
        say "資料庫沒有在執行，跳過部署前匯出（第一次部署）"
        return
    fi
    local file
    file="$dir/backups/pre-deploy-$(date +%Y%m%d-%H%M%S)-$1.sql.gz"
    say "匯出資料庫到 $file"
    docker exec "$running" sh -ec 'exec pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --no-owner' | gzip > "$file.part"
    mv "$file.part" "$file"
    ls -1t "$dir"/backups/pre-deploy-*.sql.gz 2>/dev/null | tail -n +$((KEEP_DUMPS + 1)) | xargs -r rm --
}

healthy() {
    local attempt
    for ((attempt = 1; attempt <= 30; attempt++)); do
        [[ "$(curl -fsS --max-time 3 "http://127.0.0.1:$port/api/health" 2>/dev/null)" == '{"status":"ok"}' ]] && return 0
        sleep 2
    done
    return 1
}

start() {  # release dir; true when the release is up and healthy
    compose "$1" config -q || return 1
    compose "$1" up -d --build --wait --wait-timeout 300 || return 1
    healthy
}

migrations_in() { (cd "$1/backend" && ls -1 */migrations/[0-9]*.py 2>/dev/null) | sort; }

prune_releases() {
    local keep_current keep_previous
    keep_current=$(release_of current)
    keep_previous=$(release_of previous)
    ls -1dt "$dir"/releases/*/ 2>/dev/null | sed 's:/$::' | tail -n +$((KEEP_RELEASES + 1)) | while read -r old; do
        [[ $old == "$keep_current" || $old == "$keep_previous" ]] && continue
        say "移除舊版本 $(basename "$old")"
        rm -rf -- "$old"
    done
}

case $action in
activate)
    commit=${3:-}
    release="$dir/releases/$commit"
    [[ -n $commit && -f $release/compose.prod.yaml ]] || die "找不到 release：$release"
    old=$(release_of current)
    dump_database "$commit"
    say "建置並啟動 $commit"
    if start "$release"; then
        if [[ -n $old && $old != "$release" ]]; then set_link previous "$old"; fi
        set_link current "$release"
        prune_releases
        say "部署完成：$commit（http://127.0.0.1:$port）"
        exit 0
    fi
    echo "!! $commit 啟動失敗，最近的日誌：" >&2
    compose "$release" logs --tail 60 --no-color >&2 || true
    if [[ -n $old && $old != "$release" ]]; then
        say "改回原本的版本 $(basename "$old")"
        if [[ -n "$(comm -13 <(migrations_in "$old") <(migrations_in "$release"))" ]]; then
            echo "!! 新版本帶有資料庫遷移，可能已經套用一部分；舊版本若無法啟動，請用 backups/ 裡最新的 pre-deploy 匯出還原（還原前先確認資料）。" >&2
        fi
        start "$old" || die "原本的版本也無法啟動，請查看日誌"
        say "已恢復 $(basename "$old")"
    fi
    exit 1
    ;;
rollback)
    current=$(release_of current)
    previous=$(release_of previous)
    [[ -n $previous && -d $previous ]] || die "沒有可以回滾的上一個版本"
    added=$(comm -13 <(migrations_in "$previous") <(migrations_in "$current"))
    if [[ -n $added ]]; then
        echo "!! 目前的版本比上一版多了這些資料庫遷移：" >&2
        echo "$added" | sed 's/^/   /' >&2
        echo "   回滾程式不會還原資料庫。舊程式遇到新的資料表結構可能出錯；需要的話用 backups/ 裡的 pre-deploy 匯出還原（還原前先確認資料）。" >&2
        [[ ${3:-} == --yes ]] || die "確認要繼續的話，加上 --yes 再執行一次"
    fi
    dump_database "rollback-$(basename "$current")"
    say "回滾到 $(basename "$previous")"
    start "$previous" || die "$(basename "$previous") 無法啟動，請查看日誌"
    set_link previous "$current"
    set_link current "$previous"
    say "回滾完成：$(basename "$previous")"
    ;;
status)
    echo "current:  $(basename "$(release_of current)" 2>/dev/null)"
    echo "previous: $(basename "$(release_of previous)" 2>/dev/null)"
    echo "releases: $(ls -1t "$dir/releases" 2>/dev/null | tr '\n' ' ')"
    echo "dumps:    $(ls -1 "$dir"/backups/pre-deploy-*.sql.gz 2>/dev/null | wc -l)"
    current=$(release_of current)
    [[ -n $current ]] && compose "$current" ps --format 'table {{.Service}}\t{{.Status}}'
    ;;
*)
    die "用法：nas-release.sh activate|rollback|status <HUB_DATA_DIR> ..."
    ;;
esac
