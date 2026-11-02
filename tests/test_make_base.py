"""Check base-image configuration without requiring root or network access."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

PROJECT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("make_base", PROJECT / "scripts/make_base.py")
base = importlib.util.module_from_spec(spec)
spec.loader.exec_module(base)


class BaseConfigurationTests(unittest.TestCase):
    def test_profile_targets_bookworm_arm64(self):
        config = base.load_config(PROJECT / "configs/base/bookworm.json")
        self.assertEqual(config["suite"], "bookworm")
        self.assertEqual(config["architecture"], "arm64")
        self.assertIn("main", config["components"])
        self.assertIn("kmod", config["packages"])
        self.assertEqual(len(config["packages"]), len(set(config["packages"])))
        self.assertEqual(config["locale"], "C.UTF-8")

    def test_profile_password_is_available_but_redacted(self):
        config = base.load_config(PROJECT / "configs/base/bookworm.json")
        self.assertTrue(config.get("root_password"))
        public = base.public_config(config)
        self.assertNotIn("root_password", public)
        self.assertIn("root_password", config)

    def test_boot_and_ssh_configuration(self):
        config = base.load_config(PROJECT / "configs/base/bookworm.json")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            base.configure(root, config)
            self.assertEqual((root / "etc/hostname").read_text().strip(), "hi3798mv200")
            ssh = (root / "etc/ssh/sshd_config").read_text()
            self.assertIn("PermitRootLogin yes\n", ssh)
            self.assertIn("PermitEmptyPasswords no\n", ssh)
            keygen = (root / "etc/systemd/system/histb-ssh-keygen.service").read_text()
            self.assertIn("Before=ssh.service", keygen)
            self.assertTrue((root / "etc/systemd/system/multi-user.target.wants/ssh.service").is_symlink())
            self.assertIn("iface eth0 inet dhcp", (root / "etc/network/interfaces.d/eth0").read_text())
            self.assertNotIn("/dev/mmcblk", (root / "etc/fstab").read_text())
            self.assertIn("bookworm-security", (root / "etc/apt/sources.list").read_text())

    def test_rejects_invalid_profile_before_bootstrap(self):
        config = base.load_config(PROJECT / "configs/base/bookworm.json")
        for key, value in (("hostname", "test\nroot"), ("timezone", "../../etc/passwd"),
                           ("mirror", "http://example.test/\ninjected"),
                           ("packages", ["openssh-server;bad"]), ("architecture", "armhf"),
                           ("root_password", "bad\nvalue")):
            with self.subTest(key=key), tempfile.TemporaryDirectory() as temporary:
                path = Path(temporary) / "profile.json"
                path.write_text(json.dumps(dict(config, **{key: value})))
                with self.assertRaises(ValueError):
                    base.load_config(path)


if __name__ == "__main__":
    unittest.main()
