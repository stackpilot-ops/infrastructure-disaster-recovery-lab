# Backup monitoring and retention runbook

Phase 5 produces PostgreSQL custom-format archives on db1 and stores them
on the Ansible controller. Each run stages files in private work directories,
validates the archive catalog and transfer checksum, then publishes the
archive followed by its SHA-256 manifest. Publication refuses to overwrite
existing files. A crash, timeout, or connectivity loss can leave a staging
directory or an archive without its manifest. The two files are published
separately, so a monitor may briefly see an incomplete pair during a run.
The timer runs every 15 minutes and the service has a 12-minute timeout.

Phase 8 verified the monitor with synthetic tests and an operator-reported
manual run. Phase 9 added an independent five-minute timer. The operator
reported that its first scheduled invocation finished with `OK overall`
and exit code `0`. External alerting remains future work.

Phase 10 implemented the read-only retention comparison. In the latest
operator-reported live run, **19 of 19** backup pairs verified, with **zero
unexpected entries**, **zero deletion candidates**, and **one protected
reference pair**. Exit code `1` reflected the expected shortfall against
the 96-point floor. The Windows synthetic suite recorded 30 passes and
one skip because native symlink creation was unavailable. Automated
retention deletion is absent.

## Read-only monitor

`Ansible/tools/monitor_backups.py` is a Python 3.10+ command for the Linux
Ansible controller. It checks the newest complete backup pair under
`/var/lib/dr-demo/backups/db1`. It verifies manifest identity and hashes the
archive in chunks. Freshness uses the UTC timestamp in the archive name.
A corrupt newest pair is critical even if an older pair exists. An unmatched
file never counts as a successful backup. Recent unmatched files are reported
with a 15-minute publication grace period; older ones and stale work items
produce warnings. With no complete pair, freshness is critical immediately.

The monitor queries systemd for the timer state and the latest service
result separately. An enabled and active timer is required even when the
service last succeeded. During a run, systemd may have no completed outcome
for that invocation yet. Freshness and capacity checks still run.

The monitor reads available bytes and inodes on the controller backup
filesystem and both the db1 PostgreSQL data and staging filesystems. The
db1 probe uses the existing pinned host key and noninteractive SSH identity.
It uses the existing sudo path to read filesystem metadata as postgres.
It runs no SQL and does not require the Vault password. A manual invocation
uses the existing vagrant SSH identity by default. Supply `--ssh-identity`
to select a different private key. Run with sudo on the controller to read
the root-only pinned host key file. An unreachable host or unavailable
capacity is critical.
The data path reflects PostgreSQL 14/main's lab layout. Shared filesystems
can appear twice under different paths.

### Selective sync after approval

Run as vagrant on the controller. Review any guest-only versions first.
This copies only the monitor and its synthetic tests from the shared source.

~~~bash
(
  set -eu
  umask 077
  cd /home/vagrant/dr-lab-ansible
  shared=/home/vagrant/ansible
  files=(tools/monitor_backups.py tests/test_monitor_backups.py)
  for file in "${files[@]}"; do
    test -f "$shared/$file" && test ! -L "$file" || exit 1
    if [ -e "$file" ]; then test -f "$file" || exit 1; fi
  done
  previous=$(mktemp -d "$HOME/dr-lab-monitor-source.XXXXXXXX")
  for file in "${files[@]}"; do
    if [ -f "$file" ]; then cp --parents -p -- "$file" "$previous/"; fi
  done
  for file in "${files[@]}"; do
    install -D -m 0600 -- "$shared/$file" "$file"
  done
  printf 'Previous copies saved in %s\n' "$previous"
)
~~~

### First manual run after approval

Use the controller's system Python after syncing the updated monitor. The
first command runs synthetic tests without contacting db1 or systemd. The
second runs the read-only probe from a reviewed working copy. Disk values
are percentages used, calculated from available space and inodes. The
default thresholds are 75 and 90 percent.

