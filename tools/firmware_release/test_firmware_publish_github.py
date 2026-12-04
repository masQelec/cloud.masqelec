import json
import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

import firmware_publish as publish
import firmware_publish_github as github_publish
import firmware_publish_production as production
import firmware_release as release

import test_firmware_release_tool as fixtures

from lib import firmware_github as github


NG = "Amlogic-ng.arm"
NE = "Amlogic-ne.aarch64"


class FakeBackend:

    def __init__(self, root, target):

        self.target = target

        self.lock_path = root / "publisher.lock"

        self.journal_path = (
            root / "publication.json"
        )

        self.current = (None, None)

        self.packages = {}

        self.events = []

    def read_pair(self):

        return self.current

    def put_package(self, publication, source):

        self.events.append("package")

        tag = github.release_tag(publication)

        raw = source.read_bytes()

        if tag in self.packages:

            publish.require(
                self.packages[tag] == raw,
                "IMMUTABLE_PACKAGE_CONFLICT",
            )

        self.packages[tag] = raw

    def verify_package(self, publication):

        import hashlib

        raw = self.packages.get(
            github.release_tag(publication)
        )

        return (
            raw is not None
            and len(raw)
            == publication.package.size_bytes
            and hashlib.sha256(raw).hexdigest()
            == publication.package.sha256
        )

    def write_pair(self, expected, pair):

        publish.require(
            self.current == expected,
            "REMOTE_PUBLICATION_CHANGED",
        )

        self.events.append("commit")

        self.current = pair

    def verify_public_metadata(self, pair):

        publish.require(
            self.current == pair,
            "PUBLIC_METADATA_NOT_CONVERGED",
        )

        self.events.append("readback")


