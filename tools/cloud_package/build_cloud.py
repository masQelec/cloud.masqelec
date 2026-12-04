#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""Construccion controlada de Cloud masQelec."""

import argparse
import ast
import hashlib
import json
import re
import stat
import zipfile
import xml.etree.ElementTree as ET

from pathlib import Path, PurePosixPath


PREFIX = "service.cloud.masqelec/"

INVENTORY = (
    Path(__file__).resolve().parent
    / "runtime_inventory.json"
)

RUNNERS = {
    "tools/tvheadend_early_boot_run.py",
    "tools/rclone_two_mount_early_boot_run.py",
}

REQUIRED = RUNNERS | {
    "addon.xml",
    "service.py",
    "lib/log_utils.py",
    "lib/update_pvr.py",
    "lib/device_utils.py",
    "lib/rclone_two_mount_standalone_role.py",
    "lib/rclone_two_mount_client_early_boot.py",
    "lib/firmware_policy.py",
    "lib/firmware_https_download.py",
    "lib/firmware_service.py",
    "resources/firmware/public.pem",
}

for target in (
    "Amlogic-ng.arm",
    "Amlogic-ne.aarch64",
):
    for filename in (
        "manifest.json",
        "manifest.sig",
    ):
        REQUIRED.add(
            f"resources/firmware/bootstrap/"
            f"{target}/{filename}"
        )


class PackageError(RuntimeError):
    pass


def require(condition, reason):

    if not condition:
        raise PackageError(reason)


def validate_inventory(items):

    require(
        isinstance(items, list)
        and all(type(item) is str for item in items),
        "INVALID_INVENTORY",
    )

    require(
        len(items) == len(set(items)),
        "DUPLICATE_INVENTORY_ENTRY",
    )

    names = set(items)

    require(
        REQUIRED <= names,
        "MISSING_RUNTIME_FILES: "
        + ", ".join(sorted(REQUIRED - names)),
    )

    for name in names:

        path = PurePosixPath(name)

        require(
            not path.is_absolute()
            and ".." not in path.parts
            and "\\" not in name
            and path.as_posix() == name,
            "UNSAFE_PACKAGE_PATH",
        )

        require(
            not set(path.parts).intersection({
                "tests", "docs", "lab", "labs", ".git", "__pycache__"
            }),
            "DEVELOPMENT_FILE_DENIED",
        )

        require(
            not name.endswith(
                (".pyc", ".pyo", ".key")
            ),
            "UNSAFE_FILE_TYPE",
        )

        if name.startswith("tools/"):

            require(
                name in RUNNERS,
                "DEVELOPMENT_TOOL_DENIED",
            )

    return sorted(names)


def read_source(root, relative):

    path = root / relative

    require(
        path.is_file()
        and not path.is_symlink()
        and path.resolve() == path,
        "MISSING_OR_UNSAFE_SOURCE: " + relative,
    )

    return path.read_bytes()


def prepare_files(root, inventory, version, enabled):

    require(
        re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version),
        "INVALID_ADDON_VERSION",
    )

    require(
        type(enabled) is bool,
        "INVALID_RUNTIME_MODE",
    )

    files = {}

    for name in validate_inventory(inventory):

        raw = read_source(root, name)

        if name.endswith(".py"):

            ast.parse(
                raw.decode("utf-8"),
                filename=name,
                feature_version=(3, 11),
            )

        files[name] = raw

    manifest = files["addon.xml"]

    old_version = ET.fromstring(
        manifest
    ).attrib["version"]

    old = (
        f'version="{old_version}"'
    ).encode()

    require(
        manifest.count(old) == 1,
        "AMBIGUOUS_ADDON_VERSION",
    )

    files["addon.xml"] = manifest.replace(
        old,
        f'version="{version}"'.encode(),
        1,
    )

    name = "lib/firmware_policy.py"

    raw = files[name]

    require(
        raw.count(b"RUNTIME_ENABLED = False") == 1,
        "SOURCE_RUNTIME_MUST_BE_DISABLED",
    )

    if enabled:

        raw = raw.replace(
            b"RUNTIME_ENABLED = False",
            b"RUNTIME_ENABLED = True",
            1,
        )

    files[name] = raw

    constants = ast.parse(
        files["lib/constants.py"].decode("utf-8")
    )

    for node in constants.body:

        if isinstance(node, ast.Assign):

            names = [
                target.id
                for target in node.targets
                if isinstance(target, ast.Name)
            ]

            if "RCLONE_TWO_MOUNT_DEV_FAKE_BOOT_LAB_ENABLED" in names:

                require(
                    isinstance(node.value, ast.Constant)
                    and node.value.value is False,
                    "DEVELOPMENT_BOOT_MODE_ENABLED",
                )

    return files


def verify_archive(output, expected):

    with zipfile.ZipFile(output) as archive:

        require(
            archive.testzip() is None,
            "ZIP_CRC_FAILED",
        )

        names = archive.namelist()

        require(
            len(names) == len(set(names)),
            "ZIP_DUPLICATE_ENTRY",
        )

        require(
            set(names) == {
                PREFIX + name for name in expected
            },
            "ZIP_INVENTORY_MISMATCH",
        )

        for entry in archive.infolist():

            relative = entry.filename[len(PREFIX):]

            require(
                archive.read(entry) == expected[relative],
                "ZIP_CONTENT_MISMATCH: " + relative,
            )

            require(
                entry.external_attr >> 16
                == stat.S_IFREG | 0o644,
                "ZIP_MODE_MISMATCH",
            )


def build(root, output, version, enabled):

    root = Path(root).resolve()

    inventory = json.loads(
        INVENTORY.read_text()
    )

    files = prepare_files(
        root, inventory, version, enabled
    )

    with zipfile.ZipFile(output, "x") as archive:

        for name, raw in sorted(files.items()):

            entry = zipfile.ZipInfo(PREFIX + name)

            entry.create_system = 3

            entry.external_attr = (
                (stat.S_IFREG | 0o644) << 16
            )

            archive.writestr(
                entry,
                raw,
                compress_type=zipfile.ZIP_DEFLATED,
                compresslevel=9,
            )

    verify_archive(output, files)

    return len(files)


def main():

    parser = argparse.ArgumentParser()

    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--version", required=True)

    parser.add_argument(
        "--enable-firmware",
        action="store_true",
    )

    args = parser.parse_args()

    count = build(
        args.source,
        args.output,
        args.version,
        args.enable_firmware,
    )

    print("ZIP_ENTRIES=" + str(count))
    print("ZIP_VERSION=" + args.version)
    print("ZIP_RUNTIME_ENABLED=" + str(args.enable_firmware))
    print("ZIP_SHA256=" + hashlib.sha256(
        args.output.read_bytes()
    ).hexdigest())

    print("ZIP_INTEGRITY=PASS")


if __name__ == "__main__":
    main()