~~~bash
cd /home/vagrant/dr-lab-ansible
/usr/bin/python3 -B -m unittest discover \
  -s tests -p test_monitor_backups.py
sudo -n /usr/bin/python3 -I -B tools/monitor_backups.py \
  --disk-warning-percent 75 --disk-critical-percent 90
~~~

Exit codes are `0` for OK, `1` for WARNING and `2` for CRITICAL
or invalid command-line arguments. The final result is the highest
severity observed. Illustrative output excerpts follow.

~~~text
OK timer: backup timer is enabled and active
OK freshness: verified backup age 8.0 min UTC
OK overall
~~~

~~~text
WARNING freshness: verified backup age 32.0 min UTC
WARNING overall
~~~

~~~text
CRITICAL service: latest recorded service execution timed out
CRITICAL db1: capacity probe unavailable; check SSH pin, access and db1 paths
CRITICAL overall
~~~

The check hashes the newest complete pair and does not perform a restore or
periodically scrub older archives. Archive size affects monitoring runtime.
The UTC archive timestamp measures backup age rather than RPO. Monitor output
does not include the journal or raw SSH errors. Inspect diagnostics separately
when an issue is reported.

### Phase 9 controller deployment

The repository includes a dedicated monitor service and timer. The service
uses Ubuntu 22.04's system Python 3.10 and systemd 249. It runs the protected
script with a 90-second start deadline and sends unbuffered output to the
journal. The timer runs at minutes 02, 07, 12 and every five minutes
thereafter in UTC. The timer and manual starts target the same oneshot unit,
so systemd does not start a second instance while the first is running.
A missed calendar event can trigger one catch-up run when the timer resumes.

The service reads the existing SSH key via a private, read-only systemd
credential file. Keep the source key at mode 0600 in the vagrant account's
0700 SSH directory. The source key remains under vagrant's control, and the
db1 Ansible account has broad passwordless sudo. A dedicated identity
restricted to a fixed probe would require separate approval. Keep the
existing root-owned ED25519 host-key pin at mode 0600. The service hides home
directories and the Vault password file, uses a read-only filesystem view
with private temporary storage, and retains only the capability needed to
read the protected backup tree. The existing backup file and directory
permissions stay in place.

#### Stage and review only the monitoring files

After deployment approval, run on the Linux controller as vagrant. Keep the
following commands in the same shell so the staging path remains available.
The command stages only the four Ansible files in a new private directory.
Compare the printed SHA-256 digests with those of the reviewed Windows files.

~~~bash
phase9_stage=$(
  set -eu
  umask 077
  source_dir=/home/vagrant/ansible
  stage=$(mktemp -d /tmp/dr-monitor.XXXXXXXX)
  for file in tools/monitor_backups.py tests/test_monitor_backups.py \
      systemd/dr-demo-backup-monitor.service systemd/dr-demo-backup-monitor.timer; do
    source_file="$source_dir/$file"
    test -f "$source_file"
    test ! -L "$source_file"
    install -D -m 0600 -- "$source_file" "$stage/$file"
  done
  printf '%s\n' "$stage"
)
test -n "$phase9_stage" && sha256sum \
  "$phase9_stage/tools/monitor_backups.py" \
  "$phase9_stage/tests/test_monitor_backups.py" \
  "$phase9_stage/systemd/dr-demo-backup-monitor.service" \
  "$phase9_stage/systemd/dr-demo-backup-monitor.timer"
~~~

#### Install the reviewed files

The fingerprint command reads the public host-key pin. Compare the output
against the trusted db1 provisioning record before installing.

~~~bash
sudo namei -l /home/vagrant/.ssh/ansible_ed25519 /etc/dr-demo/backup-known-hosts
sudo stat -c '%U:%G %a %n' /etc/dr-demo /etc/dr-demo/backup-known-hosts \
  /home/vagrant/.ssh /home/vagrant/.ssh/ansible_ed25519
