"""Publicador administrativo GitHub Releases.

No requiere rclone, MASTER ni checkout actualizado.
No ejecuta operaciones remotas al importarse.
"""

import base64
import hashlib
import http.client
import json
import os
import re
import signal
import subprocess
import tempfile
import time
import urllib.request

from urllib.parse import quote

from contextlib import contextmanager
from pathlib import Path

import firmware_publish as publish
import firmware_release as release

from lib import firmware_policy as policy
from lib import firmware_github as github
from lib import firmware_https_download as https
from lib import firmware_bootstrap as bootstrap
from lib import firmware_trust as trust


GH = "/usr/bin/gh"

REPO = github.REPOSITORY

API_ROOT = "repos/" + REPO

EMPTY_PAIR = (None, None)

MAX_JOURNAL_BYTES = 128 * 1024

DRAFT_CONFIRMATION_DELAYS = (0, 1, 2, 4, 8)

COMMIT_MUTATION = """
mutation($input: CreateCommitOnBranchInput!) {
  createCommitOnBranch(input: $input) {
    commit {
      oid
    }
  }
}
"""


def require(condition, reason):

    publish.require(condition, reason)


def valid_oid(value):

    return (
        type(value) is str
        and re.fullmatch(r"[0-9a-f]{40}", value)
        is not None
    )


def gh_run(*arguments, payload=None, timeout=120):

    environment = {
        key: value
        for key, value in os.environ.items()
        if not key.upper().startswith("GH_")
        and key.upper() not in (
            "GITHUB_TOKEN",
            "GITHUB_DEBUG",
            "GITHUB_API_URL",
            "GITHUB_GRAPHQL_URL",
            "HTTP_PROXY",
            "HTTPS_PROXY",
            "ALL_PROXY",
            "NO_PROXY",
            "SSL_CERT_FILE",
            "SSL_CERT_DIR",
            "SSLKEYLOGFILE",
            "OPENSSL_CONF",
            "OPENSSL_CONF_INCLUDE",
            "OPENSSL_MODULES",
            "OPENSSL_ENGINES",
        )
    }

    environment["GH_HOST"] = "github.com"
    environment["GH_PROMPT_DISABLED"] = "1"

    try:

        result = subprocess.run(
            [GH, *arguments],
            input=payload,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=environment,
            cwd="/tmp",
            timeout=timeout,
            check=False,
            umask=0o077,
        )

    except (
        OSError,
        subprocess.TimeoutExpired,
    ):

        raise publish.PublishError(
            "GITHUB_COMMAND_UNCONFIRMED"
        ) from None

    require(
        result.returncode == 0,
        "GITHUB_COMMAND_FAILED",
    )

    return result.stdout


def api(endpoint, payload=None, method="GET"):

    arguments = [
        "api",
        "--hostname", "github.com",
        "--method", method,
        endpoint,
    ]

    if payload is not None:

        arguments.extend([
            "--input", "-",
        ])

        payload = release.canonical_json(
            payload
        )

    raw = gh_run(
        *arguments,
        payload=payload,
    )

    require(
        0 < len(raw) <= 16 * 1024 * 1024,
        "INVALID_GITHUB_RESPONSE_SIZE",
    )

    return json.loads(raw)


@contextmanager
def binary_deadline(seconds=3600):
    # Administrative CLI only, on Ubuntu's main thread.
    # Do not overwrite another caller's active timer.
    require(
        signal.getitimer(signal.ITIMER_REAL) == (0.0, 0.0),
        "EXISTING_ADMINISTRATIVE_TIMER",
    )

    def expired(signum, frame):
        raise publish.PublishError("GITHUB_BINARY_TIMEOUT")

    previous = signal.signal(signal.SIGALRM, expired)
    try:
        signal.setitimer(signal.ITIMER_REAL, seconds)
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


def github_token():
    raw = gh_run("auth", "token", "--hostname", "github.com")
    token = raw.strip().decode("ascii")
    require(
        re.fullmatch(r"[A-Za-z0-9_]{20,512}", token) is not None,
        "INVALID_GITHUB_TOKEN",
    )
    return token


