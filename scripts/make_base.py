#!/usr/bin/env python3
"""Create a Debian 12 ARM64 base image directly from signed Debian packages."""

import argparse
from datetime import datetime, timezone
import getpass
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile

PROJECT = Path(__file__).resolve().parents[1]

# Board-level network files shared with the adapter's static rootfs overlay.
# They are copied from rootfs/ instead of being embedded here, so the base
# image and the adapted image are generated from a single source.
STATIC_ROOTFS_FILES = (
    "/etc/network/interfaces",
    "/etc/network/interfaces.d/eth0",
    "/etc/systemd/network/10-histb-eth0.link",
)


def digest(path):
    result = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            result.update(block)
    return result.hexdigest()


def run(*args, **kwargs):
    return subprocess.run([str(arg) for arg in args], check=True, **kwargs)


def prepare_output_parent(path, owner):
    """New artifact directories belong to the sudo caller, never the chroot."""
    missing = []
    cursor = path
    while not cursor.exists():
        missing.append(cursor)
        cursor = cursor.parent
    for directory in reversed(missing):
        try:
            directory.mkdir()
        except FileExistsError:
            continue
        os.chown(directory, *owner)


def public_config(config):
    """Return the profile without credentials for plans and metadata."""
    return {key: value for key, value in config.items() if key != "root_password"}


def load_config(path):
    config = json.loads(path.read_text())
    if config.get("suite") != "bookworm" or config.get("architecture") != "arm64":
        raise ValueError("this profile reproduces Debian bookworm/arm64 for the SDK 6.12 kernel")
    hostname = config["hostname"]
    if not re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?", hostname):
        raise ValueError("invalid hostname")
    for key in ("mirror", "security_mirror"):
        if not re.fullmatch(r"https?://[^\s]+", config[key]):
            raise ValueError("invalid archive URL: " + key)
    components = config.get("components", ["main"])
    if (not components or
            not all(re.fullmatch(r"[a-z][a-z0-9-]*", name) for name in components)):
        raise ValueError("invalid package components")
    if not re.fullmatch(r"[a-zA-Z0-9_./+-]+", config["timezone"]) or ".." in config["timezone"]:
        raise ValueError("invalid timezone")
    if not re.fullmatch(r"[a-zA-Z0-9_.@-]+", config["locale"]):
        raise ValueError("invalid locale")
    if not config["packages"] or not all(re.fullmatch(r"[a-z0-9][a-z0-9+.-]*", name) for name in config["packages"]):
        raise ValueError("invalid package list")
    if config["locale"] != "C.UTF-8" and "locales" not in config["packages"]:
        raise ValueError("custom locale requires the locales package")
    password = config.get("root_password")
    if password is not None and (not isinstance(password, str) or not password
                                 or any(ord(char) < 32 or ord(char) == 127 for char in password)):
        raise ValueError("root_password must be a nonempty single line")
    return config


def prerequisites(keyring):
    commands = ["debootstrap", "chroot", "mount", "umount", "mkfs.ext4", "e2fsck"]
    foreign = platform.machine() not in ("aarch64", "arm64")
    if foreign:
        commands.append("qemu-aarch64-static")
    errors = ["missing command: " + name for name in commands if not shutil.which(name)]
    if not keyring.is_file():
        errors.append("missing Debian archive keyring: " + str(keyring))
    if foreign:
        registration = Path("/proc/sys/fs/binfmt_misc/qemu-aarch64")
        if not registration.is_file() or not registration.read_text().startswith("enabled"):
            errors.append("ARM64 binfmt is disabled; run sudo update-binfmts --enable qemu-aarch64")
    return errors, foreign


def bootstrap_command(config, keyring):
    return ["debootstrap", "--arch=arm64", "--variant=minbase", "--components=" + ",".join(config.get("components", ["main"])),
            "--keyring=" + str(keyring), "--include=" + ",".join(config["packages"])]


def write(root, name, value, mode=0o644):
    path = root / name.lstrip("/")
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        path.unlink()
    path.write_text(value, encoding="utf-8")
    path.chmod(mode)


def link(root, name, target):
    path = root / name.lstrip("/")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    path.symlink_to(target)


