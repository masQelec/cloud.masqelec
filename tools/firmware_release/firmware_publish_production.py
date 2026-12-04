#!/usr/bin/env python3
"""Entrada administrativa de firmware KodiELEC.

Produccion exclusivamente mediante GitHub Releases.
"""

import os
import stat

from pathlib import Path

import firmware_publish as publish
import firmware_release as release

from lib import firmware_signature as signature
from lib import firmware_trust as trust


DEFAULT_ROOT = (
    Path.home()
    / ".config/masqelec/firmware-publisher"
)

def outside_git(path):

    path = Path(path).absolute()

    publish.require(
        path.resolve() == path,
        "UNSAFE_ADMINISTRATIVE_PATH",
    )

    publish.require(
        all(
            not os.path.lexists(parent / ".git")
            for parent in (path, *path.parents)
        ),
        "ADMINISTRATIVE_STATE_INSIDE_GIT",
    )

    return path

def private_directory(path):

    path = outside_git(path)

    publish.validate_directory(path)

    publish.require(
        stat.S_IMODE(path.stat().st_mode) == 0o700,
        "ADMINISTRATIVE_DIRECTORY_NOT_PRIVATE",
    )

    return path

def private_file(path, maximum):

    path = outside_git(path)

    raw = release.read_bounded(path, maximum)

    publish.require(
        stat.S_IMODE(path.stat().st_mode) == 0o600,
        "ADMINISTRATIVE_FILE_NOT_PRIVATE",
    )

    return raw

def validate_public_key(root):

    key = private_file(
        root / "keys/public.pem",
        signature.MAX_PUBLIC_KEY_BYTES,
    )

    expected = private_file(
        root / "keys/public.sha256",
        128,
    )

    actual = trust.public_key_fingerprint(
        key
    ).encode("ascii") + b"\n"

    publish.require(
        actual == expected,
        "ADMINISTRATIVE_PUBLIC_KEY_MISMATCH",
    )

    return key

def inspect_publication(
    *,
    root,
    target,
    folder,
):

    root = private_directory(root)

    private_directory(root / "keys")

    public_key = validate_public_key(root)

    publication, _ = release.verify_release(
        folder,
        target,
        public_key,
    )

    return publication

def publish_production(
    *,
    root,
    target,
    folder,
    authorized=False,
):

    from firmware_publish_github import (
        publish_production as github_publish
    )

    return github_publish(
        root=root,
        target=target,
        folder=folder,
        authorized=authorized,
    )