def upload_asset(release_id, source, publication):
    # REST por ID: no resolver el tag durante una escritura.
    require(type(release_id) is int and release_id > 0,
            "INVALID_RELEASE_IDENTITY")
    endpoint = (
        "/" + API_ROOT + "/releases/" + str(release_id)
        + "/assets?name=" + quote(publication.package.filename, safe="")
    )
    try:
        with binary_deadline():
            connection = http.client.HTTPSConnection(
                "uploads.github.com", timeout=60, context=https.trusted_context()
            )
            try:
                with source.open("rb") as stream:
                    connection.request(
                        "POST", endpoint, body=stream, headers={
                            "Authorization": "Bearer " + github_token(),
                            "Accept": "application/vnd.github+json",
                            "Content-Type": "application/octet-stream",
                            "Content-Length": str(publication.package.size_bytes),
                            "User-Agent": "masQelec-firmware/1",
                        },
                    )
                with connection.getresponse() as response:
                    require(response.status == 201, "ASSET_UPLOAD_UNCONFIRMED")
                    raw = response.read(1024 * 1024 + 1)
                    require(0 < len(raw) <= 1024 * 1024,
                            "INVALID_ASSET_UPLOAD_RESPONSE")
                    data = json.loads(raw)
                    require(
                        type(data) is dict
                        and type(data.get("id")) is int and data["id"] > 0
                        and data.get("name") == publication.package.filename
                        and data.get("size") == publication.package.size_bytes
                        and data.get("state") == "uploaded",
                        "ASSET_UPLOAD_UNCONFIRMED",
                    )
                    return data["id"]
            finally:
                connection.close()
    except Exception:
        raise publish.PublishError("ASSET_UPLOAD_UNCONFIRMED") from None


def download_draft_asset(asset_id, destination, maximum):
    require(type(asset_id) is int and asset_id > 0, "INVALID_ASSET_ID")
    url = "https://api.github.com/" + API_ROOT + "/releases/assets/" + str(asset_id)
    try:
        with binary_deadline():
            opener = urllib.request.build_opener(
                urllib.request.ProxyHandler({}),
                urllib.request.HTTPSHandler(context=https.trusted_context()),
                https.RestrictedRedirects("package"),
            )
            request = urllib.request.Request(url, headers={
                "Authorization": "Bearer " + github_token(),
                "Accept": "application/octet-stream",
                "Accept-Encoding": "identity",
                "User-Agent": "masQelec-firmware/1",
            })
            with opener.open(request, timeout=60) as response:
                final = response.geturl()
                if final != url:
                    https.validate_url(final, https.ASSET_HOSTS)
                https.copy_bounded(response, destination, maximum)
    except Exception:
        raise publish.PublishError("DRAFT_DOWNLOAD_UNCONFIRMED") from None