def configure(root, config):
    hostname = config["hostname"]
    write(root, "/etc/hostname", hostname + "\n")
    write(root, "/etc/hosts", f"127.0.0.1 localhost\n127.0.1.1 {hostname}\n::1 localhost ip6-localhost ip6-loopback\n")
    components = " ".join(config.get("components", ["main"]))
    write(root, "/etc/apt/sources.list",
          f"deb {config['mirror']} {config['suite']} {components}\n"
          f"deb {config['security_mirror']} {config['suite']}-security {components}\n")
    write(root, "/etc/apt/apt.conf.d/99archive", 'Acquire::Check-Valid-Until "false";\n')
    for name in STATIC_ROOTFS_FILES:
        source = PROJECT / "rootfs" / name.lstrip("/")
        if not source.is_file():
            raise ValueError("missing static rootfs file: " + str(source))
        write(root, name, source.read_text(encoding="utf-8"))
    write(root, "/etc/fstab", "# Root entry is installed by the Hi3798MV200 image adapter.\n")
    write(root, "/etc/ssh/sshd_config", """Port 22
Protocol 2
PermitRootLogin yes
PasswordAuthentication yes
PermitEmptyPasswords no
ChallengeResponseAuthentication no
UsePAM yes
PrintMotd no
AcceptEnv LANG LC_*
Subsystem sftp /usr/lib/openssh/sftp-server
""")
    write(root, "/etc/systemd/system/histb-ssh-keygen.service", """[Unit]
Description=Generate device SSH host keys
Before=ssh.service
ConditionPathExists=!/etc/ssh/ssh_host_rsa_key

[Service]
Type=oneshot
ExecStart=/usr/bin/ssh-keygen -A
RemainAfterExit=yes

[Install]
WantedBy=multi-user.target
""")
    for service, target in (("ssh.service", "/lib/systemd/system/ssh.service"),
                            ("histb-ssh-keygen.service", "../histb-ssh-keygen.service")):
        link(root, "/etc/systemd/system/multi-user.target.wants/" + service, target)
    link(root, "/etc/systemd/system/getty.target.wants/serial-getty@ttyAMA0.service",
         "/lib/systemd/system/serial-getty@.service")
    if "locales" in config["packages"]:
        write(root, "/etc/locale.gen", config["locale"] + " UTF-8\n")
    write(root, "/etc/default/locale", "LANG=" + config["locale"] + "\n")
    write(root, "/etc/timezone", config["timezone"] + "\n")
    for relative in ("etc/banner.txt", "etc/update-motd.d/60-welcome",
                     "usr/local/sbin/histb-welcome-info",
                     "usr/local/sbin/hisilicon-temperature"):
        source = PROJECT / "rootfs" / relative
        write(root, relative, source.read_text(), 0o644 if relative.endswith("banner.txt") else 0o755)


