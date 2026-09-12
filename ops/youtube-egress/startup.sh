#!/bin/bash
set -Eeuo pipefail
umask 022

trap 'printf "youtube-egress startup failed at line %s\n" "$LINENO" >&2' ERR
candidate=
trap 'if [[ -n "$candidate" ]]; then rm -f -- "$candidate"; fi' EXIT

if [[ "$EUID" -ne 0 ]]; then
    printf 'Run youtube-egress startup.sh as root.\n' >&2
    exit 1
fi

source_dir=$(dirname -- "$(readlink -f -- "${BASH_SOURCE[0]}")")
config_source="$source_dir/squid.conf"
[[ -r "$config_source" ]]

if [[ $(dpkg-query -W -f='${Status}' squid 2>/dev/null || true) != 'install ok installed' ]]; then
    # Never let package installation expose its default listener.
    systemctl mask squid.service
    apt-get update
    DEBIAN_FRONTEND=noninteractive apt-get install --yes --no-install-recommends squid
fi

candidate=$(mktemp /etc/squid/squid.conf.XXXXXX)
install -o root -g root -m 0644 -- "$config_source" "$candidate"
/usr/sbin/squid -f "$candidate" -k parse
mv -f -- "$candidate" /etc/squid/squid.conf
candidate=

# Keep the distro unit and log rotation; systemd handles process failures.
install -d -o root -g root -m 0755 /etc/systemd/system/squid.service.d
cat > /etc/systemd/system/squid.service.d/youtube-egress.conf <<'UNIT'
[Unit]
Wants=network-online.target
After=network-online.target

[Service]
Restart=on-failure
RestartSec=5s
UNIT

systemctl unmask squid.service
systemctl daemon-reload
systemctl enable squid.service
systemctl enable --now logrotate.timer
systemctl restart squid.service
systemctl --no-pager --full status squid.service
