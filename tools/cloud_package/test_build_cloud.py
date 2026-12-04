import json
import unittest

from build_cloud import (
    INVENTORY,
    PackageError,
    validate_inventory,
    RUNNERS,
)


class CloudPackageTests(unittest.TestCase):

    def setUp(self):

        self.items = json.loads(
            INVENTORY.read_text()
        )

    def test_runtime_inventory(self):

        self.assertEqual(
            len(validate_inventory(self.items)),
            len(self.items),
        )

    def test_each_runner_required(self):

        for runner in RUNNERS:

            with self.subTest(runner=runner):

                with self.assertRaises(PackageError):

                    validate_inventory([
                        item for item in self.items
                        if item != runner
                    ])

    def test_standalone_role_required(self):

        with self.assertRaises(PackageError):

            validate_inventory([
                item for item in self.items
                if item != (
                    "lib/rclone_two_mount_standalone_role.py"
                )
            ])

    def test_public_key_required(self):

        with self.assertRaises(PackageError):

            validate_inventory([
                item for item in self.items
                if item != "resources/firmware/public.pem"
            ])

    def test_duplicate_rejected(self):

        with self.assertRaises(PackageError):

            validate_inventory(
                self.items + [self.items[0]]
            )

    def test_development_tool_rejected(self):

        with self.assertRaises(PackageError):

            validate_inventory(
                self.items + ["tools/development_lab.py"]
            )

    def test_path_escape_rejected(self):

        with self.assertRaises(PackageError):

            validate_inventory(
                self.items + ["../outside.py"]
            )

    def test_tests_excluded(self):

        with self.assertRaises(PackageError):

            validate_inventory(
                self.items + ["tests/test_example.py"]
            )


if __name__ == "__main__":
    unittest.main()
