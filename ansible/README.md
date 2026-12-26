# Ansible

Configuration of the Proxmox host and every LXC, and deployment of the Docker stacks.

| Role | Hosts | Does |
| --- | --- | --- |
| `base` | all | Base packages, timezone, automatic security updates, optional SSH hardening |
| `node_exporter` | all | `prometheus-node-exporter` on :9100 for Prometheus |
| `docker` | `docker_hosts` | Docker Engine and the Compose plugin from the official repository |
| `alloy` | `log_shippers` | Grafana Alloy: systemd journal and Docker logs to Loki |

`playbooks/deploy-stacks.yml` copies the projects listed in each host's `compose_projects` from `stacks/` to `/opt/homelab/` and runs `docker compose up` for each. Override files such as `compose.vaapi.yml` go in `compose_files`, per stack:

```yaml
jellyfin:
  ansible_host: 10.10.10.15
  compose_projects: [jellyfin]
  compose_files: {jellyfin: [compose.yml, compose.vaapi.yml]}
```

Alloy runs only where it is worth its memory: the host and the guests with Docker. The small single-service containers (Pi-hole, Navidrome, Samba, Tailscale) are covered by node-exporter metrics and HTTP probes.

```bash
ansible-galaxy collection install -r requirements.yml
cp inventory/hosts.example.yml inventory/hosts.yml
ansible-playbook playbooks/site.yml --check --diff   # dry run first
ansible-playbook playbooks/site.yml
ansible-playbook playbooks/site.yml --limit jellyfin # one guest
```

The monitoring endpoint is defined by `monitoring_address` in the inventory
(currently `10.10.10.14`). Both `loki_url` and `otel_endpoint` derive from it.
Update these variables in a private `inventory/hosts.yml` too if you use one.
`playbooks/vps-telemetry.yml` updates the OTLP endpoint in the existing
schedule-parser systemd drop-in and restarts the application only on changes.
It requires schedule-parser and its `otel.conf` to already be installed.
The schedule dashboard derives performance metrics from Tempo span metrics;
the application's direct OTLP metrics exporter can remain disabled.

## Routine maintenance

From the repository root, run `./update --check` to simulate package upgrades
from cached indexes, check Compose and query live service endpoints.
Run `./update` to refresh APT indexes, apply upgrades without package removals,
deploy the local Compose projects, pull their configured tags, then verify HTTP.
The wrapper uses the private inventory and accepts standard Ansible flags.
Use `./update --limit monitoring` for one machine. The final LAN checks run
only when pve is selected. Production changes run one host at a time.
Hosts with less than 768 MiB available or an unhealthy capacity threshold
stop the preflight. Reboots remain manual.

The scope is the inventory (including the external VPS), plus Debian packages
on the AdGuard guest via pct on pve. This does not change pinned versions,
perform OS release upgrades, or self-update standalone vendor binaries.
The existing Glance dashboard is selected via GLANCE_CONFIG in the remote
.env. Keep private .env files and runtime directories outside the local stacks.
For initial provisioning and role changes use playbooks/site.yml separately.