class GitHubBackend:

    def __init__(
        self, root, target, public_key
    ):

        self.root = root

        self.route = policy.route_for_target(
            target
        )

        self.target = self.route.target

        self.branch = self.route.generation

        self.public_key = public_key
        self.verified_assets = {}
        self.publication_digest = None

        import firmware_publish_production as admin

        admin.private_directory(root / "state")

        state = publish.ensure_directory(
            root / "state" / self.branch
        )

        admin.private_directory(state)

        state = publish.ensure_directory(
            state / self.target
        )

        admin.private_directory(state)

        self.lock_path = state / "publisher.lock"

        self.journal_path = (
            state / "publication.json"
        )

        self.path = github.publication_path(
            self.target
        )

    def check_repository(self):

        data = api(API_ROOT)

        require(
            data["full_name"].lower()
            == REPO.lower()
            and data["private"] is False
            and data["permissions"]["push"]
            is True,
            "GITHUB_REPOSITORY_NOT_AUTHORIZED",
        )

    def head(self):

        result = api(
            API_ROOT + "/branches/" + self.branch
        )

        require(
            result["name"] == self.branch,
            "WRONG_GITHUB_BRANCH",
        )

        oid = result["commit"]["sha"]

        require(
            valid_oid(oid),
            "INVALID_GITHUB_HEAD",
        )

        return oid

    def snapshot(self):

        head = self.head()

        # Resolver el archivo desde un commit fijo.
        # GraphQL devuelve null si no existe.

        query = """
        query($expression: String!) {
          repository(
            owner: "masQelec",
            name: "cloud.masqelec"
          ) {
            object(expression: $expression) {
              __typename
              ... on Blob {
                byteSize
                isBinary
                isTruncated
                text
              }
            }
          }
        }
        """

        result = api(
            "graphql",
            {
                "query": query,
                "variables": {
                    "expression": (
                        head + ":" + self.path
                    ),
                },
            },
            method="POST",
        )

        require(
            not result.get("errors"),
            "GITHUB_SNAPSHOT_QUERY_FAILED",
        )

        repository = result["data"]["repository"]

        require(
            type(repository) is dict,
            "GITHUB_REPOSITORY_UNAVAILABLE",
        )

        item = repository["object"]

        if item is None:

            return head, EMPTY_PAIR

        require(
            item["__typename"] == "Blob"
            and item["isBinary"] is False
            and item["isTruncated"] is False
            and type(item["text"]) is str
            and 0 < item["byteSize"]
            <= github.MAX_PUBLICATION_BYTES,
            "INVALID_REMOTE_PUBLICATION_BLOB",
        )

        raw = item["text"].encode("ascii")

        require(
            len(raw) == item["byteSize"],
            "REMOTE_PUBLICATION_SIZE_MISMATCH",
        )

        pair = github.decode_publication(raw)

        publish.authenticate(
            pair,
            self.public_key,
            self.target,
        )

        return head, pair

    def read_pair(self):

        return self.snapshot()[1]

    def release_marker(self, publication, head):
        require(valid_oid(head), "INVALID_RELEASE_TARGET")
        require(
            type(self.publication_digest) is str
            and re.fullmatch(r"[0-9a-f]{64}", self.publication_digest),
            "SIGNED_PUBLICATION_CONTEXT_REQUIRED",
        )
        return (
            "KodiELEC signed firmware v2\n"
            + "target=" + self.target + "\n"
            + "tag=" + github.release_tag(publication) + "\n"
            + "publication_sha256=" + self.publication_digest + "\n"
            + "target_commit=" + head
        )

    def tag_commit(self, publication):
        tag = github.release_tag(publication)
        ref = "refs/tags/" + tag
        entries = api(API_ROOT + "/git/matching-refs/tags/" + tag)
        require(type(entries) is list, "INVALID_TAG_INVENTORY")
        exact = [entry for entry in entries if entry.get("ref") == ref]
        require(len(exact) <= 1, "DUPLICATE_TAG_REF")
        if not exact:
            return None
        obj = exact[0]["object"]
        require(obj["type"] == "commit" and valid_oid(obj["sha"]),
                "UNEXPECTED_TAG_OBJECT")
        return obj["sha"]

    def validate_release_owner(self, item, publication):
        tag = github.release_tag(publication)
        head = item.get("target_commitish")
        require(
            valid_oid(head)
            and item.get("tag_name") == tag
            and item.get("name") == tag
            and item.get("body") == self.release_marker(publication, head)
            and item.get("prerelease") is False,
            "FOREIGN_RELEASE",
        )
        actual = self.tag_commit(publication)
        require(
            actual == head or (item["draft"] is True and actual is None),
            "RELEASE_TAG_TARGET_MISMATCH",
        )

    def find_release(self, publication):

        tag = github.release_tag(
            publication
        )

        # La lista autenticada permite localizar
        # tambien releases que siguen como borrador.

        found = []

        for page in range(1, 101):

            entries = api(
                API_ROOT + "/releases"
                + "?per_page=100&page="
                + str(page)
            )

            require(
                type(entries) is list,
                "INVALID_RELEASE_INVENTORY",
            )

            found.extend(
                item for item in entries
                if item.get("tag_name") == tag
            )

            if len(entries) < 100:

                break

        else:

            raise publish.PublishError(
                "RELEASE_INVENTORY_LIMIT"
            )

        require(
            len(found) <= 1,
            "DUPLICATE_RELEASE_TAG",
        )

        if not found:

            return None

        item = found[0]

        require(
            type(item["id"]) is int
            and item["id"] > 0
            and type(item["draft"]) is bool,
            "INVALID_RELEASE_IDENTITY",
        )

        self.validate_release_owner(item, publication)
        return item

    def inventory(self, item, publication):

        assets = api(
            API_ROOT + "/releases/"
            + str(item["id"])
            + "/assets?per_page=100"
        )

        require(
            type(assets) is list
            and len(assets) <= 1,
            "UNEXPECTED_RELEASE_ASSETS",
        )

        if not assets:

            return None

        require(
            type(assets[0]) is dict,
            "INVALID_RELEASE_ASSET",
        )

        asset = assets[0]

        require(
            type(asset.get("id")) is int
            and asset["id"] > 0
            and asset["name"]
            == publication.package.filename
            and asset["state"] == "uploaded"
            and asset["size"]
            == publication.package.size_bytes,
            "IMMUTABLE_ASSET_CONFLICT",
        )

        digest = asset.get("digest")

        if digest:

            require(
                digest
                == "sha256:"
                + publication.package.sha256,
                "REMOTE_ASSET_DIGEST_MISMATCH",
            )

        return asset

    def check_downloaded(self, path, publication):

        release.safe_file(
            path,
            publication.package.size_bytes,
        )

        require(
            path.stat().st_size
            == publication.package.size_bytes
            and release.hash_file(path)
            == publication.package.sha256,
            "REMOTE_PACKAGE_SHA256_MISMATCH",
        )

    def verify_draft(self, item, publication, asset):

        require(
            asset is not None,
            "DRAFT_ASSET_MISSING",
        )

        # Comprobar el binario completo,
        # no solo metadatos de GitHub.

        with tempfile.TemporaryDirectory(
            prefix="mqfw-draft-"
        ) as directory:

            path = (
                Path(directory)
                / publication.package.filename
            )

            download_draft_asset(
                asset["id"], path, publication.package.size_bytes
            )

            self.check_downloaded(
                path, publication
            )

    @staticmethod
    def asset_identity(item, asset, publication):

        require(
            type(asset.get("updated_at")) is str
            and bool(asset["updated_at"]),
            "INVALID_ASSET_UPDATE_IDENTITY",
        )

        return (
            item["id"],
            item["tag_name"],
            item.get("target_commitish"),
            item.get("body"),
            asset["id"],
            asset["name"],
            asset["size"],
            asset["state"],
            asset["updated_at"],
            asset.get("digest"),
            publication.package.sha256,
        )

    def verify_package(self, publication):

        item = self.find_release(
            publication
        )

        if item is None or item["draft"]:

            return False

        asset = self.inventory(
            item, publication
        )

        if asset is None:

            return False

        identity = self.asset_identity(
            item, asset, publication
        )

        tag = github.release_tag(publication)

        cached = self.verified_assets.get(tag)

        if cached is not None:

            require(
                cached == identity,
                "VERIFIED_ASSET_CHANGED",
            )

            return True

        with tempfile.TemporaryDirectory(
            prefix="mqfw-public-"
        ) as directory:

            path = (
                Path(directory)
                / publication.package.filename
            )

            # Exactamente el mismo descargador
            # utilizado por MASTER y clientes.

            with binary_deadline():
                https.download(
                    github.package_url(publication),
                    path,
                    publication.package.size_bytes,
                )

            self.check_downloaded(
                path, publication
            )

        # Acreditar que el asset no ha cambiado
        # durante la descarga completa.

        refreshed = self.find_release(publication)

        require(
            refreshed is not None
            and refreshed["draft"] is False,
            "PUBLIC_RELEASE_CHANGED",
        )

        confirmed = self.inventory(
            refreshed, publication
        )

        require(
            confirmed is not None
            and self.asset_identity(
                refreshed, confirmed, publication
            ) == identity,
            "PUBLIC_ASSET_CHANGED_DURING_DOWNLOAD",
        )

        self.verified_assets[tag] = identity

        return True

    def confirm_created_draft(
        self, publication, created, head
    ):

        require(
            type(created) is dict
            and type(created.get("id")) is int
            and created["id"] > 0,
            "DRAFT_CREATION_UNCONFIRMED",
        )

        for delay in DRAFT_CONFIRMATION_DELAYS:

            if delay:
                time.sleep(delay)

            item = self.find_release(publication)

            if item is None:
                continue

            require(
                item["draft"] is True
                and item["id"] == created["id"]
                and item["target_commitish"] == head,
                "DRAFT_CREATION_UNCONFIRMED",
            )

            return item

        raise publish.PublishError(
            "DRAFT_CREATION_UNCONFIRMED"
        )

    def put_package(self, publication, source):

        source = release.safe_file(
            source,
            publication.package.size_bytes,
        )

        self.check_downloaded(
            source, publication
        )

        tag = github.release_tag(publication)

        item = self.find_release(
            publication
        )

        if item is None:

            require(self.tag_commit(publication) is None,
                    "PREEXISTING_TAG")
            head = self.head()
            created = api(
                API_ROOT + "/releases",
                {
                    "tag_name": tag,
                    "target_commitish": head,
                    "name": tag,
                    "body": self.release_marker(publication, head),
                    "draft": True,
                    "prerelease": False,
                    "make_latest": "false",
                },
                method="POST",
            )

            item = self.confirm_created_draft(
                publication, created, head
            )

        if item["draft"] is False:

            require(
                self.verify_package(publication),
                "PUBLISHED_ASSET_MISSING",
            )

            return "PACKAGE_ALREADY_PRESENT"

        asset = self.inventory(
            item, publication
        )

        uploaded_id = None
        if asset is None:

            uploaded_id = upload_asset(item["id"], source, publication)

        refreshed = self.find_release(
            publication
        )

        require(
            refreshed is not None
            and refreshed["id"] == item["id"]
            and refreshed["draft"] is True,
            "DRAFT_RELEASE_CHANGED",
        )

        before = self.inventory(
            refreshed, publication
        )

        require(
            before is not None
            and (uploaded_id is None or before["id"] == uploaded_id),
            "DRAFT_ASSET_MISSING",
        )

        identity = self.asset_identity(
            refreshed, before, publication
        )
        if asset is not None:
            require(
                self.asset_identity(item, asset, publication) == identity,
                "DRAFT_ASSET_CHANGED",
            )

        self.verify_draft(
            refreshed,
            publication,
            before,
        )

        latest = self.find_release(publication)

        require(
            latest is not None
            and latest["draft"] is True,
            "DRAFT_RELEASE_CHANGED",
        )

        confirmed = self.inventory(
            latest, publication
        )

        require(
            confirmed is not None
            and self.asset_identity(
                latest, confirmed, publication
            ) == identity,
            "DRAFT_ASSET_CHANGED",
        )

        published = api(
            API_ROOT + "/releases/" + str(latest["id"]),
            {
                "tag_name": tag,
                "target_commitish": latest["target_commitish"],
                "name": tag,
                "body": latest["body"],
                "draft": False,
                "prerelease": False,
                "make_latest": "false",
            },
            method="PATCH",
        )
        require(
            type(published) is dict
            and type(published.get("id")) is int
            and published["id"] == latest["id"]
            and published.get("draft") is False,
            "RELEASE_PUBLICATION_UNCONFIRMED",
        )
        public_item = self.find_release(publication)
        require(public_item is not None and public_item["draft"] is False,
                "PUBLIC_RELEASE_CHANGED")
        public_asset = self.inventory(public_item, publication)
        require(
            public_asset is not None
            and self.asset_identity(public_item, public_asset, publication) == identity,
            "PUBLISHED_ASSET_CHANGED",
        )

        require(
            self.verify_package(publication),
            "PUBLIC_PACKAGE_UNCONFIRMED",
        )

        return "PACKAGE_PUBLISHED"

    def write_pair(self, expected, pair):

        head, current = self.snapshot()

        require(
            current == expected,
            "REMOTE_PUBLICATION_CHANGED",
        )

        raw = github.encode_publication(
            pair[0], pair[1]
        )

        result = api(
            "graphql",
            {
                "query": COMMIT_MUTATION,
                "variables": {
                    "input": {
                        "branch": {
                            "repositoryNameWithOwner":
                                REPO,
                            "branchName":
                                self.branch,
                        },
                        "expectedHeadOid": head,
                        "message": {
                            "headline":
                                "Publish KodiELEC firmware "
                                + self.target,
                        },
                        "fileChanges": {
                            "additions": [
                                {
                                    "path": self.path,
                                    "contents":
                                        base64.b64encode(
                                            raw
                                        ).decode("ascii"),
                                },
                            ],
                        },
                    },
                },
            },
            method="POST",
        )

        require(
            not result.get("errors"),
            "GITHUB_COMMIT_REJECTED",
        )

        oid = result["data"][
            "createCommitOnBranch"
        ]["commit"]["oid"]

        require(
            valid_oid(oid),
            "GITHUB_COMMIT_UNCONFIRMED",
        )

        return oid

    def verify_public_metadata(self, pair):

        expected = github.encode_publication(
            pair[0], pair[1]
        )

        with tempfile.TemporaryDirectory(
            prefix="mqfw-metadata-"
        ) as directory:

            path = (
                Path(directory)
                / "publication.json"
            )

            https.download(
                github.publication_url(self.target),
                path,
                github.MAX_PUBLICATION_BYTES,
            )

            actual = release.read_bounded(
                path,
                github.MAX_PUBLICATION_BYTES,
            )

            require(
                actual == expected,
                "PUBLIC_METADATA_NOT_CONVERGED",
            )


