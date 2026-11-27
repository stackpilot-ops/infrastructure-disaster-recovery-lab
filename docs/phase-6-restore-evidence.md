# Phase 6 isolated restore evidence

An operator-approved restore on db1 recovered a known synthetic record from
a verified PostgreSQL custom-format archive. Both live Flask APIs remained
reachable while the archive was restored into a separate database.

| Check | Recorded result |
|---|---|
| Selected archive | `dr_demo-db1-20261124T190035Z.dump` |
| Archive SHA-256 and manifest verification | PASS. The digest value was not supplied for this report. |
| Restore destination | `db1 / dr_demo_restore_drill` |
| Restore execution | PASS |
| Ansible PLAY RECAP | `ok=23 changed=7 failed=0 unreachable=0` |
| Restored schema, primary key, constraints and index | PASS |
| Restored synthetic record | PASS |
| Live API availability on web1 and web2 | PASS. Both remained reachable. |
| Verification completed (UTC) | `2026-11-24T19:19:47.019218519Z` |
| Isolated restore duration | **357.602 seconds**, including operator interaction and validation |
| Demonstrated RPO | **Not reliably measured** |

## Restored record

| Field | Verified value |
|---|---|
| UUID | `da67ec33-a6f8-4871-acba-f87453ae4ab5` |
| Value | `phase-6-synthetic-record` |
| Timestamp | `2026-11-24T18:42:50.036127+00:00` |

## Measurement limits and final state

The Windows and VM clock synchronization issue was corrected before the
final selected backup. The original write acknowledgement had already been
captured while the clocks were out of sync, so it cannot establish a reliable
RPO. The 15-minute schedule is the backup cadence.

The measured duration applies to the isolated drill. The live application
database was left in service and no cutover occurred. No production RTO was
measured. The live health checks covered the running APIs. A Flask request
against the restored test database has yet to be tested.

The isolated restore database still exists and the backup timer remains
enabled. This report records the verified results supplied by the operator.
Raw logs and screenshots were not supplied.

For the next drill, use the [recovery runbook](recovery-runbook.md) and
[evidence template](evidence-template.md).
