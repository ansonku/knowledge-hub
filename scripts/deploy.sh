#!/usr/bin/env bash
# Deploy a committed version to the NAS (M7). Runs on the dev machine; the NAS needs no git.
#   scripts/deploy.sh [commit]           deploy HEAD (default) or the given commit
#   scripts/deploy.sh --init <origin>    first time: send HEAD and run nas-init.sh, e.g. --init https://hub.example.org
#   scripts/deploy.sh --rollback [--yes] go back to the previous release
#   scripts/deploy.sh --status
# Settings come from the environment or ~/.config/km-deploy.env (kept outside the repo):
#   KM_NAS_DIR   HUB_DATA_DIR on the NAS, required
#   KM_NAS       ssh destination, e.g. ssh://user@203.0.113.9:2222 or an ~/.ssh/config alias. When it is not
#                set, the script asks for it and offers the last address that worked (the NAS IP may change);
#                typing only a new IP keeps the user and port of the last one.
set -euo pipefail
cd "$(dirname "$0")/.."

die() { echo "deploy: $*" >&2; exit 1; }
say() { echo "==> $*"; }

config=${KM_DEPLOY_CONFIG:-$HOME/.config/km-deploy.env}
# shellcheck source=/dev/null
[[ -f $config ]] && source "$config"
dir=${KM_NAS_DIR:-}
[[ $dir == /* ]] || die "請設定 KM_NAS_DIR（NAS 上的 HUB_DATA_DIR，絕對路徑），可以寫在 $config"
sudo_cmd=${KM_SUDO-sudo}

last_file=${KM_DEPLOY_LAST:-${XDG_STATE_HOME:-$HOME/.local/state}/km-deploy/last-nas}
nas=${KM_NAS:-}
asked=
if [[ -z $nas ]]; then
    [[ -t 0 ]] || die "請設定 KM_NAS（例如 ssh://帳號@IP:埠），或在終端機執行讓腳本詢問"
    last=$(cat "$last_file" 2>/dev/null || true)
    read -r -p "NAS 位址（ssh://帳號@IP:埠）${last:+ [Enter 沿用 $last，或只輸入新的 IP]}: " answer
    if [[ -z $answer ]]; then
        nas=$last
    elif [[ $answer != *[@:/]* && $last =~ ^(ssh://[^@/]+@)[^:/]+(:[0-9]+)?$ ]]; then
        nas="${BASH_REMATCH[1]}$answer${BASH_REMATCH[2]}"  # only the host changed
    else
        nas=$answer
    fi
    [[ -n $nas ]] || die "沒有輸入 NAS 位址"
    asked=1
fi

# One ssh connection for the whole run, so the ssh password (if any) is asked once.
control="${XDG_RUNTIME_DIR:-/tmp}/km-deploy-%C"
read -r -a ssh_cmd <<< "${KM_SSH:-ssh}"
ssh_cmd+=(-o ControlMaster=auto -o "ControlPath=$control" -o ControlPersist=120 -o ServerAliveInterval=30 -o ConnectTimeout=10)
remote() { "${ssh_cmd[@]}" "$nas" "$@"; }
say "連線到 $nas"
remote true || die "連不上 $nas"
if [[ -n $asked ]]; then  # remember it only once it worked
    mkdir -p "$(dirname "$last_file")"
    (umask 077; printf '%s\n' "$nas" > "$last_file")
fi
remote_tty() { "${ssh_cmd[@]}" -t "$nas" "$@"; }
q() { printf '%q' "$1"; }

send() {  # commit: unpack it into releases/<commit>/ unless it is already there
    local commit=$1 release="$dir/releases/$1"
    if remote "test -f $(q "$release/compose.prod.yaml")"; then
        say "NAS 上已經有 $commit，不重新傳送"
        return
    fi
    say "傳送 $commit 到 $nas"
    git archive --format=tar "$commit" | gzip -c | remote "set -e; umask 022; tmp=\$(mktemp -d $(q "$dir/releases")/.incoming-XXXXXX); tar -xzf - -C \"\$tmp\"; chmod 755 \"\$tmp\"; mv -T \"\$tmp\" $(q "$release")"
}

case ${1:-} in
--status)
    remote_tty "$sudo_cmd bash $(q "$dir/current/scripts/nas-release.sh") status $(q "$dir")"
    ;;
--rollback)
    remote_tty "$sudo_cmd bash $(q "$dir/current/scripts/nas-release.sh") rollback $(q "$dir") ${2:-}"
    ;;
--init)
    origin=${2:-}
    [[ -n $origin ]] || die "用法：scripts/deploy.sh --init https://公開網址"
    commit=$(git rev-parse --short=12 HEAD)
    remote "test -d $(q "$dir")" || die "NAS 上沒有 $dir，請先建立"
    # releases/ does not exist yet: send to a temporary folder, run nas-init.sh from it, then file it.
    tmp=$(remote "mktemp -d")
    git archive --format=tar HEAD | gzip -c | remote "tar -xzf - -C $(q "$tmp")"
    remote_tty "$sudo_cmd bash $(q "$tmp/scripts/nas-init.sh") $(q "$dir") $(q "$origin")"
    remote "rm -rf $(q "$tmp")"
    say "初始化完成。到 NAS 上編輯 $dir/.env 填入 SMTP 與 Google OAuth，再執行 scripts/deploy.sh 部署 $commit"
    ;;
-*)
    die "不認得的選項：$1"
    ;;
*)
    ref=${1:-HEAD}
    if [[ $ref == HEAD && -n "$(git status --porcelain)" ]]; then
        die "工作區有未 commit 的變更；部署的是 commit，請先 commit 或 stash"
    fi
    commit=$(git rev-parse --short=12 "$ref^{commit}") || die "找不到 commit：$ref"
    remote "test -f $(q "$dir/.env")" || die "NAS 上沒有 $dir/.env，請先執行 scripts/deploy.sh --init https://公開網址"
    send "$commit"
    remote_tty "$sudo_cmd bash $(q "$dir/releases/$commit/scripts/nas-release.sh") activate $(q "$dir") $(q "$commit")"
    ;;
esac
