#!/bin/sh
set -eu
cd /opt/homelab/monitoring
free=$(df -Pk / | awk 'NR==2 {print $4}')
if [ "$free" -lt 1572864 ]; then
    wal=$(du -sk /var/lib/docker/volumes/monitoring_prometheus-data/_data/wal | cut -f1)
    if [ "$wal" -gt 2097152 ] && [ -n "$(docker compose ps -q --status running prometheus)" ]; then
        logger -p daemon.crit 'Monitoring disk below 1.5 GiB and WAL above 2 GiB. Stopping Prometheus pending recovery.'
        docker compose stop -t 90 prometheus
    fi
fi
