#!/usr/bin/env python3
"""Adaptador rclone para el publicador KodiELEC.

Esta fase admite exclusivamente un backend local
aislado dentro de /tmp. No utiliza cuentas reales.
"""

import json
import os
import shutil
import stat
import subprocess
import tempfile

from pathlib import Path

import firmware_publish as publish
import firmware_release as release

from lib import firmware_manifest as manifest
from lib import firmware_policy as policy
from lib import firmware_signature as signature


LAB_REMOTE = "mqfwlab"

LAB_CONFIG = b"[mqfwlab]\ntype = local\n"

COMMAND_TIMEOUT = 3600


class RcloneLabBackend:

    def __init__(
        self,
        root,
        target,
        *,
        laboratory=False,
    ):

        publish.require(
            laboratory is True
            and policy.RUNTIME_ENABLED is False,
            "RCLONE_LAB_REQUIRED",
        )

        root = publish.validate_directory(root)

        publish.require(
            root.is_relative_to(Path("/tmp"))
            and root != Path("/tmp"),
            "RCLONE_LAB_OUTSIDE_TMP",
        )

        self.root = root

        self.route = policy.route_for_target(target)

        self.target = self.route.target

        binary = shutil.which("rclone")

        publish.require(
            binary is not None,
            "RCLONE_NOT_FOUND",
        )

        self.binary = str(
            Path(binary).resolve()
        )

        self.state = publish.ensure_directory(
            root / "publisher-state"
        )

        self.storage = publish.ensure_directory(
            root / "remote-storage"
        )

        self.config = self.state / "rclone.conf"

        if not os.path.lexists(self.config):

            release.write_new(
                self.config,
                LAB_CONFIG,
            )

        self.check_config()

        state = publish.ensure_directory(
            self.state / self.route.generation
        )

        state = publish.ensure_directory(
            state / self.target
        )

        self.lock_path = state / "publisher.lock"

        self.journal_path = state / "publication.json"

        self.directory = (
            self.storage
            / "firmware"
            / self.route.generation
            / self.target
        )

        self.remote = (
            LAB_REMOTE + ":" + str(self.directory)
        )

        self.run("mkdir", self.remote)

        self.run(
            "mkdir",
            self.remote + "/releases",
        )

    def check_config(self):

        raw = release.read_bounded(
            self.config, 4096
        )

        publish.require(
            raw == LAB_CONFIG
            and stat.S_IMODE(
                self.config.stat().st_mode
            ) == 0o600,
            "RCLONE_LAB_CONFIG_CHANGED",
        )

    def run(self, *arguments):

        self.check_config()

        # No heredar configuraciones ni remotos
        # definidos mediante variables de entorno.

        environment = {
            key: value
            for key, value in os.environ.items()
            if not key.upper().startswith("RCLONE_")
        }

        command = [
            self.binary,
            "--config", str(self.config),
            "--retries", "1",
            "--low-level-retries", "1",
            "--transfers", "1",
            "--checkers", "1",
            *arguments,
        ]

        result = subprocess.run(
            command,
            env=environment,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=COMMAND_TIMEOUT,
            check=False,
            umask=0o077,
        )

        publish.require(
            result.returncode == 0,
            "RCLONE_COMMAND_FAILED:"
            + arguments[0]
            + ":"
            + str(result.returncode),
        )

        return result.stdout

    def inventory(self, directory):

        publish.require(
            directory in (
                self.remote,
                self.remote + "/releases",
            ),
            "INVALID_RCLONE_DIRECTORY",
        )

        raw = self.run(
            "lsjson",
            directory,
            "--max-depth", "1",
        )

        publish.require(
            len(raw) <= 8 * 1024**2,
            "RCLONE_INVENTORY_TOO_LARGE",
        )

        records = json.loads(raw)

        publish.require(
            type(records) is list,
            "INVALID_RCLONE_INVENTORY",
        )

        result = {}

        for item in records:

            publish.require(
                type(item) is dict,
                "INVALID_RCLONE_ENTRY",
            )

            name = item.get("Name")

            publish.require(
                type(name) is str
                and bool(name)
                and "/" not in name
                and "\\" not in name
                and name not in (".", "..")
                and name not in result
                and type(item.get("IsDir")) is bool,
                "INVALID_RCLONE_ENTRY",
            )

            result[name] = item

        return result

    def remote_file(
        self,
        directory,
        name,
        maximum,
    ):

        records = self.inventory(directory)

        if name not in records:

            return None

        item = records[name]

        publish.require(
            item["IsDir"] is False
            and type(item.get("Size")) is int
            and 0 < item["Size"] <= maximum,
            "INVALID_REMOTE_FILE",
        )

        return (
            directory + "/" + name,
            item["Size"],
        )

    def download(
        self,
        source,
        destination,
        expected_size,
    ):

        self.run(
            "copyto",
            source,
            str(destination),
            "--ignore-times",
        )

        path = release.safe_file(
            destination,
            manifest.MAX_PACKAGE_BYTES,
        )

        publish.require(
            path.stat().st_size == expected_size,
            "REMOTE_DOWNLOAD_SIZE_MISMATCH",
        )

        return path

    def read_metadata(self, name, maximum):

        publish.require(
            name in ("manifest.json", "manifest.sig"),
            "INVALID_METADATA_NAME",
        )

        observed = self.remote_file(
            self.remote,
            name,
            maximum,
        )

        if observed is None:

            return None

        source, size = observed

        with tempfile.TemporaryDirectory(
            dir=self.state,
            prefix="metadata-",
        ) as directory:

            destination = Path(directory) / name

            self.download(
                source,
                destination,
                size,
            )

            return release.read_bounded(
                destination,
                maximum,
            )

    def read_pair(self):

        return (
            self.read_metadata(
                "manifest.json",
                signature.MAX_MANIFEST_BYTES,
            ),
            self.read_metadata(
                "manifest.sig",
                signature.SIGNATURE_BYTES,
            ),
        )

    def verify_package(self, publication):

        publish.require(
            publication.target == self.target,
            "PACKAGE_TARGET_MISMATCH",
        )

        details = publication.package

        observed = self.remote_file(
            self.remote + "/releases",
            details.filename,
            manifest.MAX_PACKAGE_BYTES,
        )

        if observed is None:

            return False

        source, size = observed

        publish.require(
            size == details.size_bytes,
            "IMMUTABLE_PACKAGE_CONFLICT",
        )

        with tempfile.TemporaryDirectory(
            dir=self.state,
            prefix="package-check-",
        ) as directory:

            destination = (
                Path(directory) / details.filename
            )

            self.download(
                source,
                destination,
                size,
            )

            publish.require(
                release.hash_file(destination)
                == details.sha256,
                "IMMUTABLE_PACKAGE_CONFLICT",
            )

        return True

    def put_package(self, publication, source):

        if self.verify_package(publication):

            return "PACKAGE_ALREADY_PRESENT"

        source = release.safe_file(
            source,
            manifest.MAX_PACKAGE_BYTES,
        )

        details = publication.package

        publish.require(
            source.name == details.filename
            and source.stat().st_size
            == details.size_bytes
            and release.hash_file(source)
            == details.sha256,
            "SOURCE_PACKAGE_MISMATCH",
        )

        destination = (
            self.remote
            + "/releases/"
            + details.filename
        )

        self.run(
            "copyto",
            str(source),
            destination,
            "--immutable",
        )

        publish.require(
            self.verify_package(publication),
            "PACKAGE_NOT_CONFIRMED",
        )

        return "PACKAGE_UPLOADED"

    def write_metadata(self, name, raw):

        publish.require(
            name in ("manifest.json", "manifest.sig"),
            "INVALID_METADATA_NAME",
        )

        maximum = (
            signature.SIGNATURE_BYTES
            if name == "manifest.sig"
            else signature.MAX_MANIFEST_BYTES
        )

        publish.require(
            type(raw) is bytes
            and 0 < len(raw) <= maximum,
            "INVALID_METADATA_SIZE",
        )

        if name == "manifest.sig":

            publish.require(
                len(raw) == signature.SIGNATURE_BYTES,
                "INVALID_SIGNATURE_SIZE",
            )

        with tempfile.TemporaryDirectory(
            dir=self.state,
            prefix="metadata-write-",
        ) as directory:

            source = Path(directory) / name

            release.write_new(source, raw)

            self.run(
                "copyto",
                str(source),
                self.remote + "/" + name,
                "--ignore-times",
            )

        publish.require(
            self.read_metadata(name, maximum) == raw,
            "REMOTE_METADATA_WRITE_MISMATCH",
        )

    def write_signature(self, raw):

        self.write_metadata("manifest.sig", raw)

    def write_manifest(self, raw):

        self.write_metadata("manifest.json", raw)


def publish_rclone_lab(
    backend,
    folder,
    public_key,
    *,
    authorized=False,
):

    publish.require(
        authorized is True,
        "PUBLICATION_NOT_AUTHORIZED",
    )

    publish.require(
        type(backend) is RcloneLabBackend
        and policy.RUNTIME_ENABLED is False,
        "UNSUPPORTED_PUBLICATION_BACKEND",
    )

    backend.check_config()

    return publish._publish_transaction(
        backend,
        folder,
        public_key,
    )
