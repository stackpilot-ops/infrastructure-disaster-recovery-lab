# Phase 6 isolated recovery drill

Restore a verified DR backup into the fixed db1 database
**dr_demo_restore_drill**. The drill leaves the live **dr_demo** database,
**devops**, **devops_user**, both Flask services, and the active backup timer
untouched. Obtain separate execution approval before the restore command.
Obtain separate approval for any synthetic write or eventual database cleanup.

## Recorded Phase 6 result

The [Phase 6 evidence report](phase-6-restore-evidence.md) records the passed
restore of `dr_demo-db1-20261124T190035Z.dump` into `dr_demo_restore_drill`.
The rehearsal took **357.602 seconds**, including operator interaction and
validation. Both live APIs stayed reachable. The test database is retained.
RPO could not be measured reliably because the original write acknowledgement
was recorded during a clock synchronization issue. No production cutover or
isolated Flask test was performed.

## Selectively synchronize source

Run as vagrant on the Ansible controller. Review any guest-only differences
first. The commands save previous versions and exclude Vault and SSH files.

~~~bash
(
  set -eu
  umask 077
  cd /home/vagrant/dr-lab-ansible
  shared=/home/vagrant/ansible
  files=(
    playbooks/restore.yml
    playbooks/drill-preflight.yml
    playbooks/tasks/verify-restore-archive.yml
  )
  for file in "${files[@]}"; do
    test -f "$shared/$file" && test ! -L "$file" || exit 1
    if [ -e "$file" ]; then test -f "$file" || exit 1; fi
  done
  previous=$(mktemp -d "$HOME/dr-lab-restore-source.XXXXXXXX")
  for file in "${files[@]}"; do
    if [ -f "$file" ]; then cp --parents -p -- "$file" "$previous/"; fi
  done
  for file in "${files[@]}"; do
    install -D -m 0600 -- "$shared/$file" "$file"
  done
  printf 'Previous copies saved in %s\n' "$previous"
)
~~~

## Select a backup and expected record

For a future run, select a verified archive with independent evidence of a
synthetic record committed before that backup.
Record the expected UUID, value and creation timestamp. If there is no such
evidence, a historical restore can demonstrate import and schema only.
For a full drill, obtain approval for one synthetic write and issue it
manually from the controller. Choose a recognized drill marker for the value.

~~~bash
curl -fsS -X POST http://192.168.56.9/records \
  -H 'Content-Type: application/json' \
  --data '{"value":"phase-6-synthetic-record"}' &&
  date -u +'%Y-%m-%dT%H:%M:%S.%NZ'
~~~

Save the response UUID, value and created_at, plus the controller UTC
timestamp taken after the POST completed. The successful response confirms
that the write committed by that timestamp. Confirm the same record from
web2 using the GET command below. Wait for a later scheduled backup whose
manifest backup_id is strictly later than the confirmation timestamp.
Confirm success in the service journal and use that backup's exact basename.
The preflight verifies its adjacent manifest and SHA-256. The plays generate
no test records.

~~~bash
sudo journalctl -u dr-demo-backup.service -n 80 --no-pager
ls -lt -- /var/lib/dr-demo/backups/db1/dr_demo-db1-*.dump
~~~

## Preflight

Run as vagrant from the private controller copy. Use the existing Vault
prompt if needed. Keep the controller shell open to reuse its variables
and timestamps.

~~~bash
cd /home/vagrant/dr-lab-ansible
source /home/vagrant/.venvs/dr-ansible/bin/activate
archive=dr_demo-db1-20261124T190035Z.dump
# This is the Phase 6 reference archive. Replace it for a new measurement.
extra=$(printf '{"restore_archive":"%s"}' "$archive")

ansible-playbook playbooks/drill-preflight.yml --syntax-check --ask-vault-pass
ansible-playbook playbooks/restore.yml --syntax-check --ask-vault-pass
ansible-playbook playbooks/drill-preflight.yml --ask-vault-pass --extra-vars "$extra"
~~~

Preflight checks live health on web1 and web2, the selected archive basename,
and its manifest identity, metadata and SHA-256 on the controller. Abort
on any failure. Confirm enough space on db1 for the archive and test database.
Check that the scheduled backup service is idle and start shortly after a
successful scheduled run where practical. The timer remains enabled. An
overlap can compete for db1 I/O without changing the selected archive or test
target. Record overlap in the evidence.

~~~bash
systemctl list-timers --all dr-demo-backup.timer
systemctl show -p ActiveState -p SubState dr-demo-backup.service
~~~

## Run the isolated restore after execution approval

Record the approval and expected record before starting. Start the rehearsal
clock immediately before the restore invocation. The restore rechecks the
controller archive, refuses an existing target, stages the file privately,
and checks the staged SHA-256 and archive catalog before creating anything.
It creates the test database from template0, restricts connections, and
grants schema access inside the test database. PostgreSQL 14 pg_restore
connects through the Unix socket as postgres, switches to dr_demo_app for
the import, and restores the objects in one transaction.

~~~bash
restore_started_utc=$(date -u +'%Y-%m-%dT%H:%M:%S.%NZ')
restore_started_ns=$(python -c 'from time import monotonic_ns; print(monotonic_ns())')
printf 'Isolated restore started %s\n' "$restore_started_utc"
ansible-playbook playbooks/restore.yml --limit db1 --ask-vault-pass \
  --extra-vars "$(printf '{"restore_archive":"%s","confirm_isolated_restore":true}' "$archive")"
