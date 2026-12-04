import os
import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

import firmware_publish as publish
import firmware_release as release

import test_firmware_release_tool as fixtures


NG = "Amlogic-ng.arm"
NE = "Amlogic-ne.aarch64"


class FirmwarePublishTests(unittest.TestCase):

    def setUp(self):

        self.fixture = fixtures.FirmwareReleaseToolTests(
            "test_prepare_ng"
        )

        self.addCleanup(
            self.fixture.doCleanups
        )

        self.fixture.setUp()

        temporary = tempfile.TemporaryDirectory(
            dir="/tmp"
        )

        self.addCleanup(temporary.cleanup)

        self.root = Path(temporary.name)

        self.backend = publish.LocalBackend(
            self.root,
            NG,
            laboratory=True,
        )

        self.public = self.fixture.public

        self.publication, self.enabled = (
            self.fixture.prepare()
        )

        self.disabled = (
            self.fixture.root / "disabled"
        )

        release.disable_release(
            previous=self.enabled,
            target=NG,
            sequence=2,
            private_key=self.fixture.key,
            output=self.disabled,
        )

    def run_publish(self, folder=None, **options):

        arguments = {
            "authorized": True,
        }

        arguments.update(options)

        return publish.publish_local(
            self.backend,
            folder or self.enabled,
            self.public,
            **arguments,
        )

    def test_initial_publication(self):

        self.assertEqual(
            self.run_publish(),
            "PUBLISHED",
        )

        self.assertTrue(
            self.backend.verify_package(
                self.publication
            )
        )

        self.assertFalse(
            self.backend.journal_path.exists()
        )

    def test_idempotent_publication(self):

        self.run_publish()

        self.assertEqual(
            self.run_publish(),
            "ALREADY_PUBLISHED",
        )

    def test_authorization_required(self):

        with self.assertRaisesRegex(
            publish.PublishError,
            "PUBLICATION_NOT_AUTHORIZED",
        ):

            self.run_publish(authorized=False)

        self.assertEqual(
            self.backend.read_pair(),
            (None, None),
        )

    def test_disable_preserves_tar(self):

        self.run_publish()

        self.assertEqual(
            self.run_publish(self.disabled),
            "PUBLISHED",
        )

        self.assertTrue(
            self.backend.verify_package(
                self.publication
            )
        )

        current = publish.authenticate(
            self.backend.read_pair(),
            self.public,
            NG,
        )

        self.assertFalse(current.enabled)

        self.assertEqual(
            current.release_sequence, 2
        )

    def test_remote_rollback_rejected(self):

        self.run_publish()

        self.run_publish(self.disabled)

        before = self.backend.read_pair()

        with self.assertRaisesRegex(
            publish.PublishError,
            "REMOTE_SEQUENCE_NOT_INCREASING",
        ):

            self.run_publish()

        self.assertEqual(
            self.backend.read_pair(), before
        )

    def test_first_sequence_two_rejected(self):

        with self.assertRaisesRegex(
            publish.PublishError,
            "FIRST_REMOTE_SEQUENCE_MUST_BE_ONE",
        ):

            self.run_publish(self.disabled)

    def test_same_sequence_conflict(self):

        self.run_publish()

        conflicting = (
            self.fixture.root / "conflicting"
        )

        self.fixture.prepare(
            enabled=False,
            output=conflicting,
        )

        before = self.backend.read_pair()

        with self.assertRaisesRegex(
            publish.PublishError,
            "REMOTE_SEQUENCE_NOT_INCREASING",
        ):

            self.run_publish(conflicting)

        self.assertEqual(
            self.backend.read_pair(), before
        )

    def test_existing_tar_reused(self):

        self.run_publish()

        path = self.backend.package_path(
            self.publication
        )

        inode = path.stat().st_ino

        self.run_publish(self.disabled)

        self.assertEqual(
            path.stat().st_ino, inode
        )

    def test_immutable_tar_conflict(self):

        path = self.backend.package_path(
            self.publication
        )

        path.write_bytes(b"existing")
        path.chmod(0o600)

        with self.assertRaisesRegex(
            publish.PublishError,
            "IMMUTABLE_PACKAGE_CONFLICT",
        ):

            self.run_publish()

        self.assertEqual(
            path.read_bytes(), b"existing"
        )

        self.assertEqual(
            self.backend.read_pair(),
            (None, None),
        )

    def test_interruption_before_signature(self):

        with patch.object(
            self.backend,
            "write_signature",
            side_effect=OSError("interruption"),
        ):

            with self.assertRaises(OSError):
                self.run_publish()

        self.assertTrue(
            self.backend.journal_path.exists()
        )

        self.assertEqual(
            self.run_publish(), "PUBLISHED"
        )

    def test_interruption_after_signature(self):

        with patch.object(
            self.backend,
            "write_manifest",
            side_effect=OSError("interruption"),
        ):

            with self.assertRaises(OSError):
                self.run_publish()

        raw, signed = self.backend.read_pair()

        self.assertIsNone(raw)
        self.assertIsNotNone(signed)

        self.assertEqual(
            self.run_publish(), "PUBLISHED"
        )

    def test_interruption_after_manifest(self):

        original = self.backend.write_manifest

        def interrupted(raw):

            original(raw)
            raise OSError("interruption")

        with patch.object(
            self.backend,
            "write_manifest",
            side_effect=interrupted,
        ):

            with self.assertRaises(OSError):
                self.run_publish()

        self.assertTrue(
            self.backend.journal_path.exists()
        )

        self.assertEqual(
            self.run_publish(), "PUBLISHED"
        )

        self.assertFalse(
            self.backend.journal_path.exists()
        )

    def test_interrupted_revocation(self):

        self.run_publish()

        with patch.object(
            self.backend,
            "write_manifest",
            side_effect=OSError("interruption"),
        ):

            with self.assertRaises(OSError):
                self.run_publish(self.disabled)

        self.assertEqual(
            self.run_publish(self.disabled),
            "PUBLISHED",
        )

        current = publish.authenticate(
            self.backend.read_pair(),
            self.public,
            NG,
        )

        self.assertFalse(current.enabled)

    def test_other_release_during_recovery(self):

        with patch.object(
            self.backend,
            "write_signature",
            side_effect=OSError("interruption"),
        ):

            with self.assertRaises(OSError):
                self.run_publish()

        with self.assertRaisesRegex(
            publish.PublishError,
            "DIFFERENT_PENDING_PUBLICATION",
        ):

            self.run_publish(self.disabled)

    def test_external_metadata_change(self):

        with patch.object(
            self.backend,
            "write_signature",
            side_effect=OSError("interruption"),
        ):

            with self.assertRaises(OSError):
                self.run_publish()

        self.backend.write_manifest(b"unknown")

        before = self.backend.read_pair()

        with self.assertRaisesRegex(
            publish.PublishError,
            "UNEXPECTED_REMOTE_METADATA",
        ):

            self.run_publish()

        self.assertEqual(
            self.backend.read_pair(), before
        )

    def test_unsigned_partial_remote_rejected(self):

        self.backend.write_manifest(b"unknown")

        with self.assertRaisesRegex(
            publish.PublishError,
            "INCOMPLETE_REMOTE_PUBLICATION",
        ):

            self.run_publish()

    def test_publication_lock(self):

        with publish.locked(
            self.backend.lock_path
        ):

            with self.assertRaisesRegex(
                publish.PublishError,
                "PUBLICATION_LOCK_BUSY",
            ):

                self.run_publish()

    def test_cross_platform_rejected(self):

        self.backend = publish.LocalBackend(
            self.root,
            NE,
            laboratory=True,
        )

        with self.assertRaises(
            release.manifest.FirmwareManifestError
        ):

            self.run_publish()

    def test_lab_required(self):

        with self.assertRaisesRegex(
            publish.PublishError,
            "PUBLICATION_LAB_REQUIRED",
        ):

            publish.LocalBackend(self.root, NG)

    def test_missing_published_tar_detected(self):

        self.run_publish()

        self.backend.package_path(
            self.publication
        ).unlink()

        with self.assertRaisesRegex(
            publish.PublishError,
            "PUBLISHED_PACKAGE_MISSING",
        ):

            self.run_publish()



    def test_confirmed_metadata_disappearance(self):

        self.run_publish()

        history = publish.history_path(
            self.backend
        )

        self.assertTrue(history.is_file())

        before = history.read_bytes()

        (self.backend.directory / "manifest.json").unlink()
        (self.backend.directory / "manifest.sig").unlink()

        with self.assertRaisesRegex(
            publish.PublishError,
            "CONFIRMED_REMOTE_PUBLICATION_MISSING",
        ):
            self.run_publish()

        self.assertEqual(
            self.backend.read_pair(),
            (None, None),
        )

        self.assertEqual(
            history.read_bytes(), before
        )

    def test_confirmed_remote_sequence_rollback(self):

        self.run_publish()

        old_pair = self.backend.read_pair()

        self.run_publish(self.disabled)

        self.backend.write_signature(old_pair[1])
        self.backend.write_manifest(old_pair[0])

        with self.assertRaisesRegex(
            publish.PublishError,
            "CONFIRMED_REMOTE_SEQUENCE_ROLLBACK",
        ):
            self.run_publish(self.disabled)

    def test_history_same_sequence_conflict(self):

        self.run_publish()

        conflicting = (
            self.fixture.root / "conflicting-history"
        )

        self.fixture.prepare(
            enabled=False,
            output=conflicting,
        )

        raw = (
            conflicting / "manifest.json"
        ).read_bytes()

        signed = (
            conflicting / "manifest.sig"
        ).read_bytes()

        self.backend.write_signature(signed)
        self.backend.write_manifest(raw)

        with self.assertRaisesRegex(
            publish.PublishError,
            "CONFIRMED_REMOTE_SEQUENCE_CONFLICT",
        ):
            self.run_publish()

    def test_recover_after_history_commit(self):

        original = publish.save_history

        def interrupted(*args, **kwargs):

            original(*args, **kwargs)

            raise OSError("history committed")

        with patch.object(
            publish,
            "save_history",
            side_effect=interrupted,
        ):

            with self.assertRaises(OSError):
                self.run_publish()

        self.assertTrue(
            publish.history_path(
                self.backend
            ).exists()
        )

        self.assertTrue(
            self.backend.journal_path.exists()
        )

        self.assertEqual(
            self.run_publish(),
            "PUBLISHED",
        )

        self.assertFalse(
            self.backend.journal_path.exists()
        )

    def test_corrupted_history_rejected(self):

        self.run_publish()

        history = publish.history_path(
            self.backend
        )

        history.write_bytes(b"invalid")

        before = self.backend.read_pair()

        with self.assertRaises(ValueError):

            self.run_publish(self.disabled)

        self.assertEqual(
            self.backend.read_pair(), before
        )

    def test_failed_journal_write_preserves_metadata(self):

        original = publish.atomic_write

        def interrupted(path, raw):

            if path == self.backend.journal_path:

                raise OSError("journal unavailable")

            return original(path, raw)

        with patch.object(
            publish,
            "atomic_write",
            side_effect=interrupted,
        ):

            with self.assertRaises(OSError):
                self.run_publish()

        self.assertEqual(
            self.backend.read_pair(),
            (None, None),
        )

        self.assertEqual(
            self.run_publish(),
            "PUBLISHED",
        )

    def test_journal_requires_directory_sync(self):

        self.run_publish()

        old_pair = self.backend.read_pair()

        original = release.sync_directory

        def interrupted(path):

            if self.backend.journal_path.exists():

                raise OSError("directory sync failed")

            return original(path)

        with patch.object(
            release,
            "sync_directory",
            side_effect=interrupted,
        ):

            with self.assertRaises(OSError):
                self.run_publish(self.disabled)

        self.assertEqual(
            self.backend.read_pair(),
            old_pair,
        )

        self.assertEqual(
            self.run_publish(self.disabled),
            "PUBLISHED",
        )

    def test_history_file_private_permissions(self):

        self.run_publish()

        self.assertEqual(
            publish.history_path(
                self.backend
            ).stat().st_mode & 0o777,
            0o600,
        )


if __name__ == "__main__":
    unittest.main()
