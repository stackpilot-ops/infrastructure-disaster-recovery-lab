# Infrastructure Disaster Recovery Lab

A local Vagrant and Ansible lab for PostgreSQL backup, verification, and
operator-approved recovery. Two Flask API nodes share PostgreSQL 14.
A controller VM stores custom-format dumps and SHA-256 manifests, runs
independent backup and monitoring timers, and supports a read-only
retention comparison.

## Architecture

| VM | Host-only IP | Role |
|---|---|---|
| ansible | 192.168.56.5 | Ansible, backup storage, and systemd schedulers |
| web1 | 192.168.56.9 | Nginx, Gunicorn, and Flask |
| web2 | 192.168.56.10 | Second deployment of the same API |
| db1 | 192.168.56.11 | PostgreSQL 14, live database, and isolated restore target |
| gitlab | 192.168.56.20 | Optional VM outside the verified workflow |

The four core VMs are configured for 8 GiB RAM and eight vCPUs in total.
Allow additional RAM for the host. The optional GitLab VM adds 6 GiB and
two vCPUs. All VMs in the verified workflow share one VirtualBox host.
See the [architecture diagram and recovery flow](docs/architecture.md).

## Evidence

| Class | Result |
|---|---|
| Operator-reported live backup | PostgreSQL backup timer ran every 15 minutes. Archive and SHA-256 manifest checks passed. |
| Operator-reported live recovery | Phase 6 restored a known synthetic record into `dr_demo_restore_drill`. Schema and index checks passed, and both live API endpoints were reachable during the drill. Elapsed time was **357.602 seconds**, including operator interaction and validation. |
| Operator-reported live monitoring | The independent five-minute timer triggered the read-only monitor. Its first scheduled run finished with `OK overall`, exit code `0`. |
| Operator-reported live retention dry-run | Phase 10 verified **19 of 19** pairs. It found **zero unexpected entries**, **zero candidates**, and **one protected reference pair**. Exit code `1` reflected the expected shortfall against the **96-point** minimum. |
| Synthetic tests | The recorded Phase 10 Windows suite had 30 passes and one skip. Simulated symlink and reparse-point tests passed. Windows denied creation of the native symlink fixture. |

The 15-minute interval is a backup cadence. Earlier clock skew prevented a
reliable RPO measurement, and the drill did not include a production
cutover or measure production RTO. An application request against the
restored test database remains unverified. See the [Phase 6 evidence
report](docs/phase-6-restore-evidence.md) and the [monitoring and retention
runbook](docs/backup-retention-and-monitoring.md).

## Fresh-clone setup

**Complete clean-clone rehearsal is NOT YET VERIFIED.** Follow the
[fresh-clone setup](docs/fresh-clone-setup.md) for the exact Vagrant boot
order, controller fingerprint approval, private Ansible staging, Vault
creation, host-key pinning, and approved systemd validation. Vagrant and
VirtualBox require a compatible host and internet access for images and
dependencies. Use a separate lab host or environment for a rehearsal to
avoid conflicts with the existing VM names and private addresses.

The controller generates its SSH identity inside the guest on a fresh
boot. The managed-node provisioner requires explicit approval of that
controller’s Ed25519 fingerprint. Machine-specific runtime keys stay
outside the release tree. Existing VMs can keep their current keys and
authorized access. See [bootstrap compatibility](docs/fresh-clone-setup.md#existing-lab-compatibility).

## Workflow

- **Backup.** The 15-minute timer runs Ansible. The job validates the
  archive catalog and transfer checksum before publishing the dump and
  manifest on the controller. [Backup runbook](docs/phase-5-automated-backups.md)
- **Recovery.** The guarded playbook verifies the selected archive and
  restores transactionally into a fresh isolated database on db1. The live
  APIs continue using `dr_demo`. [Recovery runbook](docs/recovery-runbook.md)
- **Monitoring.** The independent five-minute timer checks freshness,
  integrity, systemd state, and disk capacity. Results stay in the local
  journal. [Monitoring runbook](docs/backup-retention-and-monitoring.md#read-only-monitor)
- **Retention.** The manual dry-run compares seven-day rolling and tiered
  policies, preserves the verified minimum and the Phase 6 reference, and
  reports candidate counts and sizes. [Dry-run runbook](docs/backup-retention-and-monitoring.md#phase-10-retention-dry-run)

After an approved deployment, check both live API endpoints from the
private network:

~~~bash
curl -fsS http://192.168.56.9/healthz
curl -fsS http://192.168.56.10/healthz
~~~

For a synthetic write and record lookup, follow the separately approved
steps in the [recovery runbook](docs/recovery-runbook.md#select-a-backup-and-expected-record).

## Limitations and portfolio evidence

The lab demonstrates database-level recovery within one physical host.
It cannot recover from complete host loss. Off-host replication, external
alerting, immutable storage, configured backup encryption at rest, automatic
failover, and automated retention deletion are absent. The APIs use
unauthenticated HTTP on a host-only network. See the [security and
limitations](docs/security-and-limitations.md).

Use the architecture diagram first, followed by redacted captures of the
timer and monitor, isolated restore recap, and retention summary when
original output is available. Archives, manifests, raw journals, keys, and
Vault files remain private. The [release inventory](docs/release-inventory.md)
lists proposed source files and publication checks.