def build(args, config, foreign):
    if os.geteuid() != 0:
        raise RuntimeError("base creation needs root for chroot and filesystem ownership; run sudo bash make-base.sh")
    if args.root_password_file:
        password = args.root_password_file.read_text().removesuffix("\n")
    elif config.get("root_password"):
        password = config["root_password"]
    elif sys.stdin.isatty():
        password = getpass.getpass("New root password: ")
        if password != getpass.getpass("Repeat root password: "):
            raise ValueError("passwords do not match")
    else:
        raise ValueError("use --root-password-file for a noninteractive build")
    if not password or any(char in password for char in "\r\n\0"):
        raise ValueError("root password must be a nonempty single line")
    owner = (int(os.environ.get("SUDO_UID", os.getuid())),
             int(os.environ.get("SUDO_GID", os.getgid())))
    prepare_output_parent(args.output.parent, owner)
    work = args.work_root / "build/debian-base"
    work.mkdir(parents=True, exist_ok=True)
    workspace = Path(tempfile.mkdtemp(prefix="bootstrap-", dir=work))
    root = workspace / "rootfs"
    mounts = []
    succeeded = False

    def attached(mountpoint):
        """Report whether mountpoint is a mount point, including bind mounts."""
        target = str(mountpoint)
        with open("/proc/self/mountinfo", encoding="utf-8") as table:
            return any(line.split()[4] == target for line in table if len(line.split()) > 4)

    def attach_mounts():
        """Mount /proc and /dev unless they are already attached."""
        for directory in ("proc", "dev"):
            mountpoint = root / directory
            mountpoint.mkdir(exist_ok=True)
            if attached(mountpoint):
                continue
            if directory == "proc":
                run("mount", "-t", "proc", "proc", mountpoint)
            else:
                run("mount", "--bind", "/dev", mountpoint)
            mounts.append(mountpoint)

    def detach_mounts():
        """Unmount tracked mount points; report the ones that stay attached."""
        failed, remaining = [], []
        while mounts:
            mountpoint = mounts.pop()
            if not attached(mountpoint):
                continue
            if subprocess.run(["umount", str(mountpoint)]).returncode:
                failed.append(str(mountpoint))
                remaining.append(mountpoint)
        mounts.extend(remaining)
        return failed

    try:
        root.mkdir()
        if args.base:
            # Extend the already adapted Debian system; never modify its image.
            # A read-only loop mount preserves ownership, modes, and symlinks.
            source_root = workspace / "base"
            source_root.mkdir()
            run("mount", "-o", "loop,ro,noload", args.base, source_root)
            mounts.append(source_root)
            run("cp", "-a", str(source_root) + "/.", root)
            failed_mounts = detach_mounts()
            if failed_mounts:
                raise RuntimeError("could not unmount base: " + ", ".join(failed_mounts))
        # Prevent maintainer scripts from starting host-visible services.
        write(root, "/usr/sbin/policy-rc.d", "#!/bin/sh\nexit 101\n", 0o755)
        if not args.base:
            command = bootstrap_command(config, args.keyring)
            if foreign:
                command.append("--foreign")
            run(*command, config["suite"], root, config["mirror"])
        if foreign:
            shutil.copy2(shutil.which("qemu-aarch64-static"), root / "usr/bin/qemu-aarch64-static")
        attach_mounts()
        if foreign and not args.base:
            run("chroot", root, "/debootstrap/debootstrap", "--second-stage")
        # debootstrap releases the chroot's /proc and /dev when its second stage
        # finishes, so re-attach them before the remaining chroot work.
        attach_mounts()
        shutil.copyfile("/etc/resolv.conf", root / "etc/resolv.conf")
        configure(root, config)
        environment = os.environ.copy()
        environment.update(DEBIAN_FRONTEND="noninteractive", LC_ALL="C")
        run("chroot", root, "/usr/sbin/chpasswd", input="root:" + password + "\n", text=True, env=environment)
        password = None
        if "locales" in config["packages"]:
            run("chroot", root, "/usr/sbin/locale-gen", env=environment)
        run("chroot", root, "/bin/ln", "-sf", "/usr/share/zoneinfo/" + config["timezone"], "/etc/localtime")
        run("chroot", root, "/usr/bin/apt-get", "update", env=environment)
        if args.base:
            run("chroot", root, "/usr/bin/apt-get", "-y", "--no-install-recommends",
                "-o", "Dpkg::Options::=--force-confold", "install", *config["packages"], env=environment)
        # Install security archive updates without importing a distribution kernel.
        run("chroot", root, "/usr/bin/apt-get", "-y", "--no-install-recommends",
            "-o", "Dpkg::Options::=--force-confold", "upgrade", env=environment)
        (root / "run/sshd").mkdir(parents=True, exist_ok=True)
        run("chroot", root, "/usr/bin/ssh-keygen", "-A", env=environment)
        run("chroot", root, "/usr/sbin/sshd", "-t", env=environment)
        packages = run("chroot", root, "/usr/bin/dpkg-query", "-W", "-f=${binary:Package}\t${Version}\n",
                       capture_output=True, text=True).stdout
        run("chroot", root, "/usr/bin/apt-get", "clean", env=environment)
        failed_mounts = detach_mounts()
        if failed_mounts:
            raise RuntimeError("chroot mount points are still attached: " + ", ".join(failed_mounts))
        for name in ("usr/sbin/policy-rc.d", "usr/bin/qemu-aarch64-static", "var/lib/systemd/random-seed"):
            (root / name).unlink(missing_ok=True)
        for key in (root / "etc/ssh").glob("ssh_host_*"):
            key.unlink()
        shutil.rmtree(root / "var/lib/apt/lists")
        (root / "var/lib/apt/lists").mkdir()
        for log in (root / "var/log").rglob("*"):
            if log.is_file() and not log.is_symlink():
                with log.open("wb"):
                    pass
        write(root, "/etc/machine-id", "")
        link(root, "/var/lib/dbus/machine-id", "/etc/machine-id")
        write(root, "/etc/resolv.conf", "# Populated by DHCP on the device.\n")
        image = workspace / f"{config['suite']}-arm64.img"
        with image.open("wb") as target:
            target.truncate(args.size_mib * 1024 * 1024)
        run("mkfs.ext4", "-F", "-b", "4096", "-I", "256", "-m", "1",
            "-O", "^64bit,^metadata_csum", "-L", "SYSTEM", "-d", root, image)
        run("e2fsck", "-f", "-n", image)
        metadata = {"created_utc": datetime.now(timezone.utc).isoformat(), "profile": public_config(config),
                    "sha256": digest(image), "size_mib": args.size_mib,
                    "config_sha256": digest(args.config), "script_sha256": digest(Path(__file__))}
        if args.base:
            metadata["parent_sha256"] = digest(args.base)
        image.chmod(0o644)
        image.replace(args.output)
        args.output.with_suffix(".json").write_text(json.dumps(metadata, indent=2) + "\n")
        args.output.with_suffix(".packages.txt").write_text(packages)
        args.output.with_suffix(".sha256").write_text(metadata["sha256"] + "  " + args.output.name + "\n")
        for artifact in (args.output, *(args.output.with_suffix(suffix)
                                       for suffix in (".json", ".packages.txt", ".sha256"))):
            os.chown(artifact, *owner)
        succeeded = True
        print("Base image:", args.output)
        print("SHA256:", metadata["sha256"])
    finally:
        failed_mounts = detach_mounts()
        if failed_mounts:
            print("Unmount manually before removing workspace: " + ", ".join(failed_mounts), file=sys.stderr)
        if succeeded and not failed_mounts:
            shutil.rmtree(workspace)
        else:
            print("Build workspace retained:", workspace, file=sys.stderr)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=PROJECT / "configs/base/bookworm.json")
    parser.add_argument("--work-root", type=Path, default=Path(os.environ.get("HISTB_WORK_ROOT", PROJECT.parent)))
    parser.add_argument("--output", type=Path)
    parser.add_argument("--base", type=Path, help="extend an existing raw Debian ext4 image instead of bootstrapping again")
    parser.add_argument("--replace", action="store_true", help="publish over an existing image only after a successful build")
    parser.add_argument("--keyring", type=Path, default=Path("/usr/share/keyrings/debian-archive-keyring.gpg"))
    parser.add_argument("--root-password-file", type=Path, help="single-line password file; never included in output metadata")
    parser.add_argument("--size-mib", type=int, default=500)
    parser.add_argument("--check", action="store_true", help="check host tools and profile without creating files")
    parser.add_argument("--check-archive", action="store_true", help="verify archive signatures and resolve ARM64 packages without root")
    parser.add_argument("--plan", action="store_true", help="show profile and output without requiring host tools")
    args = parser.parse_args()
    try:
        args.work_root = args.work_root.resolve()
        args.config = args.config.resolve()
        config = load_config(args.config)
        args.output = (args.output or args.work_root / "artifacts/debian-base" /
                       f"{config['suite']}-arm64.img").resolve()
        if args.base:
            args.base = args.base.resolve()
            if not args.base.is_file() or args.base == args.output:
                raise ValueError("--base must be an existing image distinct from --output")
        if args.size_mib < 500:
            raise ValueError("use at least 500 MiB")
        if args.plan:
            print(json.dumps({"profile": public_config(config), "output": str(args.output),
                              "base": str(args.base) if args.base else None, "size_mib": args.size_mib}, indent=2))
            return
        errors, foreign = prerequisites(args.keyring)
        if errors:
            raise RuntimeError("\n".join(errors))
        if args.check:
            print("Host prerequisites and bookworm/arm64 profile: OK")
            return
        if args.check_archive:
            with tempfile.TemporaryDirectory(prefix="debian-archive-check-") as temporary:
                result = run(*bootstrap_command(config, args.keyring), "--print-debs", config["suite"],
                             Path(temporary) / "target", config["mirror"], capture_output=True, text=True)
                print(result.stderr, end="")
                print("Archive signatures and ARM64 package resolution: OK")
                print(result.stdout)
            return
        if args.output.exists() and not args.replace:
            raise RuntimeError("output already exists; select a new --output: " + str(args.output))
        build(args, config, foreign)
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as error:
        if isinstance(error, subprocess.CalledProcessError) and error.stderr:
            print(error.stderr, file=sys.stderr)
        parser.exit(1, f"error: {error}\n")


if __name__ == "__main__":
    main()
