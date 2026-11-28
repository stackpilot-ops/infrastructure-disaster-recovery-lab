# Lab architecture

The disaster recovery workflow uses four Ubuntu VMs on one VirtualBox
host-only network. Vagrant defines the topology and Ansible configures the
application and database. The controller stores backups and runs separate
systemd timers for backup and monitoring. GitLab is optional.

```mermaid
flowchart TB
    Operator["Operator / reviewer"]

    subgraph Network ["VirtualBox host-only network"]
        subgraph Control ["Control / operations · ansible · 192.168.56.5"]
            Ansible["Ansible playbooks"]
            Backup["Backup timer · every 15 min"]
            Store[("Custom-format dumps<br/>and SHA-256 manifests")]
            Monitor["Monitoring timer · every 5 min"]
            Checks["Read-only checks<br/>Freshness and SHA-256 integrity<br/>Backup unit state and disk capacity"]
        end

        subgraph Web ["Application tier"]
            Web1["web1 · 192.168.56.9<br/>Nginx · Gunicorn · Flask"]
            Web2["web2 · 192.168.56.10<br/>Nginx · Gunicorn · Flask"]
        end

        subgraph Database ["Database / recovery · db1 · 192.168.56.11"]
            Live[("dr_demo<br/>Live database · PostgreSQL 14")]
            Drill[("dr_demo_restore_drill<br/>Isolated restore target")]
        end

        GitLab["gitlab · 192.168.56.20<br/>Optional<br/>Outside verified workflow"]
    end

    Operator -->|Runs Ansible| Ansible
    Operator -->|HTTP /healthz and API| Web1
    Operator -->|HTTP /healthz and API| Web2
    Web1 -->|PostgreSQL| Live
    Web2 -->|PostgreSQL| Live
    Backup -->|Ansible runs pg_dump| Live
    Live -->|Dump fetched by Ansible| Store
    Monitor --> Checks
    Checks -->|Verifies newest complete pair| Store
    Store -. Selected dump .-> Drill
    Ansible -. Operator-approved restore .-> Drill
```

## Notes

- Both APIs use `dr_demo_app` to connect to `dr_demo`. PostgreSQL permits
  that database and role pair from the two web nodes over the private
  network. API traffic uses unauthenticated HTTP.
- The backup play connects to db1 with pinned SSH, validates the archive
  catalog and transfer checksum, and publishes the dump and manifest on
  the controller. The independent monitor checks backup and systemd state
  and controller and db1 disk capacity. It uses pinned SSH for the db1
  probe and writes results to the local systemd journal.
- Dashed arrows mark the operator-approved restore. The play verifies the
  selected archive before and after transfer and restores it in one
  transaction. Both APIs continue using `dr_demo`. Retention is a separate,
  read-only comparison.
- All four core VMs share one physical host. Recovery from complete host
  loss is outside the lab's scope. The lab has no off-host replication,
  external alerting, immutable backup storage, configured backup encryption
  at rest, automatic failover, or automated retention deletion.

The diagram reflects the verified lab topology and recovery workflow.
**Full clean-clone rehearsal remains pending.**

[Restore evidence](phase-6-restore-evidence.md) ·
[Monitoring and retention](backup-retention-and-monitoring.md) ·
[Security and limitations](security-and-limitations.md)