class GitHubPublisherTests(unittest.TestCase):

    def setUp(self):

        fixture = fixtures.FirmwareReleaseToolTests(
            "test_prepare_ng"
        )

        self.addCleanup(
            fixture.doCleanups
        )

        fixture.setUp()

        self.fixture = fixture

        self.public = fixture.public

        self.initial, self.initial_folder = (
            fixture.prepare(
                enabled=False,
            )
        )

        self.initial_pair = (
            (self.initial_folder
             / "manifest.json").read_bytes(),
            (self.initial_folder
             / "manifest.sig").read_bytes(),
        )

        self.enabled, self.enabled_folder = (
            fixture.prepare(
                sequence=2,
                enabled=True,
                previous=self.initial_folder,
                output=fixture.root / "enabled-2",
            )
        )

        self.disabled_folder = (
            fixture.root / "disabled-3"
        )

        release.disable_release(
            previous=self.enabled_folder,
            target=NG,
            sequence=3,
            private_key=fixture.key,
            output=self.disabled_folder,
        )

        temporary = tempfile.TemporaryDirectory()

        self.addCleanup(temporary.cleanup)

        self.root = Path(temporary.name)

        self.backend = FakeBackend(
            self.root, NG
        )

    def run_publish(self, folder=None):

        return github_publish.atomic_transaction(
            self.backend,
            folder or self.initial_folder,
            self.public,
            initial_pair=self.initial_pair,
        )

    def test_initial_bootstrap(self):

        self.assertEqual(
            self.run_publish(),
            "PUBLISHED",
        )

        self.assertEqual(
            self.backend.current,
            self.initial_pair,
        )

        self.assertEqual(
            self.backend.packages,
            {},
        )

    def test_initial_enabled_blocked(self):

        with self.assertRaises(
            publish.PublishError
        ):

            self.run_publish(
                self.enabled_folder
            )

        self.assertEqual(
            self.backend.events, []
        )

    def test_enabled_publication(self):

        self.run_publish()

        self.backend.events.clear()

        self.assertEqual(
            self.run_publish(
                self.enabled_folder
            ),
            "PUBLISHED",
        )

        self.assertTrue(
            self.backend.verify_package(
                self.enabled
            )
        )

        self.assertEqual(
            self.backend.events[0:2],
            ["package", "commit"],
        )

    def test_idempotent(self):

        self.run_publish()

        self.assertEqual(
            self.run_publish(),
            "ALREADY_PUBLISHED",
        )

    def test_rollback_rejected(self):

        self.run_publish()

        self.run_publish(
            self.enabled_folder
        )

        with self.assertRaisesRegex(
            publish.PublishError,
            "REMOTE_SEQUENCE_NOT_INCREASING",
        ):

            self.run_publish()

    def test_revocation_preserves_package(self):

        self.run_publish()

        self.run_publish(
            self.enabled_folder
        )

        before = dict(
            self.backend.packages
        )

        self.run_publish(
            self.disabled_folder
        )

        self.assertEqual(
            self.backend.packages,
            before,
        )

    def test_interruption_before_package(self):

        self.run_publish()

        with patch.object(
            self.backend,
            "put_package",
            side_effect=OSError("interruption"),
        ):

            with self.assertRaises(OSError):

                self.run_publish(
                    self.enabled_folder
                )

        self.assertTrue(
            self.backend.journal_path.exists()
        )

        self.assertEqual(
            self.backend.current,
            self.initial_pair,
        )

        self.assertEqual(
            self.run_publish(
                self.enabled_folder
            ),
            "PUBLISHED",
        )

    def test_interruption_before_commit(self):

        self.run_publish()

        with patch.object(
            self.backend,
            "write_pair",
            side_effect=OSError("interruption"),
        ):

            with self.assertRaises(OSError):

                self.run_publish(
                    self.enabled_folder
                )

        self.assertTrue(
            self.backend.journal_path.exists()
        )

        self.assertTrue(
            self.backend.verify_package(
                self.enabled
            )
        )

        self.assertEqual(
            self.run_publish(
                self.enabled_folder
            ),
            "PUBLISHED",
        )

    def test_interruption_after_commit(self):

        self.run_publish()

        original = self.backend.write_pair

        def interrupted(*args):

            original(*args)

            raise OSError("interruption")

        with patch.object(
            self.backend,
            "write_pair",
            side_effect=interrupted,
        ):

            with self.assertRaises(OSError):

                self.run_publish(
                    self.enabled_folder
                )

        self.assertEqual(
            self.run_publish(
                self.enabled_folder
            ),
            "PUBLISHED",
        )

    def test_public_metadata_not_converged(self):

        self.run_publish()

        with patch.object(
            self.backend,
            "verify_public_metadata",
            side_effect=publish.PublishError(
                "PUBLIC_METADATA_NOT_CONVERGED"
            ),
        ):

            with self.assertRaisesRegex(
                publish.PublishError,
                "PUBLIC_METADATA_NOT_CONVERGED",
            ):

                self.run_publish(
                    self.enabled_folder
                )

        self.assertTrue(
            self.backend.journal_path.exists()
        )

        self.assertEqual(
            self.run_publish(
                self.enabled_folder
            ),
            "PUBLISHED",
        )

    def test_pending_different_publication(self):

        self.run_publish()

        with patch.object(
            self.backend,
            "write_pair",
            side_effect=OSError("interruption"),
        ):

            with self.assertRaises(OSError):

                self.run_publish(
                    self.enabled_folder
                )

        with self.assertRaisesRegex(
            publish.PublishError,
            "DIFFERENT_PENDING_PUBLICATION",
        ):

            self.run_publish(
                self.disabled_folder
            )

    def test_remote_disappearance(self):

        self.run_publish()

        self.backend.current = (None, None)

        with self.assertRaisesRegex(
            publish.PublishError,
            "CONFIRMED_REMOTE_PUBLICATION_MISSING",
        ):

            self.run_publish()

    def test_missing_published_asset(self):

        self.run_publish()

        self.run_publish(
            self.enabled_folder
        )

        self.backend.packages.clear()

        with self.assertRaisesRegex(
            publish.PublishError,
            "PUBLISHED_PACKAGE_MISSING",
        ):

            self.run_publish(
                self.enabled_folder
            )

    def test_lock_required(self):

        with publish.locked(
            self.backend.lock_path
        ):

            with self.assertRaisesRegex(
                publish.PublishError,
                "PUBLICATION_LOCK_BUSY",
            ):

                self.run_publish()

    def test_production_no_authorization(self):

        with patch.object(
            github_publish, "gh_run"
        ) as run:

            with self.assertRaisesRegex(
                publish.PublishError,
                "PRODUCTION_PUBLICATION_NOT_AUTHORIZED",
            ):

                production.publish_production(
                    root=self.root,
                    target=NG,
                    folder=self.initial_folder,
                )

            run.assert_not_called()

    def test_commit_has_expected_head(self):

        (self.root / "state").mkdir(
            mode=0o700
        )

        backend = github_publish.GitHubBackend(
            self.root, NG, self.public
        )

        head = "a" * 40

        with patch.object(
            backend,
            "snapshot",
            return_value=(
                head, (None, None)
            ),
        ):

            with patch.object(
                github_publish,
                "api",
                return_value={
                    "data": {
                        "createCommitOnBranch": {
                            "commit": {
                                "oid": "b" * 40
                            },
                        },
                    },
                },
            ) as request:

                backend.write_pair(
                    (None, None),
                    self.initial_pair,
                )

        payload = request.call_args.args[1]

        data = payload["variables"]["input"]

        self.assertEqual(
            data["expectedHeadOid"], head
        )

        self.assertEqual(
            data["branch"]["branchName"], "21"
        )

        self.assertEqual(
            data["branch"][
                "repositoryNameWithOwner"
            ],
            "masQelec/cloud.masqelec",
        )

        self.assertEqual(
            data["fileChanges"]["additions"][0]["path"],
            github.publication_path(NG),
        )

    def test_concurrent_commit_rejected(self):

        (self.root / "state").mkdir(
            mode=0o700
        )

        backend = github_publish.GitHubBackend(
            self.root, NG, self.public
        )

        with patch.object(
            backend,
            "snapshot",
            return_value=(
                "a" * 40,
                (None, None),
            ),
        ):

            with patch.object(
                github_publish,
                "api",
                return_value={
                    "errors": [
                        {"message": "head changed"}
                    ],
                },
            ):

                with self.assertRaisesRegex(
                    publish.PublishError,
                    "GITHUB_COMMIT_REJECTED",
                ):

                    backend.write_pair(
                        (None, None),
                        self.initial_pair,
                    )


if __name__ == "__main__":

    unittest.main()
