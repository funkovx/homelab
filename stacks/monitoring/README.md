# Monitoring

Metrics, service checks and logs for the whole lab, in one LXC (`monitoring`, 10.10.10.14, 2 vCPU, 2 GB).

```mermaid
flowchart LR
    subgraph guests[Proxmox host and every LXC]
        ne[node-exporter :9100]
        alloy[Grafana Alloy]
    end
    pveapi[Proxmox API] --> pvex[pve-exporter]
    services[Immich, Navidrome, Jellyfin, ...] --> bb[blackbox-exporter]
    ne --> prom[Prometheus]
    pvex --> prom
    bb --> prom
    alloy -->|journal + Docker logs| loki[Loki]
    prom --> grafana[Grafana]
    loki --> grafana
```

| Component | What it does |
| --- | --- |
| Prometheus | Scrapes every 30 s, keeps 3 days (2 GB size threshold), evaluates the [alert rules](prometheus/rules/alerts.yml) |
| pve-exporter | Status, CPU, memory, disk and network of every LXC and VM through the Proxmox API |
| node-exporter | Host-level metrics on the Proxmox node and inside each LXC (installed by Ansible) |
| blackbox-exporter | HTTP checks of every service on the LAN |
| Loki | Logs from the systemd journal and Docker, shipped by Grafana Alloy, kept 7 days |
| Grafana | Provisioned dashboards: **Homelab overview**, **Logs** and **Schedule parser** (nginx logs of the public VPS) |

Every container has a memory limit, since the whole host has 10 GB.

## Deploy

1. Create the LXC:

   ```bash
   pct create 112 data:vztmpl/debian-12-standard_<version>_amd64.tar.zst \
     --hostname monitoring --cores 2 --memory 2048 --swap 512 \
     --rootfs local-lvm:16 --unprivileged 1 --features nesting=1,keyctl=1 \
     --net0 name=eth0,bridge=vmbr0,firewall=1,ip=10.10.10.14/24,gw=10.10.10.1 \
     --onboot 1 --ssh-public-keys ~/.ssh/authorized_keys
   pct start 112
   ```

2. Create a read-only API token on the Proxmox host:

   ```bash
   pveum user add prometheus@pve
   pveum aclmod / -user prometheus@pve -role PVEAuditor
   pveum user token add prometheus@pve monitoring --privsep 0
   ```

3. Run Ansible from [`ansible/`](../../ansible). The first run installs everything, copies the stack to `/opt/homelab/monitoring` and stops, asking for the secrets. On the LXC:

   ```bash
   cd /opt/homelab/monitoring
   cp .env.example .env   # token and Grafana password
   ```

   Then run the playbook again: `ansible-playbook playbooks/site.yml --limit monitoring`.

Grafana is on `:3000`, Prometheus on `:9090`. The dashboards are under **Homelab**.

## Alerts

| Alert | Fires when |
| --- | --- |
| TargetDown | A scrape target is unreachable for 5 minutes |
| ServiceDown | A service stops answering HTTP checks for 3 minutes |
| GuestStopped | A guest marked "start on boot" is not running |
| HostHighCpu | CPU stays above 90% for 15 minutes |
| HostLowMemory | Less than 10% of the host memory is available |
| HostSwapping | The host keeps swapping pages out |
| GuestMemoryHigh | A guest uses over 95% of its memory limit |
| DiskAlmostFull / GuestDiskAlmostFull | A filesystem or an LXC root disk is over 90% full |

Alerts show up in Prometheus and on the overview dashboard.

## Beszel

The Beszel hub ([`stacks/beszel`](../beszel)) runs in the same LXC as a quick glance at the host and the public VPS. When moving it from the old VM, copy its `beszel_data` folder along so the existing agents keep their keys.

![Beszel](../../docs/img/beszel.png)

## Router and DNS metrics

The **Network & DNS** dashboard, the `network-dns` alerts and the local archive need a
separate collector for the MikroTik router and AdGuard. It runs on the monitoring guest
as `/opt/homelab-metrics/collector.py`, serves metrics on port 9788 and writes
`/var/lib/homelab-metrics/state.json`. It is not part of this repository. Without it the
dashboard stays empty, the `network-dns` target is down, `MonitoringArchiveStale` fires
and the archive timer is not installed.

## Local archive

Tempo keeps 24 hours. The Docker local driver rotates three 10 MiB files per service.
The Prometheus size threshold cannot cap a broken WAL. On hosts with the router
collector, deploy-stacks installs monitoring-archive.timer. It checks disk space
every minute and stops Prometheus when free space falls below 1.5 GiB and the
WAL exceeds 2 GiB. Check the journal and back up the stopped volume before
repair. After recovery run docker compose up -d in the monitoring directory.

The timer needs Python 3, node-exporter's Debian textfile directory and
/var/lib/homelab-metrics/state.json. It reads ether1 lifetime totals from
the existing collector, which handles router reboots. In
/var/lib/monitoring-archive/history.sqlite, wan holds Moscow daily deltas
indefinitely. Gaps over five minutes are separate intervals in gaps.
The rollup table stores selected infrastructure series (see archive/archive.py)
as min, max, weighted mean and sample count for 5 minutes (30 days)
and 1 hour (365 days). Epoch timestamps mark interval starts.
Dashboard range queries use the automatic data source described below. No external notifications
are configured by this stack. Check systemctl status monitoring-archive.timer
and journalctl -u monitoring-archive.service on the monitoring guest.

## Automatic Grafana history

The archive-auto data source serves dashboard range queries through archive-reader
on the private Compose network. Up to and including 72 hours it forwards PromQL
to Prometheus. Longer selections read 5-minute results from history.sqlite.
Over 30 days it uses hourly means (sums for schedule-parser call counts) and
the latest partial hour. Current-value queries, logs and traces keep their
original sources. Missing observations remain gaps.

The archive timer evaluates the expressions in archive/queries.json at 5-minute
boundaries with 5-minute rate windows. Results are stored in chart_series and
chart. When changing a dashboard query, update its matching key in queries.json.
Use a new key if the meaning changes. The trailing PromQL comment contains
the key and Grafana's selected duration in seconds. The reader needs no public
port and mounts the archive read-only. Check the timer and docker compose logs
archive-reader for the selected source. Restart archive-reader after code changes.
