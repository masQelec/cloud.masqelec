import os
import tempfile
import unittest

from pathlib import Path

import rclone_config as tool


class RcloneConfigTests(unittest.TestCase):

    def setUp(self):

        temporary = tempfile.TemporaryDirectory()

        self.addCleanup(temporary.cleanup)

        self.root = Path(temporary.name)

        self.source = self.root / "sample.conf"
        self.encrypted = self.root / "sample.enc"
        self.decoded = self.root / "decoded.conf"

        self.sample = (
            b"[test]\r\n"
            b"type = local\r\n"
            b"# configuracion ficticia\r\n"
        )

        self.source.write_bytes(self.sample)
        self.source.chmod(0o600)

        self.key = bytes(range(32))

    def encrypt(self):

        return tool.encrypt_config(
            self.source,
            self.encrypted,
            self.key,
        )

    def test_roundtrip(self):

        self.encrypt()

        tool.decrypt_config(
            self.encrypted,
            self.decoded,
            self.key,
        )

        self.assertEqual(
            self.decoded.read_bytes(),
            self.sample,
        )

    def test_binary_content_preserved(self):

        self.source.write_bytes(
            bytes(range(256))
        )

        self.encrypt()

        tool.decrypt_config(
            self.encrypted,
            self.decoded,
            self.key,
        )

        self.assertEqual(
            self.decoded.read_bytes(),
            bytes(range(256)),
        )

    def test_existing_addon_decoder(self):

        self.encrypt()

        self.assertEqual(
            tool.crypto.decrypt_v2(
                self.encrypted.read_bytes(),
                self.key,
            ),
            self.sample,
        )

    def test_existing_addon_encoder(self):

        raw = tool.crypto.encrypt_v2(
            self.sample,
            self.key,
        )

        self.encrypted.write_text(
            raw,
            encoding="ascii",
        )

        self.encrypted.chmod(0o600)

        tool.decrypt_config(
            self.encrypted,
            self.decoded,
            self.key,
        )

        self.assertEqual(
            self.decoded.read_bytes(),
            self.sample,
        )

    def test_wrong_key(self):

        self.encrypt()

        with self.assertRaisesRegex(
            tool.ConfigToolError,
            "MQC2_AUTHENTICATION_FAILED",
        ):

            tool.decrypt_config(
                self.encrypted,
                self.decoded,
                bytes(reversed(self.key)),
            )

        self.assertFalse(self.decoded.exists())

    def test_tampered_config(self):

        self.encrypt()

        raw = bytearray(
            self.encrypted.read_bytes()
        )

        index = len(raw) // 2

        raw[index] = (
            ord("A")
            if raw[index] != ord("A")
            else ord("B")
        )

        self.encrypted.write_bytes(raw)

        with self.assertRaises(
            tool.ConfigToolError
        ):

            tool.verify_config(
                self.encrypted,
                self.key,
            )

    def test_verify(self):

        self.encrypt()

        self.assertEqual(
            tool.verify_config(
                self.encrypted,
                self.key,
            ),
            "MQC2_AUTHENTICATION=PASS",
        )

    def test_output_permissions(self):

        previous = os.umask(0)

        try:

            self.encrypt()

            tool.decrypt_config(
                self.encrypted,
                self.decoded,
                self.key,
            )

            for path in (
                self.encrypted,
                self.decoded,
            ):

                self.assertEqual(
                    path.stat().st_mode & 0o777,
                    0o600,
                )

        finally:

            os.umask(previous)

    def test_no_overwrite(self):

        self.encrypted.write_bytes(b"preserve")

        with self.assertRaises(FileExistsError):

            self.encrypt()

        self.assertEqual(
            self.encrypted.read_bytes(),
            b"preserve",
        )

    def test_binary_key(self):

        path = self.root / "key"

        path.write_bytes(self.key)
        path.chmod(0o600)

        self.assertEqual(
            tool.read_key(
                path,
                key_format="binary",
            ),
            self.key,
        )

    def test_hex_key(self):

        path = self.root / "key"

        path.write_text(
            self.key.hex() + "\n"
        )

        path.chmod(0o600)

        self.assertEqual(
            tool.read_key(path),
            self.key,
        )

    def test_invalid_key_lengths(self):

        for size in (0, 16, 31, 33, 64):

            with self.assertRaises(
                tool.ConfigToolError
            ):

                tool.validate_key(bytes(size))

    def test_string_key_rejected(self):

        with self.assertRaises(
            tool.ConfigToolError
        ):

            tool.validate_key("a" * 32)

    def test_invalid_hex_key(self):

        for text in (
            "abc",
            "x" * 64,
            "a" * 63,
            "a" * 65,
        ):

            with self.assertRaises(
                tool.ConfigToolError
            ):

                tool.decode_hex_key(text)

    def test_unsafe_key_permissions(self):

        path = self.root / "key"

        path.write_bytes(self.key)
        path.chmod(0o644)

        with self.assertRaises(
            tool.ConfigToolError
        ):

            tool.read_key(
                path,
                key_format="binary",
            )

    def test_key_inside_git(self):

        repository = self.root / "repo"
        repository.mkdir()

        (repository / ".git").mkdir()

        key = repository / "key"

        key.write_bytes(self.key)
        key.chmod(0o600)

        with self.assertRaises(
            tool.ConfigToolError
        ):

            tool.read_key(
                key,
                key_format="binary",
            )

    def test_plaintext_inside_git(self):

        self.encrypt()

        repository = self.root / "repo"
        repository.mkdir()

        (repository / ".git").mkdir()

        output = repository / "rclone.conf"

        with self.assertRaises(
            tool.ConfigToolError
        ):

            tool.decrypt_config(
                self.encrypted,
                output,
                self.key,
            )

        self.assertFalse(output.exists())

    def test_symlink_input(self):

        link = self.root / "linked.conf"

        link.symlink_to(self.source)

        with self.assertRaises(
            tool.ConfigToolError
        ):

            tool.encrypt_config(
                link,
                self.encrypted,
                self.key,
            )

    def test_unsafe_plaintext_permissions(self):

        self.source.chmod(0o644)

        with self.assertRaises(
            tool.ConfigToolError
        ):

            self.encrypt()

    def test_random_nonce(self):

        self.encrypt()

        second = self.root / "second.enc"

        tool.encrypt_config(
            self.source,
            second,
            self.key,
        )

        self.assertNotEqual(
            self.encrypted.read_bytes(),
            second.read_bytes(),
        )

    def test_double_encryption(self):

        self.encrypt()

        with self.assertRaises(
            tool.ConfigToolError
        ):

            tool.encrypt_config(
                self.encrypted,
                self.root / "double.enc",
                self.key,
            )

    def test_legacy_format_rejected(self):

        self.encrypted.write_bytes(
            b"legacy-format"
        )

        self.encrypted.chmod(0o600)

        with self.assertRaises(
            tool.ConfigToolError
        ):

            tool.verify_config(
                self.encrypted,
                self.key,
            )


if __name__ == "__main__":

    unittest.main()