sudo ssh-keygen -l -F 192.168.56.11 -f /etc/dr-demo/backup-known-hosts
~~~

~~~bash
(
  set -eu
  test -n "$phase9_stage"
  cd "$phase9_stage"
  /usr/bin/python3 --version
  systemd --version
  /usr/bin/python3 -B -m unittest discover -s tests -p test_monitor_backups.py
  systemd-analyze calendar --iterations=5 '*-*-* *:02/5:00 UTC'
  sudo systemd-analyze verify \
    "$phase9_stage/systemd/dr-demo-backup-monitor.service" \
    "$phase9_stage/systemd/dr-demo-backup-monitor.timer"

  sudo install -d -o root -g root -m 0755 /usr/local/libexec/dr-demo
  sudo install -o root -g root -m 0640 tools/monitor_backups.py \
    /usr/local/libexec/dr-demo/monitor_backups.py
  for unit in dr-demo-backup-monitor.service dr-demo-backup-monitor.timer; do
    sudo install -o root -g root -m 0644 "systemd/$unit" "/etc/systemd/system/$unit"
  done
  sudo namei -l /usr/local/libexec/dr-demo/monitor_backups.py
  sudo systemctl daemon-reload
)
~~~

#### Test the installed service with its timer disabled

~~~bash
(
  set -eu
  unit=dr-demo-backup-monitor.service
  timer=dr-demo-backup-monitor.timer
  test "$(systemctl is-enabled "$timer")" = disabled
  test "$(systemctl is-active "$timer")" = inactive

  started=$(date +%s)
  start_rc=0
  sudo systemctl start "$unit" || start_rc=$?
  printf 'systemctl start exit = %s\n' "$start_rc"

  sudo systemctl show "$unit" -p ActiveState -p Result \
    -p ExecMainCode -p ExecMainStatus -p ExecMainStartTimestamp -p ExecMainExitTimestamp
  sudo journalctl -u "$unit" --since "@$started" --no-pager -o short-iso
  systemctl is-enabled dr-demo-backup.timer
  systemctl is-active dr-demo-backup.timer
)
~~~

Use the matching journal summary and main process status to interpret the
run. A healthy run has **OK overall**, status 0, and **Result=success**.
**WARNING overall** has status 1 and **CRITICAL overall** has status 2.
Both nonzero statuses appear as **Result=exit-code**. Treat a systemd
timeout, a launch failure, or an absent summary as a monitor execution
failure. Check the timestamps against the 90-second limit. Repeat the service
test during a naturally occurring backup to check that the result is pending
and the monitor can still verify a complete pair. Simulate outages and
corruption only in synthetic tests.

#### Enable only after separate activation approval

~~~bash
sudo systemctl enable --now dr-demo-backup-monitor.timer
systemctl list-timers --all dr-demo-backup-monitor.timer dr-demo-backup.timer
sudo journalctl -u dr-demo-backup-monitor.service --no-pager -n 40
~~~

Observe successive scheduled runs and confirm the backup timer remains
enabled and active.

#### Future external heartbeat

Have a separate reporter send each invocation's controller ID, invocation
ID, outcome, and duration to an HTTPS receiver outside the controller and
Vagrant host's failure domain. Use a dedicated reporting credential. Collect
execution failures from systemd so they also generate events when the
controller is reachable. Use the receiver's clock to alert after 12 minutes
without a completion event. Alert immediately on reported CRITICAL results,
escalate sustained WARNING results, and deduplicate alerts until recovery.

## Monitoring policy

The current monitor checks the newest complete pair and writes results to the
local journal. External notification and scheduled historical scrubbing in
the policy below are future work.

