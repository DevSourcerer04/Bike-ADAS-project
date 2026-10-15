#!/usr/bin/env bash
# One-time setup, run as: sudo bash ~/bike_adas/install-service.sh
set -euo pipefail

if [[ $EUID -ne 0 ]]; then
    echo "Run with: sudo bash /home/bikepi/bike_adas/install-service.sh" >&2
    exit 1
fi

PROJECT_DIR=/home/bikepi/bike_adas
if [[ ! -f "$PROJECT_DIR/bike-adas.service" || ! -f "$PROJECT_DIR/record.sh" ]]; then
    echo "Copy the package files into $PROJECT_DIR first." >&2
    exit 1
fi

install -m 0644 "$PROJECT_DIR/bike-adas.service" /etc/systemd/system/bike-adas.service
systemctl daemon-reload
systemctl start bike-adas.service
echo "Started a 10-minute run. Status: sudo systemctl status bike-adas --no-pager"
echo "Logs: sudo journalctl -u bike-adas -f"
echo "Stop early: sudo systemctl stop bike-adas"
echo "Future runs: sudo systemctl start bike-adas"
