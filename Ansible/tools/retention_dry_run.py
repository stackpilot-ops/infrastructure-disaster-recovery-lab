#!/usr/bin/env python3
"""Compare read-only retention policies for the controller's PostgreSQL backups."""

import argparse
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import stat
import sys

# The standalone CLI must not write an import cache beside the shared validator.
if __name__ == "__main__":
    sys.dont_write_bytecode = True

from monitor_backups import BACKUP_DIR, PAIR_NAME, STAMP_FORMAT, verify_pair


REFERENCE_ARCHIVE = "dr_demo-db1-20261124T190035Z.dump"
BACKUPS_PER_DAY = 96


@dataclass(frozen=True)
class Item:
    name: str
    timestamp: datetime | None = None
    size: int = 0
    complete: bool = False
    issue: str | None = None

    @property
    def verified(self):
        return self.complete and self.issue is None


@dataclass(frozen=True)
class Inventory:
    items: list[Item]
    apparent_bytes: int
    allocated_bytes: int | None
    stable: bool


def is_regular(info):
    return stat.S_ISREG(info.st_mode) and not (
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def fingerprint(info):
    return (info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def inspect_pair(directory, name, timestamp, entries, now):
    manifest_name = name + ".manifest"
    names = (name, manifest_name)
    missing = [filename for filename in names if filename not in entries]
    invalid = [
        filename for filename in names
        if filename in entries and (entries[filename] is None or not is_regular(entries[filename]))
    ]
    if missing or invalid:
        issues = [f"missing {filename}" for filename in missing]
        issues.extend(f"unreadable, symlinked or non-regular member {filename}" for filename in invalid)
        return Item(name, timestamp, issue=", ".join(issues))

    archive, manifest = (directory / filename for filename in names)
    size = sum(entries[filename].st_size for filename in names)
    issue = None
    if timestamp > now:
        issue = "backup timestamp is in the future"
    else:
        try:
            verify_pair(archive, manifest, name.removesuffix(".dump").removeprefix("dr_demo-db1-"))
            if any(fingerprint((directory / filename).lstat()) != fingerprint(entries[filename])
                   for filename in names):
                issue = "pair changed during verification"
        except (OSError, UnicodeError):
            issue = "cannot read the archive or manifest"
        except ValueError as error:
            issue = str(error)
    return Item(name, timestamp, size, complete=True, issue=issue)


def inventory(directory, now):
    directory = Path(os.path.abspath(directory))
    for path in (directory, *directory.parents):
        info = path.lstat()
        if not stat.S_ISDIR(info.st_mode) or (
            getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            raise ValueError("backup directory path must contain only real directories")

    before = fingerprint(directory.lstat())
    entries = {}
    for path in sorted(directory.iterdir()):
        try:
            entries[path.name] = path.lstat()
        except OSError:
            entries[path.name] = None

    pairs = {}
    items = []
    regular_files = {}
    for name, info in entries.items():
        if info is not None and is_regular(info):
            regular_files.setdefault((info.st_dev, info.st_ino), info)
        match = PAIR_NAME.fullmatch(name)
        if not match:
            items.append(Item(name, issue="unexpected entry"))
            continue
        backup_id, manifest_suffix = match.groups()
        try:
            timestamp = datetime.strptime(backup_id, STAMP_FORMAT).replace(tzinfo=timezone.utc)
        except ValueError:
            items.append(Item(name, issue="invalid UTC backup timestamp"))
            continue
        archive_name = name.removesuffix(manifest_suffix) if manifest_suffix else name
        pairs[archive_name] = timestamp

    if REFERENCE_ARCHIVE not in pairs:
        items.append(Item(REFERENCE_ARCHIVE, issue="reference archive and manifest are missing"))
    for name, timestamp in sorted(pairs.items()):
        items.append(inspect_pair(directory, name, timestamp, entries, now))

    # Hard links share storage. Staging directories and their contents are outside this total.
    apparent = sum(info.st_size for info in regular_files.values())
    allocated = None
    if all(hasattr(info, "st_blocks") for info in regular_files.values()):
        allocated = sum(info.st_blocks * 512 for info in regular_files.values())
    stable = fingerprint(directory.lstat()) == before
    return Inventory(items, apparent, allocated, stable)


def evaluate(items, now, minimum, recent_hours, daily_days, weekly_weeks, stable=True):
    verified = sorted(
        (item for item in items if item.verified), key=lambda item: item.timestamp, reverse=True,
    )
    floor = {item.name for item in verified[:minimum]}
    rolling = {item.name for item in verified if now - item.timestamp <= timedelta(days=7)}
    tiered = set()
    days = set()
    weeks = set()
    for item in verified:
        age_seconds = (now - item.timestamp).total_seconds()
        if age_seconds <= recent_hours * 3600:
            tiered.add(item.name)
        elif age_seconds <= daily_days * 86400:
            day = item.timestamp.date()
            if day not in days:
                days.add(day)
                tiered.add(item.name)
        elif age_seconds <= weekly_weeks * 604800:
            year, week, _ = item.timestamp.isocalendar()
            if (year, week) not in weeks:
                weeks.add((year, week))
                tiered.add(item.name)

    rows = []
    for item in items:
        if item.name == REFERENCE_ARCHIVE:
            statuses = ("PROTECTED", "PROTECTED")
            reason = "verified Phase 6 reference pair"
            if item.issue:
                reason = "Phase 6 reference pair; INVESTIGATE: " + item.issue
        elif item.issue:
            statuses = ("INVESTIGATE", "INVESTIGATE")
            reason = item.issue
        elif not stable or item.name in floor:
            statuses = ("KEEP", "KEEP")
            reason = "inventory changed during scan" if not stable else "newest verified minimum"
        else:
            statuses = tuple("KEEP" if item.name in retained else "CANDIDATE" for retained in (rolling, tiered))
            reason = "verified pair"
        rows.append((item, *statuses, reason))
    return rows


def positive_integer(value):
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return number


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--backup-dir", type=Path, default=BACKUP_DIR)
    parser.add_argument("--minimum-verified", type=positive_integer, default=96)
    parser.add_argument("--tier-recent-hours", type=positive_integer, default=48)
    parser.add_argument("--tier-daily-days", type=positive_integer, default=14)
    parser.add_argument("--tier-weekly-weeks", type=positive_integer, default=8)
    options = parser.parse_args()
    if not options.tier_recent_hours < options.tier_daily_days * 24 < options.tier_weekly_weeks * 168:
        parser.error("tier horizons must increase from recent to daily to weekly")

    now = datetime.now(timezone.utc)
    try:
        data = inventory(options.backup_dir, now)
    except (OSError, ValueError):
        print(f"INVESTIGATE cannot inventory backup directory {ascii(str(options.backup_dir))}", file=sys.stderr)
        return 2

    rows = evaluate(
        data.items, now, options.minimum_verified, options.tier_recent_hours,
        options.tier_daily_days, options.tier_weekly_weeks, data.stable,
    )
    verified = [item for item in data.items if item.verified]
    verified_bytes = sum(item.size for item in verified)
    issues = sum(item.issue is not None for item in data.items)
    complete = sum(item.complete for item in data.items)
    print(f"Retention dry-run at {now.isoformat(timespec='seconds')} for {ascii(str(options.backup_dir))}")
    print(f"Complete pairs: {complete:,} | Verified pairs: {len(verified):,} | "
          f"Required verified minimum: {options.minimum_verified:,}")
    print(f"Top-level regular files: {data.apparent_bytes:,} apparent bytes"
          + (f" | {data.allocated_bytes:,} allocated bytes" if data.allocated_bytes is not None else ""))
    print(f"Verified pairs: {verified_bytes:,} apparent bytes including manifests")
    if verified:
        daily = verified_bytes * BACKUPS_PER_DAY / len(verified)
        print(f"Estimated gross growth at {BACKUPS_PER_DAY} pairs/day: "
              f"{daily:,.0f} bytes/day | {daily * 7:,.0f} bytes/7 days")
    else:
        print("Estimated growth unavailable without a verified pair")
    if not data.stable:
        print("INVESTIGATE backup directory changed during the scan; candidates withheld")
    if len(verified) < options.minimum_verified:
        print("INVESTIGATE fewer verified pairs than the configured minimum")

    print(f"Rolling: 7 days | Tiered: all {options.tier_recent_hours} hours, daily to "
          f"{options.tier_daily_days} days, weekly to {options.tier_weekly_weeks} weeks")
    print(f"{'ROLLING':<12} {'TIERED':<12} ENTRY AND REASON")
    for item, rolling, tiered, reason in sorted(rows, key=lambda row: row[0].name):
        print(f"{rolling:<12} {tiered:<12} {ascii(item.name)}  {reason}")
    for column, policy in enumerate(("Rolling", "Tiered"), start=1):
        counts = Counter(row[column] for row in rows)
        summary = ", ".join(
            f"{status} {counts[status]}" for status in ("KEEP", "CANDIDATE", "PROTECTED", "INVESTIGATE")
        )
        candidate_bytes = sum(row[0].size for row in rows if row[column] == "CANDIDATE")
        print(f"{policy} totals: {summary} | {candidate_bytes:,} apparent candidate bytes")
    return int(bool(issues or not data.stable or len(verified) < options.minimum_verified))


if __name__ == "__main__":
    raise SystemExit(main())
