"""Exercise monitoring with synthetic files and mocked system responses only."""

from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
import hashlib
import io
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import monitor_backups as monitor


class ArchiveChecks(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.directory = Path(work.name)
        self.now = datetime(2026, 11, 24, 20, tzinfo=timezone.utc)

    def pair(self, age=10, checksum=None, database="dr_demo", archive_data=b"synthetic archive"):
        stamp = (self.now - timedelta(minutes=age)).strftime("%Y%m%dT%H%M%SZ")
        archive = self.directory / f"dr_demo-db1-{stamp}.dump"
        archive.write_bytes(archive_data)
        manifest = archive.with_suffix(".dump.manifest")
        digest = checksum if checksum is not None else hashlib.sha256(archive.read_bytes()).hexdigest()
        manifest.write_text(
            f"backup_id={stamp}\ncreated_utc={stamp}\ndatabase={database}\nsource_host=db1\n"
            f"archive={archive.name}\nsha256={digest}\narchive_validation=pg_restore --list\n",
            encoding="ascii",
        )
        return archive, manifest

    def checks(self):
        return monitor.check_archives(self.directory, self.now)

    def test_healthy_pair_spanning_multiple_hash_chunks(self):
        self.pair(archive_data=b"synthetic archive" * 70_000)
        checks = self.checks()
        self.assertTrue(any(c.area == "integrity" and c.level == monitor.OK for c in checks))
        self.assertEqual(max(c.level for c in checks), monitor.OK)

    def test_missing_archives(self):
        self.assertIn(monitor.Check(monitor.CRITICAL, "freshness", "no complete archive/manifest pair"), self.checks())

    def test_missing_manifest_cannot_satisfy_freshness(self):
        archive, manifest = self.pair()
        manifest.unlink()
        old = (self.now - timedelta(minutes=20)).timestamp()
        os.utime(archive, (old, old))
        results = self.checks()
        self.assertTrue(any(c.level == monitor.WARNING and "missing its manifest" in c.message for c in results))
        self.assertEqual(max(c.level for c in results), monitor.CRITICAL)

    def test_recent_incomplete_pair_does_not_replace_verified_pair(self):
        valid, _ = self.pair(age=10)
        incomplete, manifest = self.pair(age=1)
        manifest.unlink()
        os.utime(incomplete, (self.now.timestamp(), self.now.timestamp()))
        checks = self.checks()
        self.assertTrue(any(c.area == "integrity" and valid.name in c.message for c in checks))
        self.assertEqual(max(c.level for c in checks), monitor.OK)

    def test_freshness_thresholds_inclusive(self):
        for minutes, expected in [(29, monitor.OK), (30, monitor.WARNING), (45, monitor.CRITICAL)]:
            with self.subTest(minutes=minutes):
                archive, manifest = self.pair(age=minutes)
                self.assertEqual(next(c.level for c in self.checks() if c.area == "freshness"), expected)
                archive.unlink()
                manifest.unlink()

    def test_newest_pair_checksum_mismatch_does_not_fall_back(self):
        self.pair(age=25)
        bad, _ = self.pair(age=10, checksum="0" * 64)
        result = next(c for c in self.checks() if c.area == "integrity")
        self.assertEqual(result.level, monitor.CRITICAL)
        self.assertIn(bad.name, result.message)
        self.assertIn("does not match", result.message)

    def test_metadata_mismatch(self):
        self.pair(database="wrong")
        self.assertTrue(any(c.level == monitor.CRITICAL and "metadata" in c.message for c in self.checks()))

    def test_future_timestamp_and_stale_work(self):
        self.pair(age=-1)
        work = self.directory / ".backup-synthetic"
        work.mkdir()
        old = (self.now - timedelta(minutes=16)).timestamp()
        os.utime(work, (old, old))
        checks = self.checks()
        self.assertTrue(any(c.level == monitor.CRITICAL and "future" in c.message for c in checks))
        self.assertTrue(any(c.level == monitor.WARNING and c.area == "controller staging" for c in checks))


class RuntimeChecks(unittest.TestCase):
    def test_disabled_schedule_not_masked_by_successful_service(self):
        timer = {"LoadState": "loaded", "UnitFileState": "disabled", "ActiveState": "inactive"}
        service = {"LoadState": "loaded", "ActiveState": "inactive", "Result": "success",
                   "ExecMainExitTimestampMonotonic": "1234"}
        with patch.object(monitor, "systemd_properties", side_effect=[timer, service]):
            checks = monitor.check_systemd()
        self.assertEqual([c.level for c in checks], [monitor.CRITICAL, monitor.OK])

    def test_timeout_and_failed_execution(self):
        timer = {"LoadState": "loaded", "UnitFileState": "enabled", "ActiveState": "active", "SubState": "waiting"}
        for result in ("timeout", "exit-code"):
            with self.subTest(result=result):
                service = {"LoadState": "loaded", "ActiveState": "failed", "Result": result}
                with patch.object(monitor, "systemd_properties", side_effect=[timer, service]):
                    schedule, execution = monitor.check_systemd()
                self.assertEqual(schedule.level, monitor.OK)
                self.assertEqual(execution.level, monitor.CRITICAL)
                self.assertIn("timed out" if result == "timeout" else "failed", execution.message)

    def test_backup_in_progress_has_pending_result(self):
        timer = {"LoadState": "loaded", "UnitFileState": "enabled", "ActiveState": "active", "SubState": "running"}
        service = {"LoadState": "loaded", "ActiveState": "activating", "Result": "success",
                   "ExecMainExitTimestampMonotonic": "0"}
        with patch.object(monitor, "systemd_properties", side_effect=[timer, service]):
            schedule, execution = monitor.check_systemd()
        self.assertEqual(schedule.level, monitor.OK)
        self.assertEqual(execution.level, monitor.OK)
        self.assertIn("result is pending", execution.message)

    def test_no_completed_service_run(self):
        timer = {"LoadState": "loaded", "UnitFileState": "enabled", "ActiveState": "active", "SubState": "waiting"}
        service = {"LoadState": "loaded", "ActiveState": "inactive", "Result": "success",
                   "ExecMainExitTimestampMonotonic": "0"}
        with patch.object(monitor, "systemd_properties", side_effect=[timer, service]):
            _, execution = monitor.check_systemd()
        self.assertEqual(execution.level, monitor.WARNING)

    def test_unavailable_db1(self):
        with patch.object(monitor, "command_output", return_value=None) as run:
            result = monitor.check_db1(75, 90)[0]
        self.assertEqual(result.level, monitor.CRITICAL)
        self.assertIn("unavailable", result.message)
        argv, _ = run.call_args.args
        self.assertIn("StrictHostKeyChecking=yes", argv)
        self.assertIn("UserKnownHostsFile=/etc/dr-demo/backup-known-hosts", argv)
        self.assertEqual(argv[argv.index("-i") + 1], "/home/vagrant/.ssh/ansible_ed25519")

    def test_explicit_identity_is_passed_to_ssh(self):
        identity = "/run/credentials/dr-demo-backup-monitor.service/db1-ssh-key"
        ok = monitor.Check(monitor.OK, "fixture", "healthy")
        output = io.StringIO()
        with patch.object(sys, "argv", ["monitor_backups.py", "--ssh-identity", identity]), \
                patch.object(monitor, "check_archives", return_value=[ok]), \
                patch.object(monitor, "check_systemd", return_value=[ok]), \
                patch.object(monitor, "check_controller_disk", return_value=ok), \
                patch.object(monitor, "command_output", return_value=None) as run, redirect_stdout(output):
            self.assertEqual(monitor.main(), monitor.CRITICAL)
        argv, _ = run.call_args.args
        self.assertEqual(argv[0], "/usr/bin/ssh")
        self.assertEqual(argv[argv.index("-i") + 1], identity)
        self.assertNotIn(str(monitor.DEFAULT_SSH_IDENTITY), argv)
        self.assertIn("StrictHostKeyChecking=yes", argv)
        self.assertIn("OK fixture: healthy", output.getvalue())
        self.assertIn("CRITICAL overall", output.getvalue())

    def test_db1_capacity_uses_bytes_and_inodes(self):
        response = '{"capacity": [[25, 100, 100, 100], [100, 100, 10, 100]], "stale": 1}'
        with patch.object(monitor, "command_output", return_value=response):
            results = monitor.check_db1(75, 90)
        self.assertEqual([c.level for c in results], [monitor.WARNING, monitor.CRITICAL, monitor.WARNING])

    def test_exit_status_is_highest_severity(self):
        check = monitor.Check
        for level in (monitor.OK, monitor.WARNING, monitor.CRITICAL):
            with self.subTest(level=level), patch.object(sys, "argv", ["monitor_backups.py"]), \
                 patch.object(monitor, "check_archives", return_value=[check(level, "archive", "fixture")]), \
                 patch.object(monitor, "check_systemd", return_value=[]), \
                 patch.object(monitor, "check_controller_disk", return_value=check(monitor.OK, "disk", "fixture")), \
                 patch.object(monitor, "check_db1", return_value=[]), redirect_stdout(io.StringIO()) as output:
                self.assertEqual(monitor.main(), level)
                self.assertIn(f"{monitor.STATUS_NAMES[level]} overall", output.getvalue())


if __name__ == "__main__":
    unittest.main()
