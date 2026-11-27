"""Exercise retention with temporary files and a fixed UTC clock."""

from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
import hashlib
import io
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import retention_dry_run as retention


class RetentionTests(unittest.TestCase):
    now = datetime(2026, 12, 24, 12, tzinfo=timezone.utc)

    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.directory = Path(work.name)

    def pair(self, age=timedelta(days=10), *, name=None, checksum=None, database="dr_demo"):
        if name is None:
            backup_id = (self.now - age).strftime(retention.STAMP_FORMAT)
            name = f"dr_demo-db1-{backup_id}.dump"
        else:
            backup_id = retention.PAIR_NAME.fullmatch(name)[1]
        archive = self.directory / name
        manifest = archive.with_suffix(".dump.manifest")
        archive.write_bytes(b"synthetic backup")
        if checksum is None:
            checksum = hashlib.sha256(archive.read_bytes()).hexdigest()
        manifest.write_text(
            f"backup_id={backup_id}\ncreated_utc={backup_id}\ndatabase={database}\nsource_host=db1\n"
            f"archive={name}\nsha256={checksum}\narchive_validation=pg_restore --list\n",
            encoding="ascii",
        )
        return archive, manifest

    def report(self, minimum=1, recent_hours=48, daily_days=14, weekly_weeks=8):
        data = retention.inventory(self.directory, self.now)
        rows = retention.evaluate(data.items, self.now, minimum, recent_hours, daily_days, weekly_weeks, data.stable)
        return data, {item.name: (rolling, tiered, reason) for item, rolling, tiered, reason in rows}

    def test_empty_directory_reports_missing_reference_without_counting_it(self):
        data, rows = self.report()
        self.assertEqual(data.apparent_bytes, 0)
        self.assertFalse(any(item.complete or item.verified for item in data.items))
        self.assertEqual(rows[retention.REFERENCE_ARCHIVE][:2], ("PROTECTED", "PROTECTED"))
        self.assertIn("missing", rows[retention.REFERENCE_ARCHIVE][2])

    def test_corrupt_archive_and_bad_manifest_never_become_candidates(self):
        self.pair(timedelta(hours=1))
        corrupt, _ = self.pair(timedelta(days=70), checksum="0" * 64)
        bad_metadata, _ = self.pair(timedelta(days=71), database="wrong")
        data, rows = self.report()
        self.assertEqual(sum(item.complete for item in data.items), 3)
        self.assertEqual(sum(item.verified for item in data.items), 1)
        for path, reason in ((corrupt, "SHA-256"), (bad_metadata, "metadata")):
            with self.subTest(path=path.name):
                self.assertEqual(rows[path.name][:2], ("INVESTIGATE", "INVESTIGATE"))
                self.assertIn(reason, rows[path.name][2])

    def test_incomplete_unexpected_invalid_and_future_entries_are_excluded(self):
        self.pair(timedelta(hours=1))
        archive_only, missing_manifest = self.pair(timedelta(days=70))
        missing_manifest.unlink()
        missing_archive, _ = self.pair(timedelta(days=71))
        missing_archive.unlink()
        invalid = self.directory / "dr_demo-db1-20261131T000000Z.dump"
        unexpected = self.directory / "other.dump"
        directory = self.directory / ".backup-work"
        future, _ = self.pair(timedelta(seconds=-1))
        invalid.touch()
        unexpected.write_bytes(b"other")
        directory.mkdir()
        data, rows = self.report()
        for path in (archive_only, missing_archive, invalid, unexpected, directory, future):
            self.assertEqual(rows[path.name][:2], ("INVESTIGATE", "INVESTIGATE"))
        self.assertIn(f"missing {missing_archive.name}", rows[missing_archive.name][2])
        self.assertEqual(sum(item.verified for item in data.items), 1)

    def test_reference_is_protected_even_when_old_corrupt_or_incomplete(self):
        self.pair(timedelta(hours=1))
        archive, manifest = self.pair(name=retention.REFERENCE_ARCHIVE)
        _, rows = self.report(weekly_weeks=3)
        self.assertEqual(rows[archive.name], ("PROTECTED", "PROTECTED", "verified Phase 6 reference pair"))
        archive.write_bytes(b"changed fixture")
        _, rows = self.report(weekly_weeks=3)
        self.assertEqual(rows[archive.name][:2], ("PROTECTED", "PROTECTED"))
        self.assertIn("SHA-256", rows[archive.name][2])
        manifest.unlink()
        _, rows = self.report(weekly_weeks=3)
        self.assertEqual(rows[archive.name][:2], ("PROTECTED", "PROTECTED"))
        self.assertIn(manifest.name, rows[archive.name][2])

    def test_reference_manifest_alone_is_also_protected(self):
        archive, manifest = self.pair(name=retention.REFERENCE_ARCHIVE)
        archive.unlink()
        _, rows = self.report()
        self.assertTrue(manifest.exists())
        self.assertEqual(rows[archive.name][:2], ("PROTECTED", "PROTECTED"))
        self.assertIn(f"missing {archive.name}", rows[archive.name][2])

    def test_retention_cutoffs_are_inclusive_and_buckets_keep_newest(self):
        second = timedelta(seconds=1)
        self.pair(timedelta(hours=1))
        rolling_edge, _ = self.pair(timedelta(days=7))
        rolling_outside, _ = self.pair(timedelta(days=7) + second)
        recent_edge, _ = self.pair(timedelta(hours=48))
        daily_winner, _ = self.pair(timedelta(hours=48) + second)
        daily_older, _ = self.pair(timedelta(hours=49))
        daily_edge, _ = self.pair(timedelta(days=14))
        weekly_winner, _ = self.pair(timedelta(days=14) + second)
        weekly_older, _ = self.pair(timedelta(days=15))
        weekly_edge, _ = self.pair(timedelta(weeks=8))
        weekly_outside, _ = self.pair(timedelta(weeks=8) + second)
        _, rows = self.report()
        self.assertEqual(rows[rolling_edge.name][0], "KEEP")
        self.assertEqual(rows[rolling_outside.name][0], "CANDIDATE")
        for path in (recent_edge, daily_winner, daily_edge, weekly_winner, weekly_edge):
            self.assertEqual(rows[path.name][1], "KEEP", path.name)
        for path in (daily_older, weekly_older, weekly_outside):
            self.assertEqual(rows[path.name][1], "CANDIDATE", path.name)

    def test_minimum_uses_newest_verified_points_and_applies_to_both_policies(self):
        newest, _ = self.pair(timedelta(days=64))
        corrupt, _ = self.pair(timedelta(days=65), checksum="0" * 64)
        second, _ = self.pair(timedelta(days=66))
        third, _ = self.pair(timedelta(days=67))
        _, rows = self.report(minimum=2)
        self.assertEqual(rows[newest.name][:2], ("KEEP", "KEEP"))
        self.assertEqual(rows[second.name][:2], ("KEEP", "KEEP"))
        self.assertEqual(rows[corrupt.name][:2], ("INVESTIGATE", "INVESTIGATE"))
        self.assertEqual(rows[third.name][:2], ("CANDIDATE", "CANDIDATE"))
        _, rows = self.report(minimum=10)
        self.assertFalse(any("CANDIDATE" in row[:2] for row in rows.values()))

    def test_configurable_tier_horizons(self):
        self.pair(timedelta(minutes=1))
        older_daily, _ = self.pair(timedelta(hours=25))
        latest_daily, _ = self.pair(timedelta(hours=24, minutes=30))
        older_weekly, _ = self.pair(timedelta(days=18))
        _, rows = self.report(recent_hours=24, daily_days=10, weekly_weeks=2)
        self.assertEqual(rows[latest_daily.name][:2], ("KEEP", "KEEP"))
        self.assertEqual(rows[older_daily.name][:2], ("KEEP", "CANDIDATE"))
        self.assertEqual(rows[older_weekly.name][:2], ("CANDIDATE", "CANDIDATE"))

    def test_symlink_like_pair_members_are_excluded_without_reading(self):
        self.pair(timedelta(hours=1))
        archive, manifest = self.pair(timedelta(days=70))
        lstat = Path.lstat
        for fields in (
            {"st_mode": retention.stat.S_IFLNK},
            {"st_mode": retention.stat.S_IFREG, "st_file_attributes": retention.stat.FILE_ATTRIBUTE_REPARSE_POINT},
        ):
            with self.subTest(fields=fields):
                def fake_lstat(path):
                    return SimpleNamespace(**fields) if path == archive else lstat(path)

                with patch.object(Path, "lstat", fake_lstat), \
                        patch.object(retention, "verify_pair", wraps=retention.verify_pair) as verify:
                    data, rows = self.report()
                self.assertEqual(rows[archive.name][:2], ("INVESTIGATE", "INVESTIGATE"))
                self.assertIn("symlinked", rows[archive.name][2])
                self.assertFalse(any(call.args[1] == manifest for call in verify.call_args_list))
                self.assertEqual(sum(item.complete for item in data.items), 1)

    def test_symlinked_pair_member_is_not_read(self):
        self.pair(timedelta(hours=1))
        archive, manifest = self.pair(timedelta(days=70))
        target = self.directory / "target"
        archive.rename(target)
        try:
            archive.symlink_to(target)
        except (NotImplementedError, OSError) as error:
            self.skipTest(f"cannot make a symbolic link on this host: {error}")
        with patch.object(retention, "verify_pair", wraps=retention.verify_pair) as verify:
            data, rows = self.report()
        self.assertEqual(rows[archive.name][:2], ("INVESTIGATE", "INVESTIGATE"))
        self.assertIn("symlinked", rows[archive.name][2])
        self.assertFalse(any(call.args[1] == manifest for call in verify.call_args_list))
        self.assertEqual(sum(item.complete for item in data.items), 1)

    def test_file_changed_after_hash_is_not_a_candidate(self):
        self.pair(timedelta(hours=1))
        archive, _ = self.pair(timedelta(days=70))
        verify_pair = retention.verify_pair

        def verify(path, manifest, backup_id):
            verify_pair(path, manifest, backup_id)
            if path == archive:
                path.write_bytes(b"changed after validation")

        with patch.object(retention, "verify_pair", side_effect=verify):
            _, rows = self.report()
        self.assertEqual(rows[archive.name][:2], ("INVESTIGATE", "INVESTIGATE"))
        self.assertIn("changed", rows[archive.name][2])

    def test_directory_change_withholds_all_candidates(self):
        self.pair(timedelta(hours=1))
        old, _ = self.pair(timedelta(days=70))
        verify_pair = retention.verify_pair

        def verify(path, manifest, backup_id):
            verify_pair(path, manifest, backup_id)
            (self.directory / "added-during-scan").touch()

        with patch.object(retention, "verify_pair", side_effect=verify):
            data, rows = self.report()
        self.assertFalse(data.stable)
        self.assertEqual(rows[old.name][:2], ("KEEP", "KEEP"))
        self.assertIn("changed", rows[old.name][2])

    def test_cli_reports_counts_storage_and_growth_without_writing(self):
        self.pair(timedelta(hours=1))
        self.pair(name=retention.REFERENCE_ARCHIVE)
        before = {path.name: path.read_bytes() for path in self.directory.iterdir()}
        argv = ["retention_dry_run.py", "--backup-dir", str(self.directory), "--minimum-verified", "1"]
        output = io.StringIO()
        with patch.object(sys, "argv", argv), patch.object(retention, "datetime", wraps=datetime) as clock, \
                redirect_stdout(output):
            clock.now.return_value = self.now
            self.assertEqual(retention.main(), 0)
        result = output.getvalue()
        self.assertIn("Complete pairs: 2 | Verified pairs: 2", result)
        total = sum(len(data) for data in before.values())
        self.assertIn(f"Top-level regular files: {total:,} apparent bytes", result)
        self.assertIn(f"{total * 48:,} bytes/day", result)
        self.assertEqual({path.name: path.read_bytes() for path in self.directory.iterdir()}, before)

    def test_cli_has_no_destructive_mode_and_rejects_unordered_tiers(self):
        for args in (["--apply"], ["--delete"], ["--tier-recent-hours", "400"]):
            with self.subTest(args=args), patch.object(sys, "argv", ["retention_dry_run.py", *args]), \
                    redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
                retention.main()
            self.assertEqual(error.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
