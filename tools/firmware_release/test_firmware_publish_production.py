import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

import firmware_publish as publish
import firmware_publish_production as production
import firmware_release as release
import firmware_publish_github as github_publish

import test_firmware_release_tool as fixtures

from lib import firmware_trust as trust


NG = "Amlogic-ng.arm"
NE = "Amlogic-ne.aarch64"


class ProductionPublishTests(unittest.TestCase):

    def setUp(self):

        self.fixture = fixtures.FirmwareReleaseToolTests(
            "test_prepare_ng"
        )

        self.addCleanup(
            self.fixture.doCleanups
        )

        self.fixture.setUp()

        temporary = tempfile.TemporaryDirectory()

        self.addCleanup(temporary.cleanup)

        self.root = Path(temporary.name)

        (self.root / "keys").mkdir(mode=0o700)
        (self.root / "state").mkdir(mode=0o700)

        self.config = self.root / "rclone.conf"

        release.write_new(
            self.config,
            b"[masqelec]\ntype = drive\n",
        )

        self.public = self.fixture.public

        release.write_new(
            self.root / "keys/public.pem",
            self.public,
        )

        release.write_new(
            self.root / "keys/public.sha256",
            trust.public_key_fingerprint(
                self.public
            ).encode("ascii") + b"\n",
        )

        self.publication, self.folder = (
            self.fixture.prepare()
        )

    def backend(self, target=NG):

        production.private_directory(self.root)
        production.private_directory(
            self.root / "state"
        )

        public = production.validate_public_key(
            self.root
        )

        return github_publish.GitHubBackend(
            self.root, target, public
        )



    def test_persistent_state(self):

        first = self.backend()
        second = self.backend()

        self.assertEqual(
            first.journal_path,
            second.journal_path,
        )

        self.assertEqual(
            first.lock_path,
            second.lock_path,
        )

        self.assertEqual(
            first.journal_path.parent,
            self.root / "state/21" / NG,
        )

    def test_platform_state_isolation(self):

        self.assertNotEqual(
            self.backend(NG).journal_path,
            self.backend(NE).journal_path,
        )

    def test_no_authorization(self):

        with patch.object(
            github_publish,
            "gh_run",
        ) as run:

            with self.assertRaisesRegex(
                publish.PublishError,
                "PRODUCTION_PUBLICATION_NOT_AUTHORIZED",
            ):

                production.publish_production(
                    root=self.root,
                    target=NG,
                    folder=self.folder,
                )

            run.assert_not_called()

    def test_offline_inspection(self):

        with patch.object(
            github_publish,
            "gh_run",
        ) as run:

            result = production.inspect_publication(
                root=self.root,
                target=NG,
                folder=self.folder,
            )

            self.assertEqual(
                result,
                self.publication,
            )

            run.assert_not_called()


    def test_state_mode_required(self):

        (self.root / "state").chmod(0o755)

        with self.assertRaisesRegex(
            publish.PublishError,
            "ADMINISTRATIVE_DIRECTORY_NOT_PRIVATE",
        ):

            self.backend()






    def test_key_fingerprint_mismatch(self):

        path = self.root / "keys/public.sha256"

        path.write_bytes(b"0" * 64 + b"\n")

        with self.assertRaisesRegex(
            publish.PublishError,
            "ADMINISTRATIVE_PUBLIC_KEY_MISMATCH",
        ):

            self.backend()

    def test_invalid_publication_no_remote(self):

        with patch.object(
            github_publish.trust,
            "load_trusted_public_key",
            return_value=self.public,
        ):

            with patch.object(
                github_publish, "gh_run"
            ) as run:

                with self.assertRaises(
                    release.manifest.FirmwareManifestError
                ):

                    production.publish_production(
                        root=self.root,
                        target=NE,
                        folder=self.folder,
                        authorized=True,
                    )

                run.assert_not_called()


    def test_dry_run_cli(self):

        with patch.object(
            github_publish,
            "gh_run",
        ) as run:

            result = release.main([
                "publish",
                "--target", NG,
                "--folder", str(self.folder),
                "--admin-root", str(self.root),
            ])

            self.assertEqual(result, 0)

            run.assert_not_called()

    def test_admin_root_inside_git_rejected(self):

        (self.root / ".git").mkdir()

        with self.assertRaisesRegex(
            publish.PublishError,
            "ADMINISTRATIVE_STATE_INSIDE_GIT",
        ):

            self.backend()


if __name__ == "__main__":

    unittest.main()
