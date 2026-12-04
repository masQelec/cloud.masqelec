#!/usr/bin/env python3
"""Publicacion transaccional de firmware.
Backend exclusivamente local para laboratorio.
"""

import base64
import fcntl
import json
import os
import shutil
import stat
import tempfile

from contextlib import contextmanager
from pathlib import Path

import firmware_release as release

from lib import firmware_manifest as manifest
from lib import firmware_policy as policy
from lib import firmware_signature as signature


class PublishError(RuntimeError):
    pass


def require(condition, code):
    if not condition:
        raise PublishError(code)


def validate_directory(path):
    path = Path(path).absolute()

    require(
        path.resolve() == path,
        "UNSAFE_DIRECTORY_PATH",
    )

    info = path.lstat()

    require(
        stat.S_ISDIR(info.st_mode)
        and info.st_uid == os.geteuid()
        and not info.st_mode & 0o022,
        "UNSAFE_DIRECTORY",
    )

    return path


def ensure_directory(path):
    path = Path(path).absolute()

    validate_directory(path.parent)

    if not os.path.lexists(path):
        path.mkdir(mode=0o700)
        release.sync_directory(path.parent)

    return validate_directory(path)


@contextmanager
def locked(path):
    path = Path(path)

    validate_directory(path.parent)

    fd = os.open(
        path,
        os.O_RDWR | os.O_CREAT
        | os.O_NOFOLLOW | os.O_CLOEXEC,
        0o600,
    )

    try:
        info = os.fstat(fd)

        require(
            stat.S_ISREG(info.st_mode)
            and info.st_nlink == 1
            and info.st_uid == os.geteuid()
            and stat.S_IMODE(info.st_mode) == 0o600,
            "UNSAFE_PUBLICATION_LOCK",
        )

        try:
            fcntl.flock(
                fd,
                fcntl.LOCK_EX | fcntl.LOCK_NB,
            )
        except BlockingIOError:
            raise PublishError(
                "PUBLICATION_LOCK_BUSY"
            ) from None

        yield

    finally:
        os.close(fd)


def atomic_write(path, raw):
    path = Path(path)

    validate_directory(path.parent)

    fd, filename = tempfile.mkstemp(
        prefix=".publication-",
        dir=path.parent,
    )

    temporary = Path(filename)

    try:
        with os.fdopen(fd, "wb") as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())

        os.replace(temporary, path)
        release.sync_directory(path.parent)

    finally:
        if temporary.exists():
            temporary.unlink()


def read_optional(path, maximum):
    if not os.path.lexists(path):
        return None

    return release.read_bounded(path, maximum)


def encode_pair(pair):
    return [
        None if raw is None else
        base64.b64encode(raw).decode("ascii")
        for raw in pair
    ]


def decode_pair(data):
    require(
        type(data) is list and len(data) == 2,
        "INVALID_PUBLICATION_PAIR",
    )

    result = tuple(
        None if raw is None else
        base64.b64decode(raw, validate=True)
        for raw in data
    )

    require(
        result == (None, None)
        or (
            all(type(raw) is bytes for raw in result)
            and 0 < len(result[0])
            <= signature.MAX_MANIFEST_BYTES
            and len(result[1])
            == signature.SIGNATURE_BYTES
        ),
        "INVALID_PUBLICATION_PAIR",
    )

    return result


def authenticate(pair, public_key, target):
    require(
        all(type(raw) is bytes for raw in pair),
        "INCOMPLETE_REMOTE_PUBLICATION",
    )

    return manifest.authenticate_manifest(
        pair[0], pair[1], public_key, target,
    )


