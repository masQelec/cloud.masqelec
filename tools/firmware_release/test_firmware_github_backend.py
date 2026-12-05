"""Simulacion del adaptador GitHub, sin red ni credenciales."""

import io
import json
import os
import signal
import subprocess
import tempfile
import unittest

from pathlib import Path
from email.message import Message
from unittest.mock import MagicMock, patch

import firmware_publish as publish
import firmware_publish_github as adapter
import firmware_publish_production as production

import test_firmware_release_tool as fixtures

from lib import firmware_github as github


NG = "Amlogic-ng.arm"
NE = "Amlogic-ne.aarch64"


class GitHubBackendTests(unittest.TestCase):

    def setUp(self):

        fixture = fixtures.FirmwareReleaseToolTests(
            "test_prepare_ng"
        )

        self.addCleanup(fixture.doCleanups)
        fixture.setUp()

        self.fixture = fixture

        self.publication, self.folder = (
            fixture.prepare()
        )

        temp = tempfile.TemporaryDirectory()

        self.addCleanup(temp.cleanup)

        self.root = Path(temp.name)

        (self.root / "state").mkdir(mode=0o700)

        self.backend = adapter.GitHubBackend(
            self.root,
            NG,
            fixture.public,
        )

        self.source = (
            self.folder / "releases"
            / self.publication.package.filename
        )

        self.raw = self.source.read_bytes()

        self.tag = github.release_tag(
            self.publication
        )

        import hashlib
        self.backend.publication_digest = hashlib.sha256(
            github.encode_publication(
                (self.folder / "manifest.json").read_bytes(),
                (self.folder / "manifest.sig").read_bytes(),
            )
        ).hexdigest()
        self.head = "a" * 40
        self.item = {
            "id": 100,
            "tag_name": self.tag,
            "draft": False,
            "name": self.tag,
            "body": self.backend.release_marker(self.publication, self.head),
            "target_commitish": self.head,
            "prerelease": False,
        }

        self.asset = {
            "id": 200,
            "name": self.publication.package.filename,
            "state": "uploaded",
            "size": len(self.raw),
            "updated_at": "2026-12-04T07:00:00Z",
            "digest": (
                "sha256:"
                + self.publication.package.sha256
            ),
        }

    def download(self, url, path, maximum):

        self.assertEqual(
            url,
            github.package_url(
                self.publication
            ),
        )

        self.assertEqual(
            maximum,
            len(self.raw),
        )

        path.write_bytes(self.raw)
        path.chmod(0o600)

    def test_ng_route(self):

        self.assertEqual(
            self.backend.path,
            github.publication_path(NG),
        )

    def test_ne_route(self):

        backend = adapter.GitHubBackend(
            self.root, NE, self.fixture.public
        )

        self.assertEqual(
            backend.path,
            github.publication_path(NE),
        )

        self.assertNotEqual(
            backend.journal_path,
            self.backend.journal_path,
        )

    def test_private_generation_required(self):

        (self.root / "state/21").chmod(0o755)

        with self.assertRaisesRegex(
            publish.PublishError,
            "ADMINISTRATIVE_DIRECTORY_NOT_PRIVATE",
        ):

            adapter.GitHubBackend(
                self.root, NG,
                self.fixture.public,
            )

    def test_private_target_required(self):

        self.backend.journal_path.parent.chmod(
            0o755
        )

        with self.assertRaisesRegex(
            publish.PublishError,
            "ADMINISTRATIVE_DIRECTORY_NOT_PRIVATE",
        ):

            adapter.GitHubBackend(
                self.root, NG,
                self.fixture.public,
            )

    def test_release_inventory(self):

        with patch.object(
            adapter,
            "api",
            return_value=[self.item],
        ), patch.object(self.backend, "tag_commit", return_value=self.head):

            self.assertEqual(
                self.backend.find_release(
                    self.publication
                ),
                self.item,
            )

    def test_duplicate_release_rejected(self):

        with patch.object(
            adapter,
            "api",
            return_value=[
                self.item,
                self.item,
            ],
        ):

            with self.assertRaisesRegex(
                publish.PublishError,
                "DUPLICATE_RELEASE_TAG",
            ):

                self.backend.find_release(
                    self.publication
                )

    def test_missing_release(self):

        with patch.object(
            adapter, "api", return_value=[]
        ):

            self.assertIsNone(
                self.backend.find_release(
                    self.publication
                )
            )

    def test_valid_asset(self):

        with patch.object(
            adapter,
            "api",
            return_value=[self.asset],
        ):

            self.assertEqual(
                self.backend.inventory(
                    self.item,
                    self.publication,
                ),
                self.asset,
            )

    def test_incomplete_asset_blocked(self):

        asset = dict(self.asset)
        asset["state"] = "starter"

        with patch.object(
            adapter,
            "api",
            return_value=[asset],
        ):

            with self.assertRaisesRegex(
                publish.PublishError,
                "IMMUTABLE_ASSET_CONFLICT",
            ):

                self.backend.inventory(
                    self.item,
                    self.publication,
                )

    def test_wrong_size_blocked(self):

        asset = dict(self.asset)
        asset["size"] += 1

        with patch.object(
            adapter,
            "api",
            return_value=[asset],
        ):

            with self.assertRaisesRegex(
                publish.PublishError,
                "IMMUTABLE_ASSET_CONFLICT",
            ):

                self.backend.inventory(
                    self.item,
                    self.publication,
                )

    def test_wrong_digest_blocked(self):

        asset = dict(self.asset)
        asset["digest"] = "sha256:" + "0" * 64

        with patch.object(
            adapter,
            "api",
            return_value=[asset],
        ):

            with self.assertRaisesRegex(
                publish.PublishError,
                "REMOTE_ASSET_DIGEST_MISMATCH",
            ):

                self.backend.inventory(
                    self.item,
                    self.publication,
                )

    def test_multiple_assets_rejected(self):

        with patch.object(
            adapter,
            "api",
            return_value=[
                self.asset, self.asset
            ],
        ):

            with self.assertRaisesRegex(
                publish.PublishError,
                "UNEXPECTED_RELEASE_ASSETS",
            ):

                self.backend.inventory(
                    self.item,
                    self.publication,
                )

    def test_public_download_verified_once(self):

        with patch.object(
            self.backend,
            "find_release",
            return_value=self.item,
        ):

            with patch.object(
                self.backend,
                "inventory",
                return_value=self.asset,
            ):

                with patch.object(
                    adapter.https,
                    "download",
                    side_effect=self.download,
                ) as download:

                    for _ in range(3):

                        self.assertTrue(
                            self.backend.verify_package(
                                self.publication
                            )
                        )

                    self.assertEqual(
                        download.call_count,
                        1,
                    )

    def test_changed_asset_blocks_cached_verification(self):

        with patch.object(
            self.backend,
            "find_release",
            return_value=self.item,
        ):

            changed = dict(self.asset)
            changed["id"] += 1

            with patch.object(
                self.backend,
                "inventory",
                side_effect=[
                    self.asset,
                    self.asset,
                    changed,
                ],
            ):

                with patch.object(
                    adapter.https,
                    "download",
                    side_effect=self.download,
                ):

                    self.backend.verify_package(
                        self.publication
                    )

                    with self.assertRaisesRegex(
                        publish.PublishError,
                        "VERIFIED_ASSET_CHANGED",
                    ):

                        self.backend.verify_package(
                            self.publication
                        )

    def test_changed_asset_during_download(self):

        changed = dict(self.asset)
        changed["id"] += 1

        with patch.object(
            self.backend,
            "find_release",
            return_value=self.item,
        ):

            with patch.object(
                self.backend,
                "inventory",
                side_effect=[
                    self.asset,
                    changed,
                ],
            ):

                with patch.object(
                    adapter.https,
                    "download",
                    side_effect=self.download,
                ):

                    with self.assertRaisesRegex(
                        publish.PublishError,
                        "PUBLIC_ASSET_CHANGED_DURING_DOWNLOAD",
                    ):

                        self.backend.verify_package(
                            self.publication
                        )

        self.assertEqual(
            self.backend.verified_assets,
            {},
        )

    def test_public_package_corruption(self):

        def corrupt(url, path, maximum):

            path.write_bytes(
                b"BAD" + self.raw[3:]
            )

            path.chmod(0o600)

        with patch.object(
            self.backend,
            "find_release",
            return_value=self.item,
        ):

            with patch.object(
                self.backend,
                "inventory",
                return_value=self.asset,
            ):

                with patch.object(
                    adapter.https,
                    "download",
                    side_effect=corrupt,
                ):

                    with self.assertRaisesRegex(
                        publish.PublishError,
                        "REMOTE_PACKAGE_SHA256_MISMATCH",
                    ):

                        self.backend.verify_package(
                            self.publication
                        )

    def test_existing_public_package_not_uploaded(self):

        with patch.object(
            self.backend,
            "find_release",
            return_value=self.item,
        ):

            with patch.object(
                self.backend,
                "verify_package",
                return_value=True,
            ):

                with patch.object(
                    adapter, "gh_run"
                ) as run:

                    result = self.backend.put_package(
                        self.publication,
                        self.source,
                    )

                    self.assertEqual(
                        result,
                        "PACKAGE_ALREADY_PRESENT",
                    )

                    run.assert_not_called()

    def test_draft_confirmation_delayed_visibility(self):

        draft = dict(self.item, draft=True)

        with patch.object(
            self.backend,
            "find_release",
            side_effect=[None, None, draft],
        ) as find, patch.object(
            adapter.time, "sleep"
        ) as sleep:

            result = self.backend.confirm_created_draft(
                self.publication, draft, self.head
            )

        self.assertEqual(result, draft)
        self.assertEqual(find.call_count, 3)

        self.assertEqual(
            [item.args[0] for item in sleep.call_args_list],
            [1, 2],
        )

    def test_draft_confirmation_exhausted(self):

        draft = dict(self.item, draft=True)

        with patch.object(
            self.backend, "find_release", return_value=None
        ) as find, patch.object(
            adapter.time, "sleep"
        ) as sleep:

            with self.assertRaisesRegex(
                publish.PublishError,
                "^DRAFT_CREATION_UNCONFIRMED$",
            ):
                self.backend.confirm_created_draft(
                    self.publication, draft, self.head
                )

        self.assertEqual(find.call_count, 5)

        self.assertEqual(
            [item.args[0] for item in sleep.call_args_list],
            [1, 2, 4, 8],
        )

    def test_draft_confirmation_wrong_id_no_retry(self):

        draft = dict(self.item, draft=True)
        changed = dict(draft, id=999)

        with patch.object(
            self.backend,
            "find_release",
            return_value=changed,
        ) as find, patch.object(
            adapter.time, "sleep"
        ) as sleep:

            with self.assertRaisesRegex(
                publish.PublishError,
                "^DRAFT_CREATION_UNCONFIRMED$",
            ):
                self.backend.confirm_created_draft(
                    self.publication, draft, self.head
                )

        find.assert_called_once()
        sleep.assert_not_called()

    def test_draft_confirmation_wrong_head_no_retry(self):

        draft = dict(self.item, draft=True)
        changed = dict(draft, target_commitish="b" * 40)

        with patch.object(
            self.backend,
            "find_release",
            return_value=changed,
        ) as find, patch.object(
            adapter.time, "sleep"
        ) as sleep:

            with self.assertRaisesRegex(
                publish.PublishError,
                "^DRAFT_CREATION_UNCONFIRMED$",
            ):
                self.backend.confirm_created_draft(
                    self.publication, draft, self.head
                )

        find.assert_called_once()
        sleep.assert_not_called()

    def test_draft_confirmation_foreign_release_no_retry(self):

        draft = dict(self.item, draft=True)

        with patch.object(
            self.backend,
            "find_release",
            side_effect=publish.PublishError("FOREIGN_RELEASE"),
        ) as find, patch.object(
            adapter.time, "sleep"
        ) as sleep:

            with self.assertRaisesRegex(
                publish.PublishError,
                "^FOREIGN_RELEASE$",
            ):
                self.backend.confirm_created_draft(
                    self.publication, draft, self.head
                )

        find.assert_called_once()
        sleep.assert_not_called()

    def test_draft_confirmation_invalid_created_id(self):

        for value in (None, {}, {"id": 0}, {"id": True}):

            with self.subTest(value=value), patch.object(
                self.backend, "find_release"
            ) as find:

                with self.assertRaisesRegex(
                    publish.PublishError,
                    "^DRAFT_CREATION_UNCONFIRMED$",
                ):
                    self.backend.confirm_created_draft(
                        self.publication, value, self.head
                    )

                find.assert_not_called()

    def test_new_release_delayed_visibility_single_post(self):

        draft = dict(self.item, draft=True)

        with patch.object(
            self.backend, "find_release",
            side_effect=[
                None, None, None, draft,
                draft, draft, self.item,
            ],
        ), patch.object(
            self.backend, "head", return_value=self.head
        ), patch.object(
            self.backend, "tag_commit", return_value=None
        ), patch.object(
            self.backend, "inventory",
            side_effect=[
                None, self.asset, self.asset, self.asset,
            ],
        ), patch.object(
            self.backend, "verify_draft"
        ), patch.object(
            self.backend, "verify_package", return_value=True
        ), patch.object(
            adapter, "upload_asset", return_value=200
        ) as upload, patch.object(
            adapter, "api", side_effect=[draft, self.item]
        ) as api, patch.object(
            adapter.time, "sleep"
        ) as sleep:

            result = self.backend.put_package(
                self.publication, self.source
            )

        self.assertEqual(result, "PACKAGE_PUBLISHED")

        upload.assert_called_once()

        self.assertEqual(
            [item.kwargs["method"] for item in api.call_args_list],
            ["POST", "PATCH"],
        )

        self.assertEqual(
            [item.args[0] for item in sleep.call_args_list],
            [1, 2],
        )

        payload = api.call_args_list[1].args[1]

        self.assertEqual(payload["tag_name"], self.tag)
        self.assertEqual(payload["target_commitish"], self.head)
        self.assertEqual(payload["name"], self.tag)
        self.assertEqual(payload["body"], draft["body"])
        self.assertFalse(payload["draft"])
        self.assertFalse(payload["prerelease"])

    def test_new_release_flow(self):
        draft = dict(self.item, draft=True)

        with patch.object(self.backend, "find_release",
                          side_effect=[None, draft, draft, draft, self.item]), \
             patch.object(self.backend, "head", return_value=self.head), \
             patch.object(self.backend, "tag_commit", return_value=None), \
             patch.object(self.backend, "inventory",
                          side_effect=[None, self.asset, self.asset, self.asset]), \
             patch.object(self.backend, "verify_draft") as verify, \
             patch.object(self.backend, "verify_package", return_value=True), \
             patch.object(adapter, "upload_asset", return_value=200) as upload, \
             patch.object(adapter, "api", side_effect=[draft, self.item]) as api:
            result = self.backend.put_package(self.publication, self.source)

        self.assertEqual(result, "PACKAGE_PUBLISHED")
        upload.assert_called_once_with(100, self.source, self.publication)
        verify.assert_called_once_with(draft, self.publication, self.asset)
        self.assertEqual(api.call_args_list[0].args[0], adapter.API_ROOT + "/releases")
        self.assertEqual(api.call_args_list[0].args[1]["body"], draft["body"])
        self.assertEqual(api.call_args_list[0].kwargs["method"], "POST")
        self.assertEqual(api.call_args_list[1].args[0], adapter.API_ROOT + "/releases/100")
        self.assertEqual(api.call_args_list[1].kwargs["method"], "PATCH")

    def test_existing_draft_resumed_without_upload(self):
        draft = dict(self.item, draft=True)
        with patch.object(self.backend, "find_release",
                          side_effect=[draft, draft, draft, self.item]), \
             patch.object(self.backend, "inventory", return_value=self.asset), \
             patch.object(self.backend, "verify_draft"), \
             patch.object(self.backend, "verify_package", return_value=True), \
             patch.object(adapter, "upload_asset") as upload, \
             patch.object(adapter, "api", return_value=self.item) as api:
            self.backend.put_package(self.publication, self.source)
        upload.assert_not_called()
        api.assert_called_once_with(
            adapter.API_ROOT + "/releases/100",
            {
                "tag_name": self.tag,
                "target_commitish": self.head,
                "name": self.tag,
                "body": draft["body"],
                "draft": False,
                "prerelease": False,
                "make_latest": "false",
            },
            method="PATCH",
        )

    def test_invalid_draft_not_published(self):
        draft = dict(self.item, draft=True)
        with patch.object(self.backend, "find_release", return_value=draft), \
             patch.object(self.backend, "inventory", return_value=self.asset), \
             patch.object(self.backend, "verify_draft",
                          side_effect=publish.PublishError("BAD")), \
             patch.object(adapter, "api") as api, \
             patch.object(adapter, "upload_asset") as upload:
            with self.assertRaises(publish.PublishError):
                self.backend.put_package(self.publication, self.source)
        api.assert_not_called()
        upload.assert_not_called()

    def test_foreign_draft_rejected(self):
        foreign = dict(self.item, draft=True, body="foreign")
        with patch.object(adapter, "api", return_value=[foreign]):
            with self.assertRaisesRegex(publish.PublishError, "FOREIGN_RELEASE"):
                self.backend.find_release(self.publication)

    def test_wrong_signed_context_rejected(self):
        self.backend.publication_digest = "0" * 64
        with patch.object(adapter, "api", return_value=[self.item]):
            with self.assertRaisesRegex(publish.PublishError, "FOREIGN_RELEASE"):
                self.backend.find_release(self.publication)

    def test_wrong_target_commit_rejected(self):
        with patch.object(adapter, "api", return_value=[self.item]), \
             patch.object(self.backend, "tag_commit", return_value="b" * 40):
            with self.assertRaisesRegex(publish.PublishError, "RELEASE_TAG_TARGET_MISMATCH"):
                self.backend.find_release(self.publication)

    def test_preexisting_tag_blocks_creation(self):
        with patch.object(self.backend, "find_release", return_value=None), \
             patch.object(self.backend, "tag_commit", return_value=self.head), \
             patch.object(adapter, "api") as api:
            with self.assertRaisesRegex(publish.PublishError, "PREEXISTING_TAG"):
                self.backend.put_package(self.publication, self.source)
        api.assert_not_called()

    def test_draft_download_uses_asset_id(self):
        def download(asset_id, path, maximum):
            self.assertEqual(asset_id, 200)
            self.assertEqual(maximum, len(self.raw))
            path.write_bytes(self.raw)
            path.chmod(0o600)
        with patch.object(adapter, "download_draft_asset", side_effect=download) as call:
            self.backend.verify_draft(dict(self.item, draft=True),
                                      self.publication, self.asset)
        call.assert_called_once()

    def test_asset_changed_after_publication(self):
        draft = dict(self.item, draft=True)
        changed = dict(self.asset, id=201)
        with patch.object(self.backend, "find_release",
                          side_effect=[draft, draft, draft, self.item]), \
             patch.object(self.backend, "inventory",
                          side_effect=[self.asset, self.asset, self.asset, changed]), \
             patch.object(self.backend, "verify_draft"), \
             patch.object(adapter, "api", return_value=self.item), \
             patch.object(self.backend, "verify_package") as verify:
            with self.assertRaisesRegex(publish.PublishError, "PUBLISHED_ASSET_CHANGED"):
                self.backend.put_package(self.publication, self.source)
        verify.assert_not_called()

    def test_upload_id_mismatch_blocks_publication(self):
        draft = dict(self.item, draft=True)
        with patch.object(self.backend, "find_release", return_value=draft), \
             patch.object(self.backend, "inventory", side_effect=[None, self.asset]), \
             patch.object(adapter, "upload_asset", return_value=201), \
             patch.object(adapter, "api") as api:
            with self.assertRaisesRegex(publish.PublishError, "DRAFT_ASSET_MISSING"):
                self.backend.put_package(self.publication, self.source)
        api.assert_not_called()

    def test_gh_environment_sanitized(self):
        with patch.dict(os.environ, {
            "GH_TOKEN": "synthetic",
            "GITHUB_TOKEN": "synthetic",
            "HTTPS_PROXY": "http://example.invalid",
            "https_proxy": "http://example.invalid",
            "SSL_CERT_FILE": "/tmp/synthetic-ca",
            "SSL_CERT_DIR": "/tmp/synthetic-ca-dir",
            "SSLKEYLOGFILE": "/tmp/synthetic-keylog",
            "OPENSSL_CONF": "/tmp/synthetic-config",
        }), patch.object(adapter.subprocess, "run",
                         return_value=subprocess.CompletedProcess([], 0, b"{}", b"")) as run:
            self.assertEqual(adapter.gh_run("api", "synthetic"), b"{}")
        env = run.call_args.kwargs["env"]
        for name in ("GH_TOKEN", "GITHUB_TOKEN", "HTTPS_PROXY",
                     "https_proxy", "SSL_CERT_FILE", "SSL_CERT_DIR",
                     "SSLKEYLOGFILE", "OPENSSL_CONF"):
            self.assertNotIn(name, env)
        self.assertEqual(env["GH_HOST"], "github.com")
        self.assertEqual(env["GH_PROMPT_DISABLED"], "1")

    def test_binary_deadline_restores_timer(self):
        before = signal.getsignal(signal.SIGALRM)
        self.assertEqual(signal.getitimer(signal.ITIMER_REAL), (0.0, 0.0))
        with adapter.binary_deadline(5):
            self.assertGreater(signal.getitimer(signal.ITIMER_REAL)[0], 0)
        self.assertEqual(signal.getitimer(signal.ITIMER_REAL), (0.0, 0.0))
        self.assertEqual(signal.getsignal(signal.SIGALRM), before)

    def test_binary_deadline_preserves_existing_timer(self):
        with patch.object(adapter.signal, "getitimer", return_value=(5.0, 0.0)), \
             patch.object(adapter.signal, "signal") as change:
            with self.assertRaisesRegex(publish.PublishError, "EXISTING_ADMINISTRATIVE_TIMER"):
                with adapter.binary_deadline():
                    self.fail("unexpected timer replacement")
        change.assert_not_called()

    def test_exact_tag_ref(self):
        entries = [
            {"ref": "refs/tags/" + self.tag + "-other",
             "object": {"type": "commit", "sha": "b" * 40}},
            {"ref": "refs/tags/" + self.tag,
             "object": {"type": "commit", "sha": self.head}},
        ]
        with patch.object(adapter, "api", return_value=entries):
            self.assertEqual(self.backend.tag_commit(self.publication), self.head)

    def test_annotated_tag_blocked(self):
        entries = [{"ref": "refs/tags/" + self.tag,
                    "object": {"type": "tag", "sha": self.head}}]
        with patch.object(adapter, "api", return_value=entries):
            with self.assertRaisesRegex(publish.PublishError, "UNEXPECTED_TAG_OBJECT"):
                self.backend.tag_commit(self.publication)

    def test_upload_api_uses_release_id(self):
        conn = MagicMock()
        response = conn.getresponse.return_value.__enter__.return_value
        response.status = 201
        response.read.return_value = json.dumps(self.asset).encode()
        def send(method, endpoint, body, headers):
            self.assertEqual(method, "POST")
            self.assertTrue(endpoint.startswith(
                "/" + adapter.API_ROOT + "/releases/100/assets?name="))
            self.assertEqual(headers["Content-Length"], str(len(self.raw)))
            self.assertEqual(headers["Authorization"], "Bearer synthetic")
            self.assertEqual(body.read(), self.raw)
        conn.request.side_effect = send
        with patch.object(adapter.http.client, "HTTPSConnection", return_value=conn) as connect, \
             patch.object(adapter.https, "trusted_context"), \
             patch.object(adapter, "github_token", return_value="synthetic"):
            self.assertEqual(adapter.upload_asset(100, self.source, self.publication), 200)
        self.assertEqual(connect.call_args.args[0], "uploads.github.com")
        conn.close.assert_called_once()

    def test_upload_api_does_not_follow_redirect(self):
        conn = MagicMock()
        conn.getresponse.return_value.__enter__.return_value.status = 302
        with patch.object(adapter.http.client, "HTTPSConnection", return_value=conn), \
             patch.object(adapter.https, "trusted_context"), \
             patch.object(adapter, "github_token", return_value="synthetic"):
            with self.assertRaisesRegex(publish.PublishError, "ASSET_UPLOAD_UNCONFIRMED"):
                adapter.upload_asset(100, self.source, self.publication)
        conn.request.assert_called_once()
        conn.close.assert_called_once()

    def test_draft_binary_api_download(self):
        url = "https://api.github.com/" + adapter.API_ROOT + "/releases/assets/200"
        class Response(io.BytesIO):
            status = 200
            headers = Message()
            def geturl(self):
                return url
        destination = self.root / "draft.bin"
        opener = MagicMock()
        opener.open.return_value = Response(self.raw)
        with patch.object(adapter.urllib.request, "build_opener", return_value=opener), \
             patch.object(adapter.https, "trusted_context"), \
             patch.object(adapter, "github_token", return_value="synthetic"):
            adapter.download_draft_asset(200, destination, len(self.raw))
        request = opener.open.call_args.args[0]
        self.assertEqual(request.full_url, url)
        self.assertEqual(request.get_header("Authorization"), "Bearer synthetic")
        self.assertEqual(request.get_header("Accept"), "application/octet-stream")
        self.assertEqual(destination.read_bytes(), self.raw)

    def test_legacy_backend_removed(self):

        self.assertFalse(
            hasattr(
                production,
                "ProductionBackend",
            )
        )


if __name__ == "__main__":

    unittest.main()
