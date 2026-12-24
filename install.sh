#!/bin/sh
set -eu

if [ "$(id -u)" -ne 0 ]; then
    echo "Run this installer with sudo: sudo ./install.sh" >&2
    exit 1
fi

SOURCE_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)

if ! getent passwd radio >/dev/null 2>&1; then
    echo "The radio service account does not exist; install ka9q-radio first." >&2
    exit 1
fi

install -d -m 0755 /opt/hfdl-dashboard /opt/hfdl-dashboard/web
install -m 0755 "$SOURCE_DIR/hfdl_dashboard.py" /opt/hfdl-dashboard/hfdl_dashboard.py
cp -a "$SOURCE_DIR/web/." /opt/hfdl-dashboard/web/
install -d -o radio -g radio -m 0775 /var/lib/hfdl-dashboard

if [ ! -e /etc/hfdl-dashboard.json ]; then
    install -m 0644 "$SOURCE_DIR/config.example.json" /etc/hfdl-dashboard.json
    echo "Created /etc/hfdl-dashboard.json"
else
    echo "Preserved existing /etc/hfdl-dashboard.json"
fi

install -m 0644 "$SOURCE_DIR/systemd/hfdl-dashboard.service" /etc/systemd/system/hfdl-dashboard.service
systemctl daemon-reload
systemctl enable --now hfdl-dashboard.service

echo
systemctl --no-pager --full status hfdl-dashboard.service | sed -n '1,16p'
echo
echo "Dashboard installed. Open http://$(hostname -I | awk '{print $1}'):8088"
echo "This installer did not change radiod or its configuration."
