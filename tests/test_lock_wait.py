"""Unattended restic commands wait for live locks (--retry-lock)."""

from __future__ import annotations

import contextlib
import unittest
from unittest import mock

import _support  # noqa: F401

from docker_backup import restic, util
from docker_backup.commands import check as check_cmd


def _retry_lock_value(argv):
    if "--retry-lock" not in argv:
        return None
    return argv[argv.index("--retry-lock") + 1]


class LockWaitBuilderTest(unittest.TestCase):
    def test_unattended_builders_wait_for_locks(self):
        for argv in (
            restic.build_backup("/repo", "/k.key", ["/opt/xibo"], [], ["docker-backup"]),
            restic.build_forget("/repo", "/k.key", {"daily": 7}, ["docker-backup"]),
            restic.build_copy("/off", "/k.key", "/repo"),
            restic.build_check("/repo", "/k.key"),
        ):
            with self.subTest(argv=argv):
                self.assertEqual(argv.count("--retry-lock"), 1)
                self.assertEqual(_retry_lock_value(argv), restic.LOCK_WAIT)

    def test_interactive_builders_fail_fast(self):
        for argv in (
            restic.build_init("/repo", "/k.key"),
            restic.build_restore("/repo", "/k.key", "latest", "/scratch"),
            restic.build_snapshots("/repo", "/k.key"),
        ):
            with self.subTest(argv=argv):
                self.assertNotIn("--retry-lock", argv)

    def test_probe_waits_only_when_asked(self):
        with mock.patch.object(restic.util, "run") as run:
            restic.repo_initialized("/repo", "/key")
            restic.repo_initialized("/repo", "/key", wait_for_lock=True)
        plain, waiting = (c.args[0] for c in run.call_args_list)
        self.assertNotIn("--retry-lock", plain)
        self.assertEqual(_retry_lock_value(waiting), restic.LOCK_WAIT)
        self.assertEqual(waiting[-2:], ["cat", "config"])

    def test_backup_run_probes_wait_for_locks(self):
        for call in (
            lambda: restic.ensure_init("/repo", "/key"),
            lambda: restic.ensure_init_offsite("/off", "/key", "/repo"),
        ):
            with mock.patch.object(restic.util, "run") as run:
                call()
            self.assertEqual(run.call_count, 1)  # repo exists → no init
            self.assertEqual(_retry_lock_value(run.call_args.args[0]), restic.LOCK_WAIT)


class LockedCheckTest(unittest.TestCase):
    def test_check_raises_when_still_locked(self):
        locked = util.CommandError(["restic"], restic.LOCKED_EXIT_CODE, "repository is locked")
        with mock.patch.object(restic.util, "run", side_effect=locked):
            with self.assertRaises(util.CommandError):
                restic.check("/repo", "/key")

    def test_check_reports_integrity_error_as_false(self):
        broken = util.CommandError(["restic"], 1, "pack is damaged")
        with mock.patch.object(restic.util, "run", side_effect=broken):
            self.assertFalse(restic.check("/repo", "/key"))

    def test_lock_is_recorded_as_unreachable_not_integrity_failure(self):
        cfg = {"repo": "/repo", "key_file": "/k.key", "offsite": "/off"}
        locked = util.CommandError(["restic"], restic.LOCKED_EXIT_CODE, "repository is locked")

        def probe(repo, key, wait_for_lock=False):
            self.assertTrue(wait_for_lock)
            if repo == "/off":
                raise locked
            return True

        written = {}
        with mock.patch.object(check_cmd.config, "list_names", return_value=["kudla"]), \
                mock.patch.object(check_cmd.config, "load", return_value=cfg), \
                mock.patch.object(check_cmd.runtime, "backend_env",
                                  return_value=contextlib.nullcontext()), \
                mock.patch.object(check_cmd.restic, "unlock"), \
                mock.patch.object(check_cmd.restic, "repo_initialized", side_effect=probe), \
                mock.patch.object(check_cmd.restic, "check", return_value=True), \
                mock.patch.object(check_cmd.status, "write_check_cache",
                                  side_effect=lambda at, stacks: written.update(stacks)), \
                mock.patch.object(check_cmd.util, "error") as error:
            rc = check_cmd._refresh_cache(None)

        self.assertEqual(rc, 1)
        self.assertEqual(written["kudla"]["status"], "error")
        self.assertEqual(
            written["kudla"]["error"],
            "offsite repo not reachable (restic rc=11, still locked after %s)" % restic.LOCK_WAIT,
        )
        # The timer run names the failed stack in the journal, not only in the cache.
        error.assert_called_once()
        self.assertIn("kudla", error.call_args.args[0])

    def test_refresh_cache_is_quiet_when_all_ok(self):
        cfg = {"repo": "/repo", "key_file": "/k.key"}
        with mock.patch.object(check_cmd.config, "list_names", return_value=["a"]), \
                mock.patch.object(check_cmd.config, "load", return_value=cfg), \
                mock.patch.object(check_cmd.runtime, "backend_env",
                                  return_value=contextlib.nullcontext()), \
                mock.patch.object(check_cmd.restic, "unlock"), \
                mock.patch.object(check_cmd.restic, "repo_initialized", return_value=True), \
                mock.patch.object(check_cmd.restic, "check", return_value=True), \
                mock.patch.object(check_cmd.status, "write_check_cache"), \
                mock.patch.object(check_cmd.util, "error") as error:
            self.assertEqual(check_cmd._refresh_cache(None), 0)
        error.assert_not_called()


if __name__ == "__main__":
    unittest.main()