| Signal | Initial design | Operator response |
|---|---|---|
| Disk capacity | Track free bytes and inodes on the controller backup filesystem and db1 staging filesystem. Warn at 75% used and page at 90% used, or earlier if the remaining space cannot accommodate the observed peak dump and staging footprint. Watch underlying host capacity separately. | Inspect archive growth and stale staging. Expand storage or approve an explicit cleanup plan. |
| Freshness | Poll independently of the backup timer. Track the newest complete, checksum-verified pair for db1. Use the backup timestamp for age after checking clock health. Warn after 30 minutes and escalate after 45 minutes without a valid pair. Treat no valid pair as critical. | Check timer state, SSH, Vault file availability, disk space and clock sync. Compare the latest successful journal entry with its published pair. |
| Integrity | Validate manifest identity and SHA-256 of each newly published pair. Recheck retained pairs periodically in bounded batches. Track checksum verification time separately from backup time. | Alert on mismatch, exclude the pair from the verified set, and retain it for investigation. Catalog listing and hashing do not prove that records can be restored, so repeat isolated restore drills periodically. |
| Execution | Alert on a failed or timed-out service run and review the latest systemd result and journal. Collect timer and service state independently so a disabled timer or non-running controller can be detected. | Report the failing stage with redacted details and verify whether a new complete pair was published. |
| Incomplete pairs | Ignore hidden staging paths as recovery candidates. Allow a short publication grace period while the service is active. Alert on unmatched files or staging that persists past the grace period. | Review the matching service invocation and stage path. Preserve partial files until the operator decides how to handle them. |

Thresholds are starting points for the lab. Tune them after collecting normal
archive sizes and service runtimes. Keep clock skew visible since it affects
freshness alerts and recovery measurements.

## Choose retention only after measuring growth

| Option | Example | Trade-off |
|---|---|---|
| Rolling window | Keep every verified pair for seven days, about 672 scheduled points at 15-minute cadence. | Simple coverage with predictable growth at a stable archive size. |
| Tiered window | Keep all verified pairs for 48 hours, one verified daily pair for 14 days and one verified weekly pair for eight weeks. | Preserves recent detail and older recovery points with fewer files. Uses UTC dates and ISO weeks in the dry-run. |
| Reference backups | Pin the archive and manifest used in the verified drill and any later approved reference pairs. | Preserves reproducibility regardless of the rolling window. Requires an explicit inventory and periodic integrity checks. |

The dry-run permanently protects `dr_demo-db1-20261124T190035Z.dump` and
`dr_demo-db1-20261124T190035Z.dump.manifest`. Preserve both files in any future
retention design. Record the actual
digest from the trusted manifest in a private inventory when available and
link to the redacted drill report. Keep evidence separate from archive
storage so an eventual retention policy cannot remove the evidence.

Any future deletion feature should use a reviewed dry-run report, operate
only on exact archive-manifest pairs in the intended root, reject links and
unexpected names, exclude pinned or incomplete pairs, and preserve a minimum
number of verified recovery points. Revalidate the candidate list before
execution and coordinate with backup publication and restores. Require
separate approval before enabling deletion. Consider a verified copy in a
separate administrative and physical failure domain before introducing
automatic expiry. Report all proposed and completed actions without including
archive contents or credentials.

## Phase 10 retention dry-run

The Python 3.10 tool inventories the immediate children of
`/var/lib/dr-demo/backups/db1`. It reuses the monitor's expected filename and
manifest format and checks SHA-256 for each complete pair with a valid,
non-future UTC timestamp. It makes no network calls. Each expected pair
appears on one row under its archive name. A separate row reports each
unexpected entry.

| Result | Meaning |
|---|---|
| KEEP | The policy retains the verified pair, or a change in the inventory caused candidates to be withheld. |
| CANDIDATE | The archive and manifest verified and fall outside that policy's selections. The label is for comparison. |
| PROTECTED | Both Phase 6 filenames are excluded from candidacy under every policy. The row flags any missing, damaged, or invalid member for investigation. |
| INVESTIGATE | The entry is unexpected, unreadable, incomplete, invalid, corrupt, symlinked, or changed during verification. Check the reason beside the entry. |

