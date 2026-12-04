import os
import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

import firmware_publish as publish
import firmware_publish_rclone as adapter
import firmware_release as release

import test_firmware_release_tool as fixtures


NG = "Amlogic-ng.arm"
NE = "Amlogic-ne.aarch64"


class RclonePublishTests(unittest.TestCase):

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

        self.backend = adapter.RcloneLabBackend(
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

        return adapter.publish_rclone_lab(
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

    def test_idempotent_publication(self):

        self.run_publish()

        self.assertEqual(
            self.run_publish(),
            "ALREADY_PUBLISHED",
        )

    def test_revocation_preserves_package(self):

        self.run_publish()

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

        self.assertEqual(
            current.release_sequence, 2
        )

        self.assertTrue(
            self.backend.verify_package(
                self.publication
            )
        )

    def test_rollback_rejected(self):

        self.run_publish()
        self.run_publish(self.disabled)

        with self.assertRaisesRegex(
            publish.PublishError,
            "REMOTE_SEQUENCE_NOT_INCREASING",
        ):

            self.run_publish()

    def test_existing_package_conflict(self):

        path = (
            self.backend.directory
            / "releases"
            / self.publication.package.filename
        )

        path.write_bytes(b"existing")

        with self.assertRaisesRegex(
            publish.PublishError,
            "IMMUTABLE_PACKAGE_CONFLICT",
        ):

            self.run_publish()

        self.assertEqual(
            path.read_bytes(),
            b"existing",
        )

        self.assertEqual(
            self.backend.read_pair(),
            (None, None),
        )

    def test_same_size_corrupt_package(self):

        path = (
            self.backend.directory
            / "releases"
            / self.publication.package.filename
        )

        path.write_bytes(
            b"x" * self.publication.package.size_bytes
        )

        with self.assertRaisesRegex(
            publish.PublishError,
            "IMMUTABLE_PACKAGE_CONFLICT",
        ):

            self.run_publish()

    def test_recover_after_signature(self):

        with patch.object(
            self.backend,
            "write_manifest",
            side_effect=OSError("interruption"),
        ):

            with self.assertRaises(OSError):

                self.run_publish()

        self.assertTrue(
            self.backend.journal_path.exists()
        )

        # Simular una nueva ejecucion del administrador.

        self.backend = adapter.RcloneLabBackend(
            self.root,
            NG,
            laboratory=True,
        )

        self.assertEqual(
            self.run_publish(),
            "PUBLISHED",
        )

        self.assertFalse(
            self.backend.journal_path.exists()
        )

    def test_recover_interrupted_revocation(self):

        self.run_publish()

        with patch.object(
            self.backend,
            "write_manifest",
            side_effect=OSError("interruption"),
        ):

            with self.assertRaises(OSError):

                self.run_publish(self.disabled)

        self.backend = adapter.RcloneLabBackend(
            self.root,
            NG,
            laboratory=True,
        )

        self.assertEqual(
            self.run_publish(self.disabled),
            "PUBLISHED",
        )

    def test_no_authorization(self):

        with self.assertRaisesRegex(
            publish.PublishError,
            "PUBLICATION_NOT_AUTHORIZED",
        ):

            self.run_publish(authorized=False)

    def test_missing_package(self):

        self.run_publish()

        path = (
            self.backend.directory
            / "releases"
            / self.publication.package.filename
        )

        path.unlink()

        with self.assertRaisesRegex(
            publish.PublishError,
            "PUBLISHED_PACKAGE_MISSING",
        ):

            self.run_publish()

    def test_modified_config_rejected(self):

        self.backend.config.write_bytes(
            b"[mqfwlab]\ntype = invalid\n"
        )

        with self.assertRaisesRegex(
            publish.PublishError,
            "RCLONE_LAB_CONFIG_CHANGED",
        ):

            self.run_publish()

    def test_environment_remote_ignored(self):

        with patch.dict(
            os.environ,
            {
                "RCLONE_CONFIG_MQFWLAB_TYPE": "invalid",
            },
        ):

            self.assertEqual(
                self.run_publish(),
                "PUBLISHED",
            )

    def test_platform_isolation(self):

        ne = adapter.RcloneLabBackend(
            self.root,
            NE,
            laboratory=True,
        )

        self.run_publish()

        self.assertEqual(
            ne.read_pair(),
            (None, None),
        )

    def test_lab_authorization_required(self):

        with self.assertRaisesRegex(
            publish.PublishError,
            "RCLONE_LAB_REQUIRED",
        ):

            adapter.RcloneLabBackend(
                self.root,
                NG,
            )

    def test_local_publisher_rejects_rclone_backend(self):

        with self.assertRaisesRegex(
            publish.PublishError,
            "UNSUPPORTED_PUBLICATION_BACKEND",
        ):

            publish.publish_local(
                self.backend,
                self.enabled,
                self.public,
                authorized=True,
            )

    def test_oversized_metadata_rejected(self):

        path = (
            self.backend.directory
            / "manifest.json"
        )

        path.write_bytes(
            b"x" * 32768
        )

        with self.assertRaisesRegex(
            publish.PublishError,
            "INVALID_REMOTE_FILE",
        ):

            self.run_publish()


if __name__ == "__main__":

    unittest.main()
