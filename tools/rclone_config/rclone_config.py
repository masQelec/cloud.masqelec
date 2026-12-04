#!/usr/bin/env python3
"""Herramienta administrativa de configuraciones MQC2."""

import argparse
import getpass
import os
import re
import stat
import sys
import warnings

from pathlib import Path


DISTRIBUTION_ROOT = Path(
    __file__
).resolve().parents[2]

ADDON_ROOT = Path(
    os.environ.get(
        "MASQELEC_ADDON_ROOT",
        str(
            DISTRIBUTION_ROOT.parent
            / "service.cloud.masqelec"
            / "service.cloud.masqelec"
        ),
    )
).resolve()

sys.path.insert(0, str(ADDON_ROOT))

from lib import chacha_pure as crypto


MAX_CONFIG_BYTES = 16 * 1024**2
MAX_ENCRYPTED_BYTES = 32 * 1024**2


class ConfigToolError(RuntimeError):
    pass


def require(condition, code):

    if not condition:

        raise ConfigToolError(code)


require(
    Path(crypto.__file__).resolve()
    == ADDON_ROOT / "lib/chacha_pure.py",
    "UNEXPECTED_CRYPTO_PROVIDER",
)


def outside_git(path):

    path = Path(path).absolute()

    require(
        all(
            not os.path.lexists(parent / ".git")
            for parent in path.parents
        ),
        "SENSITIVE_FILE_INSIDE_GIT",
    )

    return path


def identity(info):

    return (
        info.st_dev,
        info.st_ino,
        info.st_size,
        info.st_mtime_ns,
        info.st_ctime_ns,
    )


def read_file(path, maximum, private=False):

    path = Path(path).absolute()

    require(
        path.resolve() == path,
        "UNSAFE_INPUT_PATH",
    )

    if private:

        outside_git(path)

    fd = os.open(
        path,
        os.O_RDONLY
        | os.O_NOFOLLOW
        | os.O_NONBLOCK,
    )

    with os.fdopen(fd, "rb") as stream:

        info = os.fstat(stream.fileno())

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
                stat.S_IMODE(info.st_mode)
                == 0o600,
                "PRIVATE_FILE_PERMISSIONS",
            )

        raw = stream.read(maximum + 1)

        require(
            len(raw) == info.st_size
            and identity(info)
            == identity(os.fstat(stream.fileno()))
            == identity(path.lstat()),
            "INPUT_FILE_CHANGED",
        )

    return raw


def validate_key(key):

    require(
        isinstance(key, bytes)
        and len(key) == 32,
        "KEY_MUST_BE_32_BYTES",
    )

    return key


def decode_hex_key(text):

    require(
        isinstance(text, str)
        and re.fullmatch(
            r"[0-9a-fA-F]{64}", text
        ) is not None,
        "KEY_MUST_BE_64_HEX_CHARACTERS",
    )

    return validate_key(
        bytes.fromhex(text)
    )


def read_key(
    path=None,
    *,
    key_format="hex",
    confirm=False,
):

    if path is not None:

        raw = read_file(
            path,
            128,
            private=True,
        )

        if key_format == "binary":

            return validate_key(raw)

        text = raw.decode("ascii")

        if text.endswith("\r\n"):

            text = text[:-2]

        elif text.endswith("\n"):

            text = text[:-1]

        return decode_hex_key(text)

    require(
        key_format == "hex",
        "BINARY_KEY_REQUIRES_FILE",
    )

    with warnings.catch_warnings():

        warnings.simplefilter(
            "error",
            getpass.GetPassWarning,
        )

        text = getpass.getpass(
            "Clave MQC2 (64 caracteres hex): "
        )

        key = decode_hex_key(text)

        if confirm:

            repeated = decode_hex_key(
                getpass.getpass(
                    "Repetir clave MQC2: "
                )
            )

            require(
                key == repeated,
                "KEY_CONFIRMATION_MISMATCH",
            )

    return key