~~~

Stop if Ansible reports a failure. Record the import return time immediately
following a successful play. That timestamp includes staging and cleanup.

~~~bash
date -u +'%Y-%m-%dT%H:%M:%S.%NZ'
~~~

## Verify restored data and live application health

On db1, replace the UUID with the recorded synthetic record. Verify
public.records includes id as a UUID primary key, value as text with its
length check, created_at as a non-null timestamp with time zone and its
default, and records_created_at_idx on created_at. The selected record must
appear exactly once with the expected UUID, value and UTC timestamp.
The lookup runs as dr_demo_app with a read-only transaction.

~~~bash
record_id=REPLACE_WITH_RECORDED_UUID
sudo -u postgres psql -X -w -h /var/run/postgresql -p 5432 \
  -d dr_demo_restore_drill -v ON_ERROR_STOP=1 -v record_id="$record_id" <<'SQL'
\d+ public.records
BEGIN READ ONLY;
SET LOCAL ROLE dr_demo_app;
SET LOCAL TIME ZONE 'UTC';
SELECT current_database(), current_user;
SELECT id, value, created_at
FROM public.records WHERE id = :'record_id'::uuid;
ROLLBACK;
SQL
~~~

Run these checks before and after the drill from the controller. They
confirm the deployed APIs still serve the live application database.

~~~bash
(
  set -eu
  record_id=REPLACE_WITH_RECORDED_UUID
  for host in 192.168.56.9 192.168.56.10; do
    curl -fsS "http://$host/healthz"
    printf '\n'
    curl -fsS "http://$host/records/$record_id"
    printf '\n'
  done
)
~~~

For optional application-level proof of the *restored* data, use Flask's
test client with a reviewed copy of the deployed app.py on db1 and a Python
environment that already has Flask and psycopg2. Make the source copy
readable by postgres. No service, TCP listener, credentials or deployed
configuration are involved. Supply the expected synthetic values before
running. A 200 response with all three matching fields is the evidence.

~~~bash
app_path=/path/to/reviewed/app.py
record_id=REPLACE_WITH_RECORDED_UUID
expected_value=REPLACE_WITH_RECORDED_VALUE
expected_created_at=REPLACE_WITH_RECORDED_ISO_TIMESTAMP
sudo -u postgres python3 -B - "$app_path" "$record_id" "$expected_value" "$expected_created_at" <<'PY'
import importlib.util
import sys
from datetime import datetime

import psycopg2

app_path, record_id, expected_value, expected_created_at = sys.argv[1:]
spec = importlib.util.spec_from_file_location("drill_app", app_path)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
module.database_connection = lambda: psycopg2.connect(
    host="/var/run/postgresql",
    port=5432,
    dbname="dr_demo_restore_drill",
    user="postgres",
    options="-c role=dr_demo_app -c default_transaction_read_only=on -c timezone=UTC",
)
response = module.app.test_client().get(f"/records/{record_id}")
assert response.status_code == 200, response.status_code
record = response.get_json()
assert record["id"] == record_id
assert record["value"] == expected_value
assert datetime.fromisoformat(record["created_at"]) == datetime.fromisoformat(expected_created_at)
print("PASS: isolated Flask route returned the expected restored record")
PY
~~~

## Record RPO and isolated RTO

- Record a simulated incident timestamp in UTC. Define it before the run.
  Verify controller, database, and web-node clock synchronization before
  recording any writes. Retain the synchronization check with the evidence.
  For a fresh exercise, record it after the selected backup completes and
  before starting the restore. Use controller-stamped successful write
  acknowledgements as reproducible commit evidence. Confirm the latest
  independently recorded pre-incident synthetic write present in the restore.
  Subtract its acknowledgement time from the simulated incident timestamp
  and record that age as the demonstrated recovery point for the measured
  writes. Also record any acknowledged pre-incident synthetic writes absent
  from the test database. The manifest backup_id marks the backup run's
  start. A 15-minute schedule does not measure the snapshot or data loss.
  Historical archives without timestamped write evidence do not establish
  a measured RPO.
- Stop the rehearsal clock on the controller when the schema, record
  comparison and any planned isolated API check pass. Record UTC at both
  ends and use the monotonic elapsed time below. This measures isolated RTO
  including archive re-verification, staging, restore, and validation. It
  excludes production incident detection, outages, cutover, and application
  reconnection. Record whether a person entered a Vault password during the
  measured period.

~~~bash
restore_verified_utc=$(date -u +'%Y-%m-%dT%H:%M:%S.%NZ')
restore_verified_ns=$(python -c 'from time import monotonic_ns; print(monotonic_ns())')
printf 'Started %s; verified %s; isolated RTO %.3f seconds\n' \
  "$restore_started_utc" "$restore_verified_utc" \
  "$(python -c 'import sys; print((int(sys.argv[2]) - int(sys.argv[1])) / 1e9)' \
    "$restore_started_ns" "$restore_verified_ns")"
~~~

## Failure, rollback, and cleanup

No live cutover occurs, so there is no live database or application rollback.
The transactional import rolls back imported objects on failure. The created
test database remains for investigation, potentially with connections still
disabled if setup failed. The play removes only its private staging directory
when reachable. After an interruption or lost SSH connection, inspect its
reported staging path before arranging cleanup.

Keep controller archives and their manifests. Never retry into an existing
test database. Seek separate approval before removing the exact test
database or deleting any retained artifacts. An in-place application
recovery is outside this drill and requires its own plan and approval.