class LocalBackend:

    def __init__(
        self, root, target, *, laboratory=False
    ):
        require(
            laboratory is True
            and policy.RUNTIME_ENABLED is False,
            "PUBLICATION_LAB_REQUIRED",
        )

        root = validate_directory(root)

        require(
            root.is_relative_to(Path("/tmp"))
            and root != Path("/tmp"),
            "LOCAL_LAB_OUTSIDE_TMP",
        )

        route = policy.route_for_target(target)

        self.target = route.target

        folder = ensure_directory(root / "firmware")
        folder = ensure_directory(
            folder / route.generation
        )

        self.directory = ensure_directory(
            folder / route.target
        )

        self.lock_path = (
            self.directory / ".publisher.lock"
        )

        self.journal_path = (
            self.directory / ".publication.json"
        )

    def read_pair(self):
        return (
            read_optional(
                self.directory / "manifest.json",
                signature.MAX_MANIFEST_BYTES,
            ),
            read_optional(
                self.directory / "manifest.sig",
                signature.SIGNATURE_BYTES,
            ),
        )

    def package_path(self, publication):
        require(
            publication.target == self.target,
            "PACKAGE_TARGET_MISMATCH",
        )

        folder = ensure_directory(
            self.directory / "releases"
        )

        return folder / publication.package.filename

    def verify_package(self, publication):
        path = self.package_path(publication)

        if not os.path.lexists(path):
            return False

        release.safe_file(
            path,
            manifest.MAX_PACKAGE_BYTES,
        )

        require(
            path.stat().st_size
            == publication.package.size_bytes
            and release.hash_file(path)
            == publication.package.sha256,
            "IMMUTABLE_PACKAGE_CONFLICT",
        )

        return True

    def put_package(self, publication, source):
        if self.verify_package(publication):
            return "PACKAGE_ALREADY_PRESENT"

        destination = self.package_path(publication)

        source = release.safe_file(
            source,
            manifest.MAX_PACKAGE_BYTES,
        )

        fd, filename = tempfile.mkstemp(
            prefix=".package-",
            dir=destination.parent,
        )

        temporary = Path(filename)

        try:
            with os.fdopen(fd, "wb") as sink:
                os.fchmod(sink.fileno(), 0o600)

                with source.open("rb") as stream:
                    shutil.copyfileobj(
                        stream, sink, 1024 * 1024
                    )

                sink.flush()
                os.fsync(sink.fileno())

            require(
                temporary.stat().st_size
                == publication.package.size_bytes
                and release.hash_file(temporary)
                == publication.package.sha256,
                "PACKAGE_COPY_MISMATCH",
            )

            # Nunca sustituir un TAR existente.
            os.link(temporary, destination)
            release.sync_directory(destination.parent)

        finally:
            temporary.unlink()
            release.sync_directory(destination.parent)

        require(
            self.verify_package(publication),
            "PACKAGE_NOT_CONFIRMED",
        )

        return "PACKAGE_UPLOADED"

    def write_signature(self, raw):
        atomic_write(
            self.directory / "manifest.sig", raw
        )

    def write_manifest(self, raw):
        atomic_write(
            self.directory / "manifest.json", raw
        )


def history_path(backend):

    return (
        backend.journal_path.parent
        / "last-publication.json"
    )


def read_history(backend, public_key):

    raw = read_optional(
        history_path(backend),
        128 * 1024,
    )

    if raw is None:
        return None

    record = json.loads(raw)

    require(
        type(record) is dict
        and set(record) == {
            "schema", "target", "pair"
        }
        and type(record["schema"]) is int
        and record["schema"] == 1
        and record["target"] == backend.target,
        "INVALID_PUBLICATION_HISTORY",
    )

    pair = decode_pair(record["pair"])

    publication = authenticate(
        pair,
        public_key,
        backend.target,
    )

    return publication, pair


def check_history(
    backend,
    public_key,
    pair,
):

    history = read_history(
        backend, public_key
    )

    if history is None:
        return

    previous, previous_pair = history

    require(
        pair != (None, None),
        "CONFIRMED_REMOTE_PUBLICATION_MISSING",
    )

    current = authenticate(
        pair,
        public_key,
        backend.target,
    )

    require(
        current.release_sequence
        >= previous.release_sequence,
        "CONFIRMED_REMOTE_SEQUENCE_ROLLBACK",
    )

    if (
        current.release_sequence
        == previous.release_sequence
    ):

        require(
            pair == previous_pair,
            "CONFIRMED_REMOTE_SEQUENCE_CONFLICT",
        )


def save_history(
    backend,
    public_key,
    pair,
):

    authenticate(
        pair,
        public_key,
        backend.target,
    )

    check_history(
        backend,
        public_key,
        pair,
    )

    record = {
        "schema": 1,
        "target": backend.target,
        "pair": encode_pair(pair),
    }

    atomic_write(
        history_path(backend),
        release.canonical_json(record),
    )


def validate_sequence(old, new):
    if old is None:
        require(
            new.release_sequence == 1,
            "FIRST_REMOTE_SEQUENCE_MUST_BE_ONE",
        )
        return

    require(
        new.release_sequence > old.release_sequence,
        "REMOTE_SEQUENCE_NOT_INCREASING",
    )


