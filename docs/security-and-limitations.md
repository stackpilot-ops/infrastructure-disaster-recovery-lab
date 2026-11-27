# Security and limitations

## Lab controls

- On a fresh clone, the controller exports only the public half of its
  guest-local identity. Managed-node provisioning requires its explicitly
  approved Ed25519 fingerprint. The retired bootstrap public key is
  absent from both portfolio snapshots. Warnings about that key apply to
  earlier development history, where provisioning could grant sudo-backed
  access to the holder of the corresponding private key.
  [Bootstrap and compatibility](fresh-clone-setup.md#existing-lab-compatibility)
- PostgreSQL keeps its localhost listener and adds the db1 private address.
  The DR TCP rules restrict the demo database and role to the two web
  source addresses. Existing rules still govern unrelated traffic.
- The web credential comes from a Vault file in the controller-private
  working copy. The rendered systemd environment file is protected, with
  task logging and diffs suppressed. The backup unit uses a separate
  root-only Vault password file and a verified db1 host-key pin.
- The monitoring unit runs a protected script, uses a systemd credential
  for the existing SSH identity, and cannot read the Vault password file.
  The monitor and the backup unit both verify the pinned db1 host key.
- Archive and manifest files use mode 0600 in a protected controller
  directory. Restore checks the archive against its manifest before and
  after transfer. The retention dry-run reports potential candidates and
  permanently protects the Phase 6 pair.

## Lab limitations

- This deployment is for an isolated lab. Production reuse requires
  hardening. The host operator and Vagrant shared folder are trusted during
  bootstrap. General Ansible provisioning disables SSH host-key checking,
  and the managed account has unrestricted passwordless sudo. The root-run
  backup unit trusts the controller user’s Ansible source, virtualenv, and
  collections. The monitor reuses the same broad remote identity. Before
  production reuse, verify provisioning host keys, narrow account privileges,
  and restrict who can modify files used by root-run automation.
- The APIs use unauthenticated HTTP and share one PostgreSQL instance.
  Nginx listens on all guest interfaces. Keep the VMs on an isolated lab
  network and restrict ingress if any other interface is reachable. Recovery
  requires operator approval. The lab has no automatic failover or traffic
  switching.
- The optional GitLab VM runs GitLab’s external package setup script with
  provisioning privileges. Review and verify the script before reuse.
- The controller is a second VM on the same host. There is no off-host
  backup replication, immutable storage, or configured encryption at rest
  for backups. Complete host loss remains outside the recovery scope.
- Monitoring writes to the local journal. External alerting and heartbeat
  delivery remain future work. Retention supports an operator-run
  dry-run. Automated retention deletion is absent.
- The Phase 6 drill measured elapsed time for an isolated restore. There
  was no production cutover, measured production RTO, or reliable RPO.
  The deployed Flask handler has yet to be verified against the restored
  database. [Phase 6 evidence](phase-6-restore-evidence.md)

Git ignore rules keep designated runtime files out of normal staging.
Already tracked files remain visible to Git. Review proposed release
paths, content, history, and redacted evidence before publication. Keep
credentials, Vault files, archives, manifests, private keys, and raw logs
out of public material. [Release inventory](release-inventory.md)
