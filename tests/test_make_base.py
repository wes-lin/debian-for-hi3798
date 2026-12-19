"""Check base-image configuration without requiring root or network access."""
import importlib.util
import argparse
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import shutil
import subprocess

PROJECT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("make_base", PROJECT / "scripts/make_base.py")
base = importlib.util.module_from_spec(spec)
spec.loader.exec_module(base)


class BaseConfigurationTests(unittest.TestCase):
    def test_new_artifact_parents_are_owned_by_caller_without_changing_existing_dirs(self):
        with tempfile.TemporaryDirectory() as temporary:
            existing = Path(temporary)
            output = existing / 'artifacts/debian-base'
            owner = (base.os.getuid(), base.os.getgid())
            with patch.object(base.os, 'chown', wraps=base.os.chown) as chown:
                base.prepare_output_parent(output, owner)
                self.assertEqual([call.args[0] for call in chown.call_args_list],
                                 [existing / 'artifacts', output])
                self.assertEqual((output.stat().st_uid, output.stat().st_gid), owner)
                chown.reset_mock()
                base.prepare_output_parent(output, owner)
                chown.assert_not_called()

    def test_extending_base_mounts_parent_readonly_and_installs_extra_packages(self):
        """Exercise the extension path without root, mounts, APT or target execution."""
        with tempfile.TemporaryDirectory() as temporary:
            work = Path(temporary)
            parent = work / 'parent.img'
            parent.write_bytes(b'unchanged parent')
            config_path = PROJECT / 'configs/base/bookworm.json'
            config = base.load_config(config_path)
            args = argparse.Namespace(base=parent, output=work / 'extended.img', work_root=work,
                                      config=config_path, root_password_file=None, size_mib=1,
                                      keyring=work / 'keyring')
            commands = []
            def fake_run(*command, **kwargs):
                commands.append(tuple(map(str, command)))
                if command[0] == 'mount' and 'loop,ro,noload' in command:
                    source = Path(command[-1])
                    for name in ('var/lib/apt/lists', 'var/log', 'etc/ssh'):
                        (source / name).mkdir(parents=True, exist_ok=True)
                if command[0] == 'cp':
                    shutil.copytree(command[-2], command[-1], dirs_exist_ok=True)
                return subprocess.CompletedProcess(command, 0, stdout='systemd\t252\n')
            with patch.object(base.os, 'geteuid', return_value=0), patch.object(base, 'run', side_effect=fake_run):
                base.build(args, config, foreign=False)
            self.assertFalse(any('debootstrap' in ' '.join(command) for command in commands))
            self.assertTrue(any(command[:3] == ('mount', '-o', 'loop,ro,noload') for command in commands))
            install = next(command for command in commands if 'install' in command)
            self.assertIn('openssh-server', install)
            self.assertEqual(parent.read_bytes(), b'unchanged parent')
            metadata = json.loads(args.output.with_suffix('.json').read_text())
            self.assertEqual(metadata['parent_sha256'], base.digest(parent))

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
            interfaces = (root / "etc/network/interfaces.d/eth0").read_text()
            self.assertIn("allow-hotplug eth0", interfaces)
            self.assertIn("iface eth0 inet dhcp", interfaces)
            self.assertIn("source-directory /etc/network/interfaces.d",
                          (root / "etc/network/interfaces").read_text())
            link = (root / "etc/systemd/network/10-histb-eth0.link").read_text()
            self.assertIn("OriginalName=eth0", link)
            self.assertIn("Name=eth0", link)
            self.assertNotIn("/dev/mmcblk", (root / "etc/fstab").read_text())
            self.assertIn("bookworm-security", (root / "etc/apt/sources.list").read_text())

    def test_static_rootfs_files_match_overlay(self):
        """The base image must use the same files the adapter injects."""
        config = base.load_config(PROJECT / "configs/base/bookworm.json")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            base.configure(root, config)
            for name in base.STATIC_ROOTFS_FILES:
                with self.subTest(name=name):
                    expected = (PROJECT / "rootfs" / name.lstrip("/")).read_text()
                    self.assertEqual((root / name.lstrip("/")).read_text(), expected)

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
