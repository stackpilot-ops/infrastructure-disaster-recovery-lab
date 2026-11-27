# Lab architecture

The verified DR workflow uses four Ubuntu VMs on one VirtualBox host-only
network. Vagrant defines the VMs and addresses. Ansible configures the web
nodes and PostgreSQL and installs the backup units. The controller has a
separately installed monitoring service and timer. The optional GitLab VM
is outside the verified workflow.

~~~mermaid
flowchart LR
  U["Lab client"]
  subgraph Host["One VirtualBox host"]
    W1["web1 · 192.168.56.9<br/>Nginx → Gunicorn → Flask"]
    W2["web2 · 192.168.56.10<br/>Nginx → Gunicorn → Flask"]
    subgraph DB["db1 · 192.168.56.11 · PostgreSQL 14"]
      Live[("dr_demo · live API data")]
      Drill[("dr_demo_restore_drill")]
    end
    subgraph Controller["ansible · 192.168.56.5"]
      Timer["Backup timer · every 15 min"]
      Store[("Archives and SHA-256 manifests")]
      Monitor["Monitoring timer and service · every 5 min"]
      Journal[("Local systemd journal")]
      Retention["Operator-run retention dry-run"]
    end
    W1 -->|PostgreSQL| Live
    W2 -->|PostgreSQL| Live
    Timer -->|Ansible runs pg_dump on db1| Live
    Live -->|Archive fetched by Ansible| Store
    Store -.->|Operator-approved isolated restore| Drill
    Monitor -->|Reads the newest complete pair| Store
    Monitor -->|Reads backup unit state| Timer
    Monitor -->|Pinned SSH capacity probe| DB
    Monitor -->|Check result| Journal
    Retention -->|Reads and verifies pairs| Store
  end
  U -->|HTTP| W1
  U -->|HTTP| W2
~~~

## Data flow and controls

1. Both API instances use `dr_demo_app` to access `dr_demo`. PostgreSQL
   permits the DR database and role pair from web1 and web2 on the private
   network.
2. Every 15 minutes, the controller uses a pinned db1 host key to run the
   backup play. It validates the archive catalog and transfer checksum, then
   publishes private archive and manifest files on the controller.
3. Every five minutes, a separate controller timer starts the read-only
   monitor. It checks the newest complete pair, freshness, backup unit
   state, and disk capacity. Its db1 probe uses pinned SSH and its results
   stay in the local journal. The operator can separately run retention
   inventory against all complete pairs.
4. The restore play checks the selected archive on the controller and
   after transfer. With operator approval, it restores into a fresh
   database on db1 in one transaction. Both APIs continue using the live
   database.
5. The controller and db1 share a physical host. VM-level backup separation
   and database-level restore isolation leave complete host loss outside
   the recovery scope.

See the [restore evidence](phase-6-restore-evidence.md),
[monitoring and retention runbook](backup-retention-and-monitoring.md), and
[security and limitations](security-and-limitations.md).
