"""Check the fixed root password policy without root or disk images."""
import importlib.util
import shutil
import sys
from pathlib import Path
import unittest

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "scripts"))
spec = importlib.util.spec_from_file_location(
    "adapt_debian_rootfs", PROJECT / "scripts/adapt_debian_rootfs.py")
adapt = importlib.util.module_from_spec(spec)
spec.loader.exec_module(adapt)


class RootPasswordTests(unittest.TestCase):
    def test_profile_password_is_fixed(self):
        self.assertEqual(adapt.fixed_root_password(), "debian")

    @unittest.skipUnless(shutil.which("openssl"), "openssl is not installed")
    def test_hash_is_reproducible_sha512(self):
        first = adapt.root_password_hash("debian")
        self.assertTrue(first.startswith("$6$"))
        self.assertEqual(first, adapt.root_password_hash("debian"))
        self.assertNotIn("debian", first)


if __name__ == "__main__":
    unittest.main()