def publish_local(
    backend,
    folder,
    public_key,
    *,
    authorized=False,
):
    require(
        authorized is True,
        "PUBLICATION_NOT_AUTHORIZED",
    )

    require(
        type(backend) is LocalBackend,
        "UNSUPPORTED_PUBLICATION_BACKEND",
    )

    return _publish_transaction(
        backend, folder, public_key
    )


def _publish_transaction(
    backend,
    folder,
    public_key,
):
    """Motor interno compartido por los adaptadores.

    Cada entrada publica debe validar previamente
    el backend y la autorizacion correspondiente.
    """

    folder = Path(folder).absolute()

    with locked(backend.lock_path):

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
        current = backend.read_pair()

        journal = read_optional(
            backend.journal_path,
            128 * 1024,
        )

        if journal is None:

            check_history(
                backend,
                public_key,
                current,
            )

            if current == desired:
                authenticate(
                    current,
                    public_key,
                    backend.target,
                )

                if publication.enabled:
                    require(
                        backend.verify_package(publication),
                        "PUBLISHED_PACKAGE_MISSING",
                    )

                save_history(
                    backend,
                    public_key,
                    current,
                )

                return "ALREADY_PUBLISHED"

            if current == (None, None):
                prior = None
            else:
                prior = authenticate(
                    current,
                    public_key,
                    backend.target,
                )

            validate_sequence(prior, publication)

            if prior is not None:

                save_history(
                    backend,
                    public_key,
                    current,
                )

            old_pair = current

        else:

            record = json.loads(journal)

            require(
                type(record) is dict
                and set(record) == {
                    "schema", "target", "old", "new"
                }
                and record["schema"] == 1
                and record["target"] == backend.target,
                "INVALID_PUBLICATION_JOURNAL",
            )

            old_pair = decode_pair(record["old"])
            new_pair = decode_pair(record["new"])

            require(
                new_pair == desired,
                "DIFFERENT_PENDING_PUBLICATION",
            )

            prior = (
                None if old_pair == (None, None)
                else authenticate(
                    old_pair,
                    public_key,
                    backend.target,
                )
            )

            authenticate(
                new_pair,
                public_key,
                backend.target,
            )

            validate_sequence(prior, publication)

            # A crash can happen after committing history
            # but before removing the pending journal.
            history = read_history(
                backend, public_key
            )

            if history is not None:

                history_publication, history_pair = history

                require(
                    history_pair == old_pair
                    or history_pair == desired,
                    "PENDING_HISTORY_CONFLICT",
                )

                if history_pair == desired:

                    require(
                        current == desired,
                        "COMMITTED_PUBLICATION_CHANGED",
                    )

            require(
                current in (
                    old_pair,
                    (old_pair[0], desired[1]),
                    desired,
                ),
                "UNEXPECTED_REMOTE_METADATA",
            )

        if publication.enabled:

            backend.put_package(
                publication,
                folder / "releases"
                / publication.package.filename,
            )

        require(
            backend.read_pair() == current,
            "REMOTE_METADATA_CHANGED",
        )

        if journal is None:

            record = {
                "schema": 1,
                "target": backend.target,
                "old": encode_pair(old_pair),
                "new": encode_pair(desired),
            }

            # Registrar antes de modificar metadatos.
            atomic_write(
                backend.journal_path,
                release.canonical_json(record),
            )

        # Confirm journal durability on initial
        # publication and every recovery attempt.
        release.sync_directory(
            backend.journal_path.parent
        )

        intermediate = (
            old_pair[0], desired[1]
        )

        observed = backend.read_pair()

        if observed == old_pair:

            backend.write_signature(desired[1])

            require(
                backend.read_pair() == intermediate,
                "SIGNATURE_PUBLICATION_UNCONFIRMED",
            )

        observed = backend.read_pair()

        if observed == intermediate:

            backend.write_manifest(desired[0])

        require(
            backend.read_pair() == desired,
            "FINAL_PUBLICATION_MISMATCH",
        )

        final = authenticate(
            desired,
            public_key,
            backend.target,
        )

        require(
            final == publication,
            "FINAL_PUBLICATION_CONTEXT_CHANGED",
        )

        if publication.enabled:
            require(
                backend.verify_package(publication),
                "FINAL_PACKAGE_NOT_CONFIRMED",
            )

        # Commit authenticated history before removing
        # the pending transaction.
        save_history(
            backend,
            public_key,
            desired,
        )

        backend.journal_path.unlink()

        release.sync_directory(
            backend.journal_path.parent
        )

        return "PUBLISHED"
