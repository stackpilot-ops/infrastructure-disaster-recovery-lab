#!/usr/bin/env python3
"""Read-only DR backup checks. Run on the Ansible controller."""

import argparse
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
from typing import NamedTuple


OK, WARNING, CRITICAL = range(3)
STATUS_NAMES = ("OK", "WARNING", "CRITICAL")
BACKUP_DIR = Path("/var/lib/dr-demo/backups/db1")
PAIR_NAME = re.compile(r"dr_demo-db1-([0-9]{8}T[0-9]{6}Z)\.dump(\.manifest)?")
STAMP_FORMAT = "%Y%m%dT%H%M%SZ"
PARTIAL_GRACE = timedelta(minutes=15)
TIMER = "dr-demo-backup.timer"
SERVICE = "dr-demo-backup.service"

DEFAULT_SSH_IDENTITY = "/home/vagrant/.ssh/ansible_ed25519"
SSH_OPTIONS = [
    "-T", "-F", "/dev/null", "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes",
    "-o", "IdentityAgent=none", "-o", "PreferredAuthentications=publickey",
    "-o", "ControlMaster=no", "-o", "StrictHostKeyChecking=yes",
    "-o", "UpdateHostKeys=no", "-o", "UserKnownHostsFile=/etc/dr-demo/backup-known-hosts",
    "-o", "GlobalKnownHostsFile=/dev/null", "-o", "HostKeyAlgorithms=ssh-ed25519",
    "-o", "ConnectTimeout=5",
]

# The remote account only reads PostgreSQL filesystem counters and staging mtimes.
REMOTE_PROBE = """
import json
import os
import time

staging = "/var/lib/dr-demo/staging"
capacity = []
for path in ("/var/lib/postgresql/14/main", staging):
    disk = os.statvfs(path)
    capacity.append([disk.f_bavail * disk.f_frsize, disk.f_blocks * disk.f_frsize,
                     disk.f_favail, disk.f_files])
cutoff = time.time() - 900
stale = 0
with os.scandir(staging) as entries:
    for entry in entries:
        if not entry.name.startswith((".backup-", ".restore-drill-")):
            continue
        try:
            stale += entry.stat(follow_symlinks=False).st_mtime < cutoff
        except FileNotFoundError:
            continue
print(json.dumps({"capacity": capacity, "stale": stale}))
"""


class Check(NamedTuple):
    level: int
    area: str
    message: str