def write_private(path, raw):

    path = Path(path).absolute()

    require(
        path.parent.resolve() == path.parent,
        "UNSAFE_OUTPUT_PATH",
    )

    info = path.parent.lstat()

    require(
        stat.S_ISDIR(info.st_mode)
        and info.st_uid == os.geteuid()
        and not info.st_mode & 0o022,
        "UNSAFE_OUTPUT_DIRECTORY",
    )

    fd = os.open(
        path,
        os.O_WRONLY
        | os.O_CREAT
        | os.O_EXCL
        | os.O_NOFOLLOW
        | os.O_CLOEXEC,
        0o600,
    )

    with os.fdopen(fd, "wb") as stream:

        os.fchmod(
            stream.fileno(),
            0o600,
        )

        stream.write(raw)

        stream.flush()

        os.fsync(stream.fileno())

    directory_fd = os.open(
        path.parent,
        os.O_RDONLY
        | os.O_DIRECTORY
        | os.O_NOFOLLOW,
    )

    try:

        os.fsync(directory_fd)

    finally:

        os.close(directory_fd)


def encrypt_config(source, destination, key):

    validate_key(key)

    plaintext = read_file(
        source,
        MAX_CONFIG_BYTES,
        private=True,
    )

    require(
        not plaintext.strip().startswith(b"MQC2"),
        "INPUT_ALREADY_ENCRYPTED",
    )

    encrypted = crypto.encrypt_v2(
        plaintext,
        key,
    )

    require(
        isinstance(encrypted, str)
        and encrypted.startswith("MQC2"),
        "INVALID_ENCRYPTED_FORMAT",
    )

    raw = encrypted.encode("ascii")

    require(
        len(raw) <= MAX_ENCRYPTED_BYTES,
        "ENCRYPTED_OUTPUT_TOO_LARGE",
    )

    require(
        crypto.decrypt_v2(encrypted, key)
        == plaintext,
        "ENCRYPTION_READBACK_MISMATCH",
    )

    write_private(destination, raw)

    return "MQC2_ENCRYPTION=PASS"


def authenticated_plaintext(source, key):

    validate_key(key)

    raw = read_file(
        source,
        MAX_ENCRYPTED_BYTES,
    )

    require(
        raw.strip().startswith(b"MQC2"),
        "UNSUPPORTED_ENCRYPTED_FORMAT",
    )

    try:

        plaintext = crypto.decrypt_v2(
            raw,
            key,
        )

    except Exception:

        raise ConfigToolError(
            "MQC2_AUTHENTICATION_FAILED"
        ) from None

    require(
        isinstance(plaintext, bytes)
        and len(plaintext) <= MAX_CONFIG_BYTES,
        "INVALID_DECRYPTED_CONTENT",
    )

    return plaintext


def decrypt_config(source, destination, key):

    destination = outside_git(destination)

    plaintext = authenticated_plaintext(
        source,
        key,
    )

    write_private(destination, plaintext)

    return "MQC2_DECRYPTION=PASS"


def verify_config(source, key):

    authenticated_plaintext(source, key)

    return "MQC2_AUTHENTICATION=PASS"


def main(argv=None):

    parser = argparse.ArgumentParser(
        description=__doc__,
    )

    commands = parser.add_subparsers(
        dest="command",
        required=True,
    )

    for name in (
        "encrypt",
        "decrypt",
        "verify",
    ):

        command = commands.add_parser(name)

        command.add_argument(
            "--input",
            type=Path,
            required=True,
        )

        command.add_argument(
            "--key-file",
            type=Path,
        )

        command.add_argument(
            "--key-format",
            choices=("hex", "binary"),
            default="hex",
        )

        if name != "verify":

            command.add_argument(
                "--output",
                type=Path,
                required=True,
            )

    args = parser.parse_args(argv)

    try:

        key = read_key(
            args.key_file,
            key_format=args.key_format,
            confirm=args.command == "encrypt",
        )

        if args.command == "encrypt":

            result = encrypt_config(
                args.input,
                args.output,
                key,
            )

        elif args.command == "decrypt":

            result = decrypt_config(
                args.input,
                args.output,
                key,
            )

        else:

            result = verify_config(
                args.input,
                key,
            )

        print(result)

        return 0

    except ConfigToolError as error:

        print(
            "CONFIG_OPERATION_FAILED=" + str(error),
            file=sys.stderr,
        )

        return 1

    except Exception as error:

        # No mostrar contenidos ni credenciales.

        print(
            "CONFIG_OPERATION_FAILED="
            + type(error).__name__,
            file=sys.stderr,
        )

        return 1


if __name__ == "__main__":

    raise SystemExit(main())
