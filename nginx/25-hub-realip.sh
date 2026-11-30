#!/bin/sh
# Runs from the nginx image's entrypoint before nginx starts (M7). On the NAS, deploy/nas/compose.yaml sets
# HUB_REAL_IP_FROM to the project's subnet: cloudflared reaches nginx through Docker's port forwarding, so
# CF-Connecting-IP is trusted only from there and $remote_addr (sent on as X-Hub-Client-IP) becomes the
# visitor's address. Development leaves it unset and nginx keeps the peer address.
set -eu
conf=/etc/nginx/conf.d/realip.conf
if [ -z "${HUB_REAL_IP_FROM:-}" ]; then
    rm -f "$conf"
    exit 0
fi
case $HUB_REAL_IP_FROM in
    *[!0-9A-Fa-f.:/]*) echo "$0: HUB_REAL_IP_FROM must be an address or CIDR, got: $HUB_REAL_IP_FROM" >&2; exit 1 ;;
esac
printf 'set_real_ip_from %s;\nreal_ip_header CF-Connecting-IP;\n' "$HUB_REAL_IP_FROM" > "$conf"
echo "$0: trusting CF-Connecting-IP from $HUB_REAL_IP_FROM"