def command_output(argv, input_text=None):
    """Return stdout without exposing subprocess output on errors."""
    try:
        result = subprocess.run(
            argv, input=input_text, text=True, encoding="utf-8",
            errors="replace", capture_output=True, timeout=12, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return result.stdout if result.returncode == 0 else None


@contextmanager
def open_regular(path):
    """Open without following links on the Linux controller."""
    if not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError("selected file is not a regular file")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    flags |= getattr(os, "O_BINARY", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size == 0:
            raise ValueError("selected file is not a nonempty regular file")
        yield stream


def verify_pair(archive, manifest, backup_id):
    expected = {
        "backup_id": backup_id,
        "created_utc": backup_id,
        "database": "dr_demo",
        "source_host": "db1",
        "archive": archive.name,
        "archive_validation": "pg_restore --list",
    }
    with open_regular(manifest) as stream:
        raw = stream.read(4097)
    if len(raw) > 4096:
        raise ValueError("manifest exceeds the expected size")
    fields = {}
    for line in raw.decode("ascii").splitlines():
        key, separator, value = line.partition("=")
        if not separator or key in fields:
            raise ValueError("manifest contains malformed or duplicate fields")
        fields[key] = value
    if any(fields.get(key) != value for key, value in expected.items()):
        raise ValueError("manifest metadata does not match the archive")
    checksum = fields.get("sha256", "")
    if not re.fullmatch(r"[a-f0-9]{64}", checksum):
        raise ValueError("manifest SHA-256 is invalid")
    with open_regular(archive) as stream:
        digest = hashlib.sha256()
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    if digest.hexdigest() != checksum:
        raise ValueError("archive SHA-256 does not match the manifest")


def check_archives(directory, now):
    checks = []
    pairs = {}
    stale_work = 0
    cutoff = (now - PARTIAL_GRACE).timestamp()
    try:
        for path in directory.iterdir():
            match = PAIR_NAME.fullmatch(path.name)
            if not match and not path.name.startswith(".backup-"):
                continue
            try:
                info = path.lstat()
            except FileNotFoundError:
                continue
            if not match:
                stale_work += info.st_mtime < cutoff
                continue
            backup_id, manifest_suffix = match.groups()
            try:
                datetime.strptime(backup_id, STAMP_FORMAT)
            except ValueError:
                checks.append(Check(CRITICAL, "archive", f"invalid UTC timestamp in {path.name}"))
                continue
            if not stat.S_ISREG(info.st_mode):
                checks.append(Check(CRITICAL, "archive", f"{path.name} is not a regular file"))
                continue
            pairs.setdefault(backup_id, {})[bool(manifest_suffix)] = (path, info.st_mtime)
    except OSError:
        return [Check(CRITICAL, "archive", "cannot inventory the controller backup directory")]

    if stale_work:
        checks.append(Check(WARNING, "controller staging", f"{stale_work} stale backup work item(s)"))
    complete = []
    for backup_id, pair in pairs.items():
        if len(pair) == 2:
            complete.append(backup_id)
            continue
        is_manifest, (path, modified) = next(iter(pair.items()))
        missing = "archive" if is_manifest else "manifest"
        level = WARNING if modified < cutoff else OK
        checks.append(Check(level, "archive", f"{path.name} is missing its {missing}; not counted"))

    if not complete:
        return checks + [Check(CRITICAL, "freshness", "no complete archive/manifest pair")]
    backup_id = max(complete)
    archive = pairs[backup_id][False][0]
    manifest = pairs[backup_id][True][0]
    try:
        verify_pair(archive, manifest, backup_id)
    except (OSError, UnicodeError):
        return checks + [Check(CRITICAL, "integrity", f"cannot read selected pair {archive.name}")]
    except ValueError as error:
        return checks + [Check(CRITICAL, "integrity", f"{archive.name}: {error}")]

    checks.append(Check(OK, "integrity", f"{archive.name} metadata and SHA-256 match"))
    age = now - datetime.strptime(backup_id, STAMP_FORMAT).replace(tzinfo=timezone.utc)
    if age < timedelta(0):
        checks.append(Check(CRITICAL, "freshness", "backup timestamp is in the future; check UTC clocks"))
        return checks
    level = CRITICAL if age >= timedelta(minutes=45) else WARNING if age >= timedelta(minutes=30) else OK
    checks.append(Check(level, "freshness", f"verified backup age {age.total_seconds() / 60:.1f} min UTC"))
    return checks


def systemd_properties(unit, *names):
    output = command_output([
        "/usr/bin/systemctl", "--no-pager", "show", unit, *[f"--property={name}" for name in names],
    ])
    if output is None:
        return {}
    return dict(line.split("=", 1) for line in output.splitlines() if "=" in line)


def check_systemd():
    timer = systemd_properties(TIMER, "LoadState", "UnitFileState", "ActiveState", "SubState")
    if timer.get("LoadState") != "loaded":
        schedule = Check(CRITICAL, "timer", "cannot inspect the loaded backup timer")
    elif timer.get("UnitFileState") != "enabled" or timer.get("ActiveState") != "active":
        schedule = Check(CRITICAL, "timer", "backup timer is not enabled and active")
    elif timer.get("SubState") not in {"waiting", "running"}:
        schedule = Check(CRITICAL, "timer", "backup timer is neither waiting nor triggering a run")
    else:
        schedule = Check(OK, "timer", "backup timer is enabled and active")

    service = systemd_properties(SERVICE, "LoadState", "ActiveState", "Result", "ExecMainExitTimestampMonotonic")
    state, result = service.get("ActiveState"), service.get("Result")
    exit_time = service.get("ExecMainExitTimestampMonotonic", "")
    if service.get("LoadState") != "loaded" or not state or not result:
        execution = Check(CRITICAL, "service", "cannot inspect the loaded backup service result")
    elif result == "timeout":
        execution = Check(CRITICAL, "service", "latest recorded service execution timed out")
    elif state == "failed" or result != "success":
        execution = Check(CRITICAL, "service", "latest recorded service execution failed; review its journal")
    elif state in {"activating", "active", "deactivating"}:
        execution = Check(OK, "service", "backup invocation in progress; its result is pending")
    elif not exit_time.isdecimal() or int(exit_time) == 0:
        execution = Check(WARNING, "service", "systemd has no recorded completed invocation")
    else:
        execution = Check(OK, "service", "latest recorded service execution succeeded")
    return [schedule, execution]


def capacity_check(area, figures, warning, critical):
    if not isinstance(figures, (list, tuple)) or len(figures) != 4 or any(type(value) is not int for value in figures):
        return Check(CRITICAL, area, "disk capacity could not be measured")
    free_bytes, total_bytes, free_inodes, total_inodes = figures
    if not (0 <= free_bytes <= total_bytes and 0 <= free_inodes <= total_inodes and total_bytes and total_inodes):
        return Check(CRITICAL, area, "usable byte or inode totals are unavailable")
    used_bytes = 100 * (total_bytes - free_bytes) / total_bytes
    used_inodes = 100 * (total_inodes - free_inodes) / total_inodes
    highest = max(used_bytes, used_inodes)
    level = CRITICAL if highest >= critical else WARNING if highest >= warning else OK
    return Check(level, area, f"{free_bytes:,} bytes free ({used_bytes:.1f}% used), "
                 f"{free_inodes:,} inodes free ({used_inodes:.1f}% used)")


def check_controller_disk(directory, warning, critical):
    try:
        disk = os.statvfs(directory)
    except OSError:
        return Check(CRITICAL, "controller disk", "cannot inspect the backup filesystem")
    figures = (disk.f_bavail * disk.f_frsize, disk.f_blocks * disk.f_frsize, disk.f_favail, disk.f_files)
    return capacity_check("controller disk", figures, warning, critical)


def check_db1(warning, critical, ssh_identity=DEFAULT_SSH_IDENTITY):
    argv = [
        "/usr/bin/ssh", *SSH_OPTIONS, "-i", str(ssh_identity), "ansible@192.168.56.11",
        "sudo", "-n", "-u", "postgres", "/usr/bin/python3", "-B", "-",
    ]
    output = command_output(argv, REMOTE_PROBE)
    if output is None:
        return [Check(CRITICAL, "db1", "capacity probe unavailable; check SSH pin, access and db1 paths")]
    try:
        data = json.loads(output)
        pg_data, staging = data["capacity"]
        stale = data["stale"]
        if type(stale) is not int or stale < 0:
            raise ValueError
    except (ValueError, KeyError, TypeError):
        return [Check(CRITICAL, "db1", "capacity probe returned invalid data")]
    checks = [
        capacity_check("db1 PostgreSQL disk", pg_data, warning, critical),
        capacity_check("db1 staging disk", staging, warning, critical),
    ]
    if stale:
        checks.append(Check(WARNING, "db1 staging", f"{stale} stale backup or restore work item(s)"))
    return checks


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--ssh-identity", default=DEFAULT_SSH_IDENTITY,
        help="path to the private key for the db1 probe (default: %(default)s)",
    )
    parser.add_argument("--disk-warning-percent", type=float, default=75)
    parser.add_argument("--disk-critical-percent", type=float, default=90)
    options = parser.parse_args()
    warning, critical = options.disk_warning_percent, options.disk_critical_percent
    if not 0 < warning < critical <= 100:
        parser.error("disk thresholds must satisfy 0 < warning < critical <= 100")

    checks = check_archives(BACKUP_DIR, datetime.now(timezone.utc))
    checks.extend(check_systemd())
    checks.append(check_controller_disk(BACKUP_DIR, warning, critical))
    checks.extend(check_db1(warning, critical, options.ssh_identity))
    for level, area, message in checks:
        print(f"{STATUS_NAMES[level]} {area}: {message}")
    result = max(check.level for check in checks)
    print(f"{STATUS_NAMES[result]} overall")
    return result


if __name__ == "__main__":
    raise SystemExit(main())
