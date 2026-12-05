"""Schema 2: pruebas criptograficas y administrativas locales."""

import json
import unittest

import firmware_release as release
import firmware_publish as publish

import test_firmware_release_tool as fixtures

from lib import firmware_manifest as manifest
from lib import firmware_signature as signature
from lib import firmware_version as version
from lib import firmware_github as github
from lib import firmware_policy as policy


NG = "Amlogic-ng.arm"
NE = "Amlogic-ne.aarch64"


class FirmwareSchema2Tests(unittest.TestCase):

    def setUp(self):

        self.fixture = fixtures.FirmwareReleaseToolTests(
            "test_prepare_ng"
        )

        self.addCleanup(self.fixture.doCleanups)

        self.fixture.setUp()

    def prepare(self, **overrides):

        options = {
            "source_versions": None,
            "same_generation": True,
            "minimum_addon_version": "2.3.20",
        }

        options.update(overrides)

        return self.fixture.prepare(**options)

    def verify(self, folder, target):

        return release.verify_release(
            folder,
            target,
            self.fixture.public,
        )[0]

    def test_signed_ng(self):

        publication, folder = self.prepare(target=NG)

        self.assertEqual(publication.schema, 2)
        self.assertIsNone(publication.source_versions)

        raw = json.loads(
            (folder / "manifest.json").read_bytes()
        )

        self.assertNotIn("source_versions", raw)
        self.assertEqual(
            raw["minimum_addon_version"], "2.3.20"
        )

        self.assertEqual(
            self.verify(folder, NG), publication
        )

    def test_signed_ne(self):

        publication, folder = self.prepare(target=NE)

        self.assertEqual(publication.schema, 2)
        self.assertEqual(publication.target, NE)
        self.assertIsNone(publication.source_versions)

        self.assertEqual(
            self.verify(folder, NE), publication
        )

    def test_signed_publication_envelope(self):

        publication, folder = self.prepare()

        raw = (folder / "manifest.json").read_bytes()
        signed = (folder / "manifest.sig").read_bytes()

        envelope = github.encode_publication(
            raw, signed
        )

        self.assertEqual(
            json.loads(envelope)["schema"], 1
        )

        pair = github.decode_publication(envelope)

        self.assertEqual(pair, (raw, signed))

        authenticated = manifest.authenticate_manifest(
            pair[0],
            pair[1],
            self.fixture.public,
            NG,
        )

        self.assertEqual(authenticated, publication)

    def test_authenticated_old_client_eligible(self):

        _, folder = self.prepare()

        publication = self.verify(folder, NG)

        for source in (
            "21.0", "21.1", "21.2",
            "21.2.2", "21.2.3",
            "21.2.4", "21.2.5",
        ):

            with self.subTest(source=source):

                self.assertEqual(
                    manifest.evaluate_release(
                        publication,
                        version.FirmwareIdentity(source),
                        "2.3.20",
                    ),
                    version.UPDATE_AVAILABLE,
                )

    def test_signed_manifest_tampered(self):

        _, folder = self.prepare()

        path = folder / "manifest.json"

        data = json.loads(path.read_bytes())

        data["minimum_addon_version"] = "2.3.19"

        path.write_bytes(
            release.canonical_json(data)
        )

        with self.assertRaises(
            signature.FirmwareSignatureError
        ):

            self.verify(folder, NG)

    def test_signed_cross_platform_blocked(self):

        _, folder = self.prepare(target=NG)

        with self.assertRaises(
            manifest.FirmwareManifestError
        ):

            self.verify(folder, NE)

    def test_schema2_requires_new_director(self):

        with self.assertRaisesRegex(
            release.ReleaseToolError,
            "SCHEMA2_DIRECTOR_MINIMUM_REQUIRED",
        ):

            self.prepare(
                minimum_addon_version="2.3.19"
            )

    def test_conflicting_source_policies(self):

        for sources in ([], ["21.2.5"], ["*"]):

            with self.subTest(sources=sources):

                with self.assertRaisesRegex(
                    release.ReleaseToolError,
                    "CONFLICTING_SOURCE_POLICIES",
                ):

                    self.prepare(
                        source_versions=sources
                    )

    def test_missing_source_policy(self):

        with self.assertRaisesRegex(
            release.ReleaseToolError,
            "INVALID_SOURCE_VERSIONS",
        ):

            self.prepare(
                same_generation=False
            )

    def test_invalid_source_policy_type(self):

        with self.assertRaisesRegex(
            release.ReleaseToolError,
            "INVALID_SOURCE_POLICY",
        ):

            self.prepare(same_generation=1)

    def test_schema1_to_schema2_publication(self):

        self.assertFalse(policy.RUNTIME_ENABLED)

        prior, previous = self.fixture.prepare(
            enabled=False
        )

        self.assertEqual(prior.schema, 1)

        publication, folder = self.prepare(
            sequence=2,
            previous=previous,
        )

        self.assertEqual(publication.schema, 2)
        self.assertEqual(publication.release_sequence, 2)

        root = self.fixture.root / "remote"
        root.mkdir(mode=0o700)

        backend = publish.LocalBackend(
            root, NG, laboratory=True
        )

        self.assertEqual(
            publish.publish_local(
                backend,
                previous,
                self.fixture.public,
                authorized=True,
            ),
            "PUBLISHED",
        )

        self.assertEqual(
            publish.publish_local(
                backend,
                folder,
                self.fixture.public,
                authorized=True,
            ),
            "PUBLISHED",
        )

        observed = publish.authenticate(
            backend.read_pair(),
            self.fixture.public,
            NG,
        )

        self.assertEqual(observed, publication)

        self.assertFalse(
            backend.journal_path.exists()
        )

        history, _ = publish.read_history(
            backend,
            self.fixture.public,
        )

        self.assertEqual(history, publication)

        self.assertTrue(
            backend.verify_package(publication)
        )

        self.assertEqual(
            publish.publish_local(
                backend,
                folder,
                self.fixture.public,
                authorized=True,
            ),
            "ALREADY_PUBLISHED",
        )

        # La publicacion anterior no puede sustituir
        # a la nueva secuencia.
        with self.assertRaises(
            publish.PublishError
        ):

            publish.publish_local(
                backend,
                previous,
                self.fixture.public,
                authorized=True,
            )

        self.assertEqual(
            publish.authenticate(
                backend.read_pair(),
                self.fixture.public,
                NG,
            ),
            publication,
        )

    def test_schema2_revocation(self):

        publication, folder = self.prepare()

        destination = self.fixture.root / "disabled"

        revoked = release.disable_release(
            previous=folder,
            target=NG,
            sequence=2,
            private_key=self.fixture.key,
            output=destination,
        )

        self.assertEqual(revoked.schema, 2)
        self.assertEqual(revoked.release_sequence, 2)
        self.assertFalse(revoked.enabled)
        self.assertIsNone(revoked.source_versions)

        self.assertEqual(
            revoked.package, publication.package
        )

        self.assertFalse(
            (destination / "releases").exists()
        )

        self.assertEqual(
            self.verify(destination, NG),
            revoked,
        )

        self.assertEqual(
            manifest.evaluate_release(
                revoked,
                version.FirmwareIdentity("21.2.5"),
                "2.3.20",
            ),
            "RELEASE_DISABLED",
        )

    def test_schema2_sequence_rollback(self):

        _, previous = self.prepare()

        with self.assertRaisesRegex(
            release.ReleaseToolError,
            "PUBLICATION_SEQUENCE_NOT_INCREASING",
        ):

            self.prepare(
                sequence=1,
                previous=previous,
            )


if __name__ == "__main__":
    unittest.main()
