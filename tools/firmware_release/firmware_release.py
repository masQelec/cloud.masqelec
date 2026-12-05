#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Preparacion local de publicaciones firmadas KodiELEC.

No contiene operaciones de red ni modifica el firmware
original. La clave privada permanece fuera del addon.
"""

import argparse
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile

from pathlib import Path

# La herramienta administrativa reside en cloud.masqelec.
# Los validadores pertenecen al repositorio hermano
# service.cloud.masqelec, no se duplican aqui.

DISTRIBUTION_ROOT = Path(__file__).resolve().parents[2]

DEFAULT_ADDON_ROOT = (
    DISTRIBUTION_ROOT.parent
    / "service.cloud.masqelec"
    / "service.cloud.masqelec"
)

ADDON_ROOT = Path(
    os.environ.get(
        "MASQELEC_ADDON_ROOT",
        str(DEFAULT_ADDON_ROOT),
    )
).resolve()

if not (
    ADDON_ROOT.is_dir()
    and (ADDON_ROOT / "addon.xml").is_file()
    and (ADDON_ROOT / "lib/firmware_manifest.py").is_file()
    and (ADDON_ROOT / "lib/firmware_package.py").is_file()
):
    raise RuntimeError(
        "VALIDATOR_REPOSITORY_NOT_FOUND: "
        + str(ADDON_ROOT)
    )

sys.path.insert(0, str(ADDON_ROOT))

from lib import firmware_manifest as manifest
from lib import firmware_package as package
from lib import firmware_policy as policy
from lib import firmware_version as firmware_version
from lib import firmware_signature as signature
from lib import firmware_trust as trust


OPENSSL = "/usr/bin/openssl"

MAX_ARCHIVE_MEMBERS = 4096


class ReleaseToolError(RuntimeError):
    pass


def require(condition, code):

    if not condition:

        raise ReleaseToolError(code)


def canonical_json(data):

    return (
        json.dumps(
            data,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=True,
            allow_nan=False,
        ) + "\n"
    ).encode("ascii")


def file_identity(info):

    return (
        info.st_dev,
        info.st_ino,
        info.st_size,
        info.st_mtime_ns,
        info.st_ctime_ns,
    )


def safe_file(path, maximum, private=False):

    path = Path(path).absolute()

    require(
        path.resolve() == path,
        "UNSAFE_FILE_PATH",
    )

    info = path.lstat()

    require(
        stat.S_ISREG(info.st_mode)
        and info.st_nlink == 1
        and info.st_uid == os.geteuid()
        and not info.st_mode & 0o022
        and 0 < info.st_size <= maximum,
        "UNSAFE_INPUT_FILE",
    )

    if private:

        require(
            stat.S_IMODE(info.st_mode) == 0o600,
            "PRIVATE_KEY_PERMISSIONS",
        )

    return path


def read_bounded(path, maximum):

    path = safe_file(path, maximum)

    fd = os.open(
        path,
        os.O_RDONLY
        | os.O_NOFOLLOW
        | os.O_NONBLOCK,
    )

    with os.fdopen(fd, "rb") as stream:

        before = os.fstat(stream.fileno())

        require(
            stat.S_ISREG(before.st_mode)
            and before.st_nlink == 1
            and before.st_uid == os.geteuid()
            and not before.st_mode & 0o022
            and 0 < before.st_size <= maximum,
            "UNSAFE_OPEN_FILE",
        )

        raw = stream.read(maximum + 1)

        require(
            len(raw) == before.st_size
            and file_identity(before)
            == file_identity(
                os.fstat(stream.fileno())
            )
            == file_identity(path.lstat()),
            "INPUT_FILE_CHANGED",
        )

    return raw


def hash_file(path):

    digest = hashlib.sha256()

    with path.open("rb") as stream:

        while True:

            block = stream.read(1024 * 1024)

            if not block:

                break

            digest.update(block)

    return digest.hexdigest()


def validate_private_key(path):

    path = safe_file(
        path,
        65536,
        private=True,
    )

    # No aceptar claves privadas dentro de
    # ningun repositorio Git.

    for parent in path.parents:

        require(
            not os.path.lexists(parent / ".git"),
            "PRIVATE_KEY_INSIDE_GIT_REPOSITORY",
        )

    return path


def run_openssl(*arguments):

    result = subprocess.run(
        [OPENSSL, *arguments],
        stdout=subprocess.PIPE,
        check=False,
        timeout=120,
    )

    require(
        result.returncode == 0,
        "OPENSSL_OPERATION_FAILED",
    )

    return result.stdout


def public_key_from_private(path):

    path = validate_private_key(path)

    public = run_openssl(
        "pkey",
        "-in", str(path),
        "-pubout",
    )

    trust.public_key_fingerprint(public)

    return public


def sign_manifest(raw, private_key):

    private_key = validate_private_key(
        private_key
    )

    with tempfile.TemporaryDirectory(
        prefix="masqelec-release-sign-"
    ) as directory:

        folder = Path(directory)

        source = folder / "manifest.json"

        source.write_bytes(raw)

        signed = run_openssl(
            "pkeyutl",
            "-sign",
            "-inkey", str(private_key),
            "-rawin",
            "-in", str(source),
        )

    require(
        len(signed) == signature.SIGNATURE_BYTES,
        "INVALID_GENERATED_SIGNATURE",
    )

    return signed


def sync_directory(path):

    fd = os.open(
        path,
        os.O_RDONLY | os.O_DIRECTORY,
    )

    try:

        os.fsync(fd)

    finally:

        os.close(fd)


def open_private_new(path):

    """Create an exclusive private file,
    independently of the caller's umask.
    """

    fd = os.open(
        path,
        os.O_WRONLY
        | os.O_CREAT
        | os.O_EXCL
        | os.O_NOFOLLOW
        | os.O_CLOEXEC,
        0o600,
    )

    try:

        os.fchmod(fd, 0o600)

        info = os.fstat(fd)

        require(
            stat.S_ISREG(info.st_mode)
            and info.st_uid == os.geteuid()
            and info.st_nlink == 1
            and stat.S_IMODE(info.st_mode) == 0o600,
            "UNSAFE_CREATED_FILE",
        )

        return os.fdopen(fd, "wb")

    except BaseException:

        os.close(fd)

        raise


def write_new(path, raw):

    with open_private_new(path) as stream:

        stream.write(raw)

        stream.flush()

        os.fsync(stream.fileno())

    sync_directory(path.parent)


def new_output(path):

    path = Path(path).absolute()

    require(
        path.parent.resolve() == path.parent
        and path.parent.is_dir(),
        "UNSAFE_OUTPUT_PARENT",
    )

    require(
        not os.path.lexists(path),
        "OUTPUT_ALREADY_EXISTS",
    )

    path.mkdir(mode=0o700)

    sync_directory(path.parent)

    return path


def extract_metadata(path, target):

    route = policy.route_for_target(target)

    path = safe_file(
        path,
        manifest.MAX_PACKAGE_BYTES,
    )

    pattern = (
        re.escape("CoreELEC-" + route.target + "-")
        + r"(?P<version>[0-9]+\.[0-9]+"
        + r"(?:\.[0-9]+)?)"
        + r"-[A-Za-z][A-Za-z0-9]{0,31}"
        + r"_devel_(?P<build>[0-9]{14})\.tar"
    )

    match = re.fullmatch(pattern, path.name)

    require(
        match is not None,
        "INVALID_FIRMWARE_FILENAME",
    )

    before = path.lstat()

    digest = hash_file(path)

    with tarfile.open(
        path,
        mode="r:",
    ) as archive:

        members = []

        extracted = 0

        for member in archive:

            require(
                len(members) < MAX_ARCHIVE_MEMBERS,
                "TOO_MANY_ARCHIVE_MEMBERS",
            )

            require(
                member.isfile() or member.isdir(),
                "UNSUPPORTED_ARCHIVE_ENTRY",
            )

            if member.isfile():

                extracted += member.size

            require(
                extracted
                <= manifest.MAX_EXTRACTED_BYTES,
                "ARCHIVE_EXTRACTION_LIMIT",
            )

            members.append(member)

        root = path.stem

        sizes = {}

        for name in ("KERNEL", "SYSTEM"):

            expected = root + "/target/" + name

            entries = [
                item
                for item in members
                if item.name == expected
            ]

            require(
                len(entries) == 1
                and entries[0].isfile()
                and entries[0].size > 0,
                "INVALID_ARCHIVE_COMPONENT",
            )

            sizes[name] = entries[0].size

    require(
        file_identity(before)
        == file_identity(path.lstat()),
        "SOURCE_PACKAGE_CHANGED",
    )

    return (
        match.group("version"),
        match.group("build"),
        {
            "filename": path.name,
            "sha256": digest,
            "size_bytes": before.st_size,
            "extracted_bytes": extracted,
            "kernel_bytes": sizes["KERNEL"],
            "system_bytes": sizes["SYSTEM"],
        },
    )


def authenticated_metadata(
    folder,
    target,
    public_key,
):

    folder = Path(folder).absolute()

    require(
        folder.resolve() == folder
        and folder.is_dir(),
        "UNSAFE_PUBLICATION_DIRECTORY",
    )

    raw = read_bounded(
        folder / "manifest.json",
        signature.MAX_MANIFEST_BYTES,
    )

    signed = read_bounded(
        folder / "manifest.sig",
        signature.SIGNATURE_BYTES,
    )

    publication = manifest.authenticate_manifest(
        raw,
        signed,
        public_key,
        target,
    )

    return publication, raw, signed


def verify_release(
    folder,
    target,
    public_key,
):

    folder = Path(folder).absolute()

    publication, raw, signed = (
        authenticated_metadata(
            folder,
            target,
            public_key,
        )
    )

    allowed = {
        "manifest.json",
        "manifest.sig",
        "releases",
    }

    require(
        {
            item.name
            for item in folder.iterdir()
        }.issubset(allowed),
        "UNEXPECTED_PUBLICATION_CONTENT",
    )

    releases = folder / "releases"

    validation = None

    if publication.enabled:

        require(
            releases.resolve() == releases
            and releases.is_dir(),
            "RELEASES_DIRECTORY_REQUIRED",
        )

        path = releases / publication.package.filename

        require(
            {item.name for item in releases.iterdir()}
            == {publication.package.filename},
            "UNEXPECTED_RELEASE_FILES",
        )

        safe_file(
            path,
            manifest.MAX_PACKAGE_BYTES,
        )

        validation = package.validate_package(
            path,
            publication,
        )

    else:

        # Una revocacion no necesita distribuir un TAR.

        require(
            not os.path.lexists(releases),
            "DISABLED_RELEASE_CONTAINS_PACKAGE",
        )

    return publication, validation


def write_metadata(
    folder,
    data,
    private_key,
    public_key,
    target,
):

    raw = canonical_json(data)

    publication = manifest.parse_manifest(
        raw,
        target,
    )

    signed = sign_manifest(
        raw,
        private_key,
    )

    checked = manifest.authenticate_manifest(
        raw,
        signed,
        public_key,
        target,
    )

    require(
        checked == publication,
        "SIGNED_MANIFEST_CONTEXT_CHANGED",
    )

    write_new(
        folder / "manifest.json",
        raw,
    )

    write_new(
        folder / "manifest.sig",
        signed,
    )

    return publication


def require_sequence(
    sequence,
    previous,
    target,
    public_key,
):

    require(
        type(sequence) is int
        and 1 <= sequence
        <= manifest.MAX_RELEASE_SEQUENCE,
        "INVALID_PUBLICATION_SEQUENCE",
    )

    if previous is None:

        require(
            sequence == 1,
            "PREVIOUS_PUBLICATION_REQUIRED",
        )

        return

    prior, _, _ = authenticated_metadata(
        previous,
        target,
        public_key,
    )

    require(
        sequence > prior.release_sequence,
        "PUBLICATION_SEQUENCE_NOT_INCREASING",
    )


def prepare_release(
    *,
    tar_path,
    target,
    build_id,
    sequence,
    minimum_addon_version,
    source_versions=None,
    enabled,
    private_key,
    output,
    previous=None,
    same_generation=False,
):

    require(
        type(enabled) is bool,
        "INVALID_RELEASE_AUTHORIZATION",
    )

    require(
        type(same_generation) is bool,
        "INVALID_SOURCE_POLICY",
    )

    if same_generation:

        require(
            source_versions is None,
            "CONFLICTING_SOURCE_POLICIES",
        )

        require(
            firmware_version.addon_version_allowed(
                minimum_addon_version,
                "2.3.20",
            ),
            "SCHEMA2_DIRECTOR_MINIMUM_REQUIRED",
        )

        manifest_schema = (
            policy.MANIFEST_SCHEMA_GENERATION
        )

    else:

        require(
            type(source_versions) is list
            and bool(source_versions),
            "INVALID_SOURCE_VERSIONS",
        )

        manifest_schema = policy.MANIFEST_SCHEMA

    public_key = public_key_from_private(
        private_key
    )

    require_sequence(
        sequence,
        previous,
        target,
        public_key,
    )

    tar_path = safe_file(
        tar_path,
        manifest.MAX_PACKAGE_BYTES,
    )

    route = policy.route_for_target(target)

    version, build, details = extract_metadata(
        tar_path,
        target,
    )

    data = {
        "schema": manifest_schema,
        "distribution": manifest.DISTRIBUTION,
        "kodi_generation": int(route.generation),
        "target": route.target,
        "device": route.device,
        "architecture": route.architecture,
        "enabled": enabled,
        "release_sequence": sequence,
        "version": version,
        "build": build,
        "build_id": build_id,
        "minimum_addon_version": minimum_addon_version,
        "package": details,
    }

    if not same_generation:
        data["source_versions"] = source_versions

    publication = manifest.parse_manifest(
        canonical_json(data),
        target,
    )

    # Incluso si la publicacion se prepara
    # desactivada, validar el TAR completo.

    package.validate_package(
        tar_path,
        publication,
    )

    output = new_output(output)

    if enabled:

        releases = output / "releases"

        releases.mkdir(mode=0o700)

        destination = releases / tar_path.name

        with open_private_new(destination) as sink:

            with tar_path.open("rb") as source:

                shutil.copyfileobj(
                    source,
                    sink,
                    length=1024 * 1024,
                )

            sink.flush()

            os.fsync(sink.fileno())

        sync_directory(releases)

        package.validate_package(
            destination,
            publication,
        )

    write_metadata(
        output,
        data,
        private_key,
        public_key,
        target,
    )

    verified, _ = verify_release(
        output,
        target,
        public_key,
    )

    require(
        verified == publication,
        "PREPARED_RELEASE_MISMATCH",
    )

    sync_directory(output)

    return publication


def disable_release(
    *,
    previous,
    target,
    sequence,
    private_key,
    output,
):

    public_key = public_key_from_private(
        private_key
    )

    require_sequence(
        sequence,
        previous,
        target,
        public_key,
    )

    prior, raw, _ = authenticated_metadata(
        previous,
        target,
        public_key,
    )

    data = json.loads(raw)

    data["enabled"] = False

    data["release_sequence"] = sequence

    output = new_output(output)

    publication = write_metadata(
        output,
        data,
        private_key,
        public_key,
        target,
    )

    checked, _ = verify_release(
        output,
        target,
        public_key,
    )

    require(
        checked == publication
        and publication.enabled is False
        and publication.package == prior.package,
        "DISABLED_RELEASE_MISMATCH",
    )

    return publication


def print_result(publication):

    print("TARGET=" + publication.target)

    print(
        "MANIFEST_SCHEMA="
        + str(publication.schema)
    )

    print(
        "SOURCE_POLICY="
        + (
            "SAME_GENERATION"
            if publication.schema == policy.MANIFEST_SCHEMA_GENERATION
            else "EXPLICIT_LIST"
        )
    )

    print(
        "RELEASE_SEQUENCE="
        + str(publication.release_sequence)
    )

    print("VERSION=" + publication.version)
    print("BUILD=" + publication.build)
    print("BUILD_ID=" + publication.build_id)

    print(
        "ENABLED="
        + ("YES" if publication.enabled else "NO")
    )

    print(
        "PACKAGE_SHA256="
        + publication.package.sha256
    )

    print("PUBLICATION_VERIFIED=PASS")


def main(argv=None):

    parser = argparse.ArgumentParser(
        description=__doc__
    )

    commands = parser.add_subparsers(
        dest="command",
        required=True,
    )

    prepare = commands.add_parser("prepare")
    verify = commands.add_parser("verify")
    disable = commands.add_parser("disable")

    publish = commands.add_parser(
        "publish",
        help="Publicacion administrativa de firmware",
    )

    for command in (prepare, verify, disable, publish):

        command.add_argument(
            "--target",
            required=True,
            choices=sorted(
                policy.SUPPORTED_TARGETS
            ),
        )

    for command in (prepare, disable):

        command.add_argument(
            "--sequence",
            type=int,
            required=True,
        )

        command.add_argument(
            "--private-key",
            type=Path,
            required=True,
        )

        command.add_argument(
            "--output",
            type=Path,
            required=True,
        )

    prepare.add_argument(
        "--previous",
        type=Path,
    )

    disable.add_argument(
        "--previous",
        type=Path,
        required=True,
    )

    prepare.add_argument(
        "--tar",
        dest="tar_path",
        type=Path,
        required=True,
    )

    prepare.add_argument(
        "--build-id",
        required=True,
    )

    prepare.add_argument(
        "--minimum-addon-version",
        required=True,
    )

    source_policy = (
        prepare.add_mutually_exclusive_group(
            required=True
        )
    )

    source_policy.add_argument(
        "--source-version",
        dest="source_versions",
        action="append",
        help="Compatibilidad mediante lista schema 1",
    )

    source_policy.add_argument(
        "--same-generation",
        action="store_true",
        help="Cualquier version anterior de la misma generacion (schema 2)",
    )

    prepare.add_argument(
        "--enable",
        dest="enabled",
        action="store_true",
    )

    verify.add_argument(
        "--folder",
        type=Path,
        required=True,
    )

    verify.add_argument(
        "--public-key",
        type=Path,
        required=True,
    )

    publish.add_argument(
        "--folder",
        type=Path,
        required=True,
    )

    publish.add_argument(
        "--admin-root",
        dest="root",
        type=Path,
        default=(
            Path.home()
            / ".config/masqelec/firmware-publisher"
        ),
    )

    publish.add_argument(
        "--execute",
        action="store_true",
        help="Autoriza escrituras en produccion",
    )

    options = vars(
        parser.parse_args(argv)
    )

    command = options.pop("command")

    try:

        if command == "publish":

            import firmware_publish_production as production

            execute = options.pop("execute")

            publication = production.inspect_publication(
                **options
            )

            print_result(publication)

            if execute:

                result = production.publish_production(
                    authorized=True,
                    **options,
                )

                print("PRODUCTION_PUBLICATION=" + result)

            else:

                print("PRODUCTION_PUBLICATION=DRY_RUN")

            return 0

        if command == "prepare":

            publication = prepare_release(
                **options
            )

        elif command == "disable":

            publication = disable_release(
                **options
            )

        else:

            key_path = options.pop(
                "public_key"
            )

            public_key = read_bounded(
                key_path,
                signature.MAX_PUBLIC_KEY_BYTES,
            )

            publication, _ = verify_release(
                public_key=public_key,
                **options,
            )

        print_result(publication)

        return 0

    except Exception as error:

        print(
            "PUBLICATION_FAILED="
            + type(error).__name__
            + ":"
            + str(error),
            file=sys.stderr,
        )

        return 1


if __name__ == "__main__":

    raise SystemExit(main())