def atomic_transaction(
    backend, folder, public_key,
    *,
    initial_pair,
):

    folder = Path(folder).absolute()

    with publish.locked(backend.lock_path):

        if type(backend) is GitHubBackend:

            backend.verified_assets.clear()

        publication, _ = release.verify_release(
            folder,
            backend.target,
            public_key,
        )

        checked, raw, signed = (
            release.authenticated_metadata(
                folder,
                backend.target,
                public_key,
            )
        )

        require(
            checked == publication,
            "LOCAL_PUBLICATION_CHANGED",
        )

        desired = (raw, signed)

        if type(backend) is GitHubBackend:
            backend.publication_digest = hashlib.sha256(
                github.encode_publication(raw, signed)
            ).hexdigest()

        current = backend.read_pair()

        journal = publish.read_optional(
            backend.journal_path,
            MAX_JOURNAL_BYTES,
        )

        if journal is None:

            publish.check_history(
                backend,
                public_key,
                current,
            )

            if current == desired:

                if publication.enabled:

                    require(
                        backend.verify_package(
                            publication
                        ),
                        "PUBLISHED_PACKAGE_MISSING",
                    )

                backend.verify_public_metadata(
                    desired
                )

                publish.save_history(
                    backend,
                    public_key,
                    desired,
                )

                return "ALREADY_PUBLISHED"

            prior = (
                None if current == EMPTY_PAIR
                else publish.authenticate(
                    current,
                    public_key,
                    backend.target,
                )
            )

            publish.validate_sequence(
                prior, publication
            )

            old_pair = current

            if prior is not None:

                publish.save_history(
                    backend,
                    public_key,
                    current,
                )

        else:

            record = json.loads(journal)

            require(
                type(record) is dict
                and set(record) == {
                    "schema", "target",
                    "old", "new",
                }
                and type(record["schema"]) is int
                and record["schema"] == 2
                and record["target"]
                == backend.target,
                "INVALID_GITHUB_JOURNAL",
            )

            old_pair = publish.decode_pair(
                record["old"]
            )

            require(
                publish.decode_pair(
                    record["new"]
                ) == desired,
                "DIFFERENT_PENDING_PUBLICATION",
            )

            prior = (
                None if old_pair == EMPTY_PAIR
                else publish.authenticate(
                    old_pair,
                    public_key,
                    backend.target,
                )
            )

            publish.validate_sequence(
                prior, publication
            )

            require(
                current in (old_pair, desired),
                "UNEXPECTED_REMOTE_METADATA",
            )

            history = publish.read_history(
                backend,
                public_key,
            )

            if history is not None:

                _, history_pair = history

                require(
                    history_pair in (
                        old_pair, desired
                    ),
                    "PENDING_HISTORY_CONFLICT",
                )

                if history_pair == desired:

                    require(
                        current == desired,
                        "COMMITTED_PUBLICATION_CHANGED",
                    )

        # La primera publicacion de produccion debe
        # ser exactamente el bootstrap distribuido.

        if old_pair == EMPTY_PAIR:

            require(
                desired == initial_pair
                and publication.enabled is False,
                "INITIAL_BOOTSTRAP_REQUIRED",
            )

        if journal is None:

            record = {
                "schema": 2,
                "target": backend.target,
                "old": publish.encode_pair(
                    old_pair
                ),
                "new": publish.encode_pair(
                    desired
                ),
            }

            publish.atomic_write(
                backend.journal_path,
                release.canonical_json(record),
            )

        release.sync_directory(
            backend.journal_path.parent
        )

        if publication.enabled:

            if current == desired:

                require(
                    backend.verify_package(
                        publication
                    ),
                    "PUBLISHED_PACKAGE_MISSING",
                )

            else:

                backend.put_package(
                    publication,
                    folder / "releases"
                    / publication.package.filename,
                )

        observed = backend.read_pair()

        require(
            observed == current,
            "REMOTE_METADATA_CHANGED",
        )

        if observed == old_pair:

            backend.write_pair(
                old_pair,
                desired,
            )

        require(
            backend.read_pair() == desired,
            "FINAL_PUBLICATION_MISMATCH",
        )

        backend.verify_public_metadata(
            desired
        )

        if publication.enabled:

            require(
                backend.verify_package(
                    publication
                ),
                "FINAL_PACKAGE_NOT_CONFIRMED",
            )

        publish.save_history(
            backend,
            public_key,
            desired,
        )

        backend.journal_path.unlink()

        release.sync_directory(
            backend.journal_path.parent
        )

        return "PUBLISHED"


def publish_production(
    *,
    root,
    target,
    folder,
    authorized=False,
):

    require(
        authorized is True,
        "PRODUCTION_PUBLICATION_NOT_AUTHORIZED",
    )

    # Reutilizar exclusivamente las validaciones
    # administrativas y de clave existentes.
    import firmware_publish_production as admin

    root = admin.private_directory(root)

    admin.private_directory(root / "keys")
    admin.private_directory(root / "state")

    public_key = admin.validate_public_key(root)

    require(
        public_key
        == trust.load_trusted_public_key(),
        "DISTRIBUTED_TRUST_KEY_MISMATCH",
    )

    release.verify_release(
        folder,
        target,
        public_key,
    )

    initial = bootstrap.load_bootstrap(
        target,
        public_key,
    )

    backend = GitHubBackend(
        root, target, public_key
    )

    backend.check_repository()

    return atomic_transaction(
        backend,
        folder,
        public_key,
        initial_pair=(
            initial.raw_manifest,
            initial.raw_signature,
        ),
    )
