# Recovery Drill Evidence Template

Keep the completed evidence in a private location. Record only synthetic
record details and redacted output. Exclude archive contents, Vault values,
private keys, passwords and unredacted logs.

The completed [Phase 6 evidence report](phase-6-restore-evidence.md) records
the verified isolated restore. Use the blank fields below for a future drill.

| Field | Record |
|---|---|
| Operator, execution approval and source revision | |
| Source and isolated target | db1 / dr_demo to dr_demo_restore_drill |
| Expected record UUID, synthetic value and created_at UTC | |
| Controller UTC acknowledgement of expected record write | |
| Archive basename and manifest backup_id UTC | |
| Manifest SHA-256, controller match and staged db1 match | |
| Archive catalog validation result | |
| Latest recovered synthetic write acknowledgement UTC | |
| Acknowledged pre-incident synthetic writes found missing | |
| Simulated incident UTC | |
| Demonstrated recovery point age and evidence, or unmeasured | |
| Restore invocation start UTC | |
| Successful restore play return UTC | |
| Restored schema, primary key, constraints and index checks | |
| Read-only role and record comparison result | |
| web1 and web2 pre- and post-drill health and live GET results | |
| Isolated Flask route result, or omitted | |
| Verification complete UTC and monotonic elapsed seconds | |
| Isolated rehearsal duration, including operator interaction and validation | |
| Production cutover and production RTO, if separately tested | |
| Backup timer overlap or other contention | |
| Test database and staged file disposition | |
| Exceptions and separate cleanup approval | |

Attach redacted preflight, archive verification, Ansible recap, SQL checks
and API results. Label this evidence as an isolated restore with no service
cutover. Record the 15-minute schedule separately from any measured RPO.