The fixed comparison keeps all verified pairs at most seven days old. The
default tiered policy keeps all verified pairs up to 48 hours old, then the
newest verified pair per UTC date through 14 days, then the newest verified
pair per ISO week (Monday to Sunday, UTC) through eight weeks. The upper
edge of each age band is inclusive. A date or week that spans an age-band
boundary can have a retained point in both bands. The CLI accepts
`--tier-recent-hours`, `--tier-daily-days`, and `--tier-weekly-weeks` for
the tier horizons. Each policy also keeps the newest 96 verified points
by default, about one day at a 15-minute cadence. Set a different positive
floor with `--minimum-verified`. If fewer verified points exist, the tool
keeps all of them and reports the shortfall.

Use the seven-day rolling plan as the initial baseline for capacity review.
Compare its reported candidate count and bytes with the tiered plan
before choosing a policy. The report shows complete and verified pair
counts, apparent bytes for top-level regular files, and allocated bytes
where the OS supplies block counts. It counts hard-linked files once in
that storage total and excludes staging directories and their contents.
The growth estimate uses the mean size of verified pairs, including
manifests, multiplied by 96 scheduled pairs per day. Candidate bytes are
apparent sizes. Filesystem allocation, links, changing archive sizes, and
missed runs affect actual storage use.

### Selective synchronization and first dry-run

After separate approval for controller execution, run the following as
`vagrant` on the controller. Keep the commands in one shell to retain the
staging path. The staging step copies only the dry-run, its test, and the
shared monitor validator to a fresh private directory. Compare the
resulting SHA-256 digests with the three reviewed Windows source files.

~~~bash
retention_stage=$(
  set -eu
  umask 077
  source_dir=/home/vagrant/ansible
  stage=$(mktemp -d "$HOME/dr-retention-source.XXXXXXXX")
  for file in tools/retention_dry_run.py tools/monitor_backups.py \
      tests/test_retention_dry_run.py; do
    source_file="$source_dir/$file"
    test -f "$source_file"
    test ! -L "$source_file"
    install -D -m 0600 -- "$source_file" "$stage/$file"
  done
  printf '%s\n' "$stage"
)
test -n "$retention_stage" && sha256sum \
  "$retention_stage/tools/retention_dry_run.py" \
  "$retention_stage/tools/monitor_backups.py" \
  "$retention_stage/tests/test_retention_dry_run.py"
~~~

Run synthetic tests before reading the actual backup directory. Allow time
for an initial full hash scan between scheduled backups where practical.
The controller's `vagrant` account owns the backup files and can read
them directly.

~~~bash
(
  set -eu
  test -n "$retention_stage"
  cd "$retention_stage"
  /usr/bin/python3 -E -s -B -m unittest discover -s tests -p test_retention_dry_run.py

  status=0
  /usr/bin/python3 -E -s -B tools/retention_dry_run.py \
    --backup-dir /var/lib/dr-demo/backups/db1 \
    --minimum-verified 96 --tier-recent-hours 48 --tier-daily-days 14 --tier-weekly-weeks 8 \
    || status=$?
  printf 'Retention dry-run exit code: %s\n' "$status"
  exit "$status"
)
~~~

Exit code `0` means the report found no inventory issues or minimum
shortfall. Code `1` means the report contains findings to review.
Code `2` means invalid arguments or a directory that could not be inventoried.
Confirm the Phase 6 row shows both policies as PROTECTED, review every
investigation finding, and compare policy totals. If the backup directory
changes during the scan, repeat the scan when publication is idle. A report
is a point-in-time view, and files can change after validation. Reading
archives may update filesystem access times. The hashes confirm agreement
with the stored manifests. This dry-run does not run a restore or
`pg_restore --list`. Any later deletion functionality requires separate
approval.
