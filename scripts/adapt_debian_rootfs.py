#!/usr/bin/env python3
"""Adapt an extracted Debian system and its ext4 image without root/mount/chroot.

The original image supplies filesystem ownership, symlinks and package metadata;
only the generated overlay is injected with debugfs. The extracted directory is
also updated so the adaptation can be reviewed there.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import struct
import subprocess
import tempfile
from slim_debian_data import plan as slim_plan, apply_tree as slim_tree, zero_free_blocks


PROJECT = Path(__file__).resolve().parents[1]
SDK = Path(os.environ.get("HISTB_SDK_ROOT", PROJECT.parent / "HiSTBLinuxV100R005C00SPC060-6.12")).resolve()
WORK_ROOT = Path(os.environ.get("HISTB_WORK_ROOT", PROJECT.parent)).resolve()
BOARD = SDK / "out/hi3798mv200/hi3798mv2dmo"
KERNEL = BOARD / "obj64/source/kernel/linux-4.4.y"
SNAP612 = Path(os.environ.get("HISTB_612_OUT", SDK / "out/hi3798mv200_6.12")).resolve()
PLATFORM = Path(os.environ.get("HISTB_PLATFORM_WORK", SNAP612 / "platform")).resolve()
TEMPLATES = PROJECT
DEFAULT_KERNEL_PROFILE = "6.12"


def run(*args, **kwargs):
    return subprocess.run([str(arg) for arg in args], check=True, **kwargs)


def digest(path):
    result = hashlib.sha256()
    with path.open("rb") as source:
        for data in iter(lambda: source.read(1024 * 1024), b""):
            result.update(data)
    return result.hexdigest()


def filesystem_used_bytes(image):
    """Bytes actually in use inside a raw ext4 image (no mount required)."""
    with image.open("rb") as source:
        source.seek(1024)
        superblock = source.read(1024)
    if len(superblock) < 1024 or struct.unpack_from("<H", superblock, 56)[0] != 0xEF53:
        raise SystemExit("Base image is not a raw ext4 filesystem: " + str(image))
    block = 1024 << struct.unpack_from("<I", superblock, 24)[0]
    blocks = struct.unpack_from("<I", superblock, 4)[0]
    free = struct.unpack_from("<I", superblock, 12)[0]
    if block <= 0 or blocks <= 0 or free > blocks:
        raise SystemExit("Unreadable ext4 geometry in base image: " + str(image))
    return (blocks - free) * block


def overlay_bytes(overlay):
    """Total size of the files this adaptation will add to the image.

    Regular files only: a merged-/usr base makes ``overlay/lib`` a symlink to
    ``overlay/usr/lib``, and following it would count every library twice.
    """
    total = 0
    for path in overlay.rglob("*"):
        if path.is_symlink() or not path.is_file():
            continue
        total += path.stat().st_size
    return total


def estimate_size_mib(image, overlay, minimum=512):
    """Derive the root filesystem size from real content instead of a constant.

    The base image's used blocks plus every overlay file are the payload; ext4
    metadata (inode tables, journal, backup superblocks) and first-boot headroom
    are covered by a 12% + 48 MiB allowance, rounded up to 16 MiB so the size
    tracks content instead of jumping a whole 64 MiB step.  ``minimum`` keeps
    small Debian images from regressing.

    The allowance also absorbs the documentation/locale data that ``--slim``
    deletes after this point, so the published filesystem stays honest even
    though the estimate is taken before the deletion.  First boot grows the
    filesystem to the whole partition (``histb-resize-root``), so this only has
    to cover the window between flashing and that resize.
    """
    needed = filesystem_used_bytes(image) + overlay_bytes(overlay)
    step = 16 * 1024 * 1024
    reserve = 48 * 1024 * 1024
    padded = needed + needed * 12 // 100 + reserve
    return max(minimum, (padded + step - 1) // step * 16)


def kernel_profile(name):
    """Select the SDK kernel build, module snapshot and flash artifacts.

    6.12 defaults to the SDK's complete platform (GPU, media and USB Wi-Fi).
    Overrides must provide the same complete layout and matching release.
    The 4.4 profile is retained for legacy images.
    """
    if name == "6.12":
        kernel_build = Path(os.environ.get("HISTB_612_KERNEL", PLATFORM / "bookworm/media-probe/kernel")).resolve()
        modules = Path(os.environ.get("HISTB_612_MODULES", PLATFORM / "bookworm/kernel-candidate/modules")).resolve()
        images = Path(os.environ.get("HISTB_612_IMAGES", PLATFORM / "bookworm/kernel-candidate")).resolve()
        for label, path in (("kernel build", kernel_build), ("module snapshot", modules),
                            ("flash artifacts", images)):
            if not path.is_dir():
                raise SystemExit("6.12 " + label + " is missing: " + str(path)
                                 + "\nSet HISTB_612_KERNEL/HISTB_612_MODULES/HISTB_612_IMAGES")
        module_files = sorted(modules.glob("*.ko"))
        config = (images / "kernel.config").read_text()
        for required in ["CONFIG_PM_DEVFREQ=y", "CONFIG_RTL8XXXU=m", "CONFIG_USB_XHCI_HI3798MV200=y"]:
            if required not in config.splitlines():
                raise SystemExit("Default GPU/Wi-Fi platform config missing: " + required)
        for required in ["mali.ko", "clk-hi3798mv200-gpu.ko", "hi3798mv200-gpu-regulator.ko"]:
            if not (images / "gpu" / required).is_file():
                raise SystemExit("GPU module missing: " + required)
        if not (images / "firmware/rtl8188fufw.bin").is_file():
            raise SystemExit("RTL8188FU firmware missing; build SDK kernel612 first")
        if digest(images / "firmware/rtl8188fufw.bin") != "e6189d6d7032b83f0ed4284629c43db66262449a866f33fd329e611239f62e1f":
            raise SystemExit("RTL8188FU firmware checksum mismatch")
        run("python3", SDK / "scripts/kernel612/build/common-profile.py", "check", "--candidate", images)
        sources = [(Path("drivers/histb612") / path.name, path) for path in module_files]
        sources += [(Path("drivers/histb-gpu") / path.name, path) for path in sorted((images / "gpu").glob("*.ko"))]
        sources += [(path.relative_to(images / "in-tree"), path) for path in sorted((images / "in-tree").rglob("*.ko"))]
        if not module_files:
            raise SystemExit("6.12 module snapshot has no .ko files: " + str(modules))
        return {"name": "6.12", "kernel_build": kernel_build, "kernel_images": images,
                "module_root": "kernel", "legacy_4_4": False,
                "modules": sources}
    if name == "4.4":
        return {"name": "4.4", "kernel_build": KERNEL, "kernel_images": BOARD / "image/emmc_image",
                "module_root": "kernel", "legacy_4_4": True, "modules": None}
    raise SystemExit("Unknown kernel profile: " + name)


def quote(path):
    value = str(path)
    if "\n" in value or "\r" in value:
        raise ValueError("Newlines are not supported in debugfs paths")
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def debian_bootargs(text, kernel_profile="4.4"):
    # 6.12 attaches MMZ to the reserved-memory pool in DT, not bootargs.
    # Keep the shared board template and legacy 4.4 generation unchanged.
    if kernel_profile == "6.12":
        import re
        text = "".join(
            re.sub(r"(?<!\S)mmz=\S+[ \t]*", "", line)
            if line.startswith("bootargs") else line
            for line in text.splitlines(keepends=True)
        )
    entries = dict(line.split("=", 1) for line in text.splitlines() if "=" in line)
    for key in ("bootargs", "bootargs_emmc", "bootargs_usb", "bootargs_tf"):
        # The 4.4 board template has no bootargs_tf key; only validate the
        # entries the profile actually ships.
        if key not in entries:
            continue
        value = entries[key]
        root = {"bootargs_usb": "root=/dev/sda2", "bootargs_tf": "root=/dev/mmcblk1p2"}.get(key, "root=/dev/mmcblk0p8")
        layout = "blkdevparts=mmcblk0:1M(boot),1M(bootargs),4M(baseparam),4M(pqparam),4M(logo),32M(kernel),4M(deviceinfo),-(rootfs)"
        if root not in value.split() or layout not in value.split():
            raise ValueError("Unexpected Debian root partition layout: " + key)
    if "0x7000 0x10000" not in entries.get("bootcmd", ""):
        raise ValueError("Unexpected Debian kernel load offset")
    return text


def fixed_root_password():
    """Return the fixed root password from the base profile, if configured."""
    profile = PROJECT / "configs/base/bookworm.json"
    try:
        password = json.loads(profile.read_text()).get("root_password")
    except (OSError, ValueError):
        return None
    if password is None:
        return None
    if (not isinstance(password, str) or not password
            or any(ord(char) < 32 or ord(char) == 127 for char in password)):
        raise SystemExit("Invalid root_password in " + str(profile))
    return password


def root_password_hash(password):
    """Hash a password as SHA-512 crypt with a stable salt for reproducibility."""
    salt = hashlib.sha256(password.encode()).hexdigest()[:16]
    result = subprocess.run(["openssl", "passwd", "-6", "-salt", salt, "-stdin"],
                            check=True, capture_output=True, text=True,
                            input=password + "\n")
    value = result.stdout.strip()
    if not value.startswith("$6$"):
        raise SystemExit("openssl did not produce a SHA-512 password hash")
    return value


def apply_root_password(image, workspace, password, tree=None):
    """Rewrite /etc/shadow without mounting the image or running chroot."""
    hashed = root_password_hash(password)
    shadow = run("debugfs", "-R", "cat /etc/shadow", image,
                 capture_output=True, text=True).stdout
    lines, found = [], False
    for line in shadow.splitlines():
        fields = line.split(":")
        if fields and fields[0] == "root":
            fields[1] = hashed
            found = True
            line = ":".join(fields)
        lines.append(line)
    if not found:
        raise SystemExit("/etc/shadow has no root entry")
    content = "\n".join(lines) + "\n"
    source = workspace / "rootfs-shadow"
    source.write_text(content)
    stat_text = run("debugfs", "-R", "stat /etc/shadow", image,
                    capture_output=True, text=True).stdout
    mode = re.search(r"Mode:\s+([0-7]+)", stat_text)
    uid = re.search(r"User:\s+(\d+)", stat_text)
    gid = re.search(r"Group:\s+(\d+)", stat_text)
    permissions = (int(mode.group(1), 8) & 0o7777) if mode else 0o640
    commands = ["rm /etc/shadow",
                "write " + quote(source) + " /etc/shadow",
                "set_inode_field /etc/shadow mode 0%o" % (stat.S_IFREG | permissions),
                "set_inode_field /etc/shadow uid " + (uid.group(1) if uid else "0"),
                "set_inode_field /etc/shadow gid " + (gid.group(1) if gid else "42")]
    command_file = workspace / "debugfs-shadow.commands"
    command_file.write_text("\n".join(commands) + "\n")
    run("debugfs", "-w", "-f", command_file, image)
    if hashed not in run("debugfs", "-R", "cat /etc/shadow", image,
                         capture_output=True, text=True).stdout:
        raise SystemExit("Failed to apply the fixed root password")
    review = tree / "etc/shadow" if tree else None
    if review and review.is_file() and not review.is_symlink():
        review.write_text(content)
        review.chmod(permissions)


def pack(raw, image, block, blocks):
    runs = []
    zero = bytes(block)
    with raw.open("rb") as src:
        for index in range(blocks):
            # DONT_CARE preserves old eMMC contents. Even allocated file blocks
            # can contain zeroes, so explicitly fill them instead of skipping.
            kind = 0xCAC2 if src.read(block) == zero else 0xCAC1
            if runs and runs[-1][0] == kind:
                runs[-1][2] += 1
            else:
                runs.append([kind, index, 1])
    with raw.open("rb") as src, image.open("wb") as dst:
        dst.write(struct.pack("<IHHHHIIII", 0xED26FF3A, 1, 0, 28, 12,
                              block, blocks, len(runs), 0))
        for kind, start, count in runs:
            length = count * block if kind == 0xCAC1 else 4
            dst.write(struct.pack("<HHII", kind, 0, count, 12 + length))
            if kind == 0xCAC2:
                dst.write(struct.pack("<I", 0))
            else:
                src.seek(start * block)
                while length:
                    data = src.read(min(length, 1024 * 1024))
                    dst.write(data)
                    length -= len(data)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", type=Path, default=WORK_ROOT / "artifacts/debian-base/bookworm-arm64.img")
    parser.add_argument("--kernel-profile", choices=("6.12", "4.4"),
                        default=os.environ.get("HISTB_KERNEL_PROFILE", DEFAULT_KERNEL_PROFILE))
    parser.add_argument("--tree", type=Path, default=WORK_ROOT / "build/debian/rootfs-from-base")
    parser.add_argument("--size-mib", default="auto",
                        help="Filesystem image size in MiB, or 'auto' (default) to derive it "
                             "from the base image usage plus the injected overlay; the runtime "
                             "root partition uses the remaining eMMC")
    parser.add_argument("--output", type=Path, default=WORK_ROOT / "artifacts/images/debian")
    parser.add_argument("--raw-output", type=Path, default=WORK_ROOT / "build/debian/rootfs-adapted.img")
    parser.add_argument("--system", choices=("debian", "hisielec"), default="debian")
    parser.add_argument("--overlay", type=Path, help="system-owned files and symlinks to add before common packaging")
    parser.add_argument("--slim", action="store_true", help="Trim APT caches, unused translations and documentation")
    parser.add_argument("--with-rtl8188fu", action="store_true",
                        help="4.4: build the external RTL8188FTV driver; 6.12: require the in-tree rtl8xxxu driver")
    parser.add_argument("--root-password-file", type=Path,
                        help="single-line password for the final image; overrides the profile")
    args = parser.parse_args()
    if args.root_password_file:
        root_password = args.root_password_file.read_text().removesuffix("\n")
    else:
        root_password = fixed_root_password()
    if root_password is not None and (
            not isinstance(root_password, str) or not root_password
            or any(ord(char) < 32 or ord(char) == 127 for char in root_password)):
        raise SystemExit("Invalid root password: expected one nonempty single line")
    original, tree, output = args.image.resolve(), args.tree.resolve(), args.output.resolve()
    if not original.is_file():
        raise SystemExit("Base image is missing: " + str(original)
                         + "\nCreate it first: sudo bash " + str(PROJECT / "make-base.sh"))
    raw_output = args.raw_output.resolve()
    if not (SDK / "cfg.mak").is_file():
        raise SystemExit("SDK is missing; set HISTB_SDK_ROOT to a built Hi3798MV200 SDK")
    os.environ["HISTB_SDK_ROOT"] = str(SDK)
    os.environ["PATH"] = str(SDK / "tools/linux/utils/bin") + os.pathsep + os.environ.get("PATH", "")
    utilities = ["debugfs", "e2fsck", "resize2fs", "tune2fs", "depmod", "modinfo", "mkbootargs"]
    if root_password:
        utilities.append("openssl")
    for utility in utilities:
        if not shutil.which(utility):
            raise SystemExit("Required host tool is missing: " + utility)
    source_hash = digest(original)
    tree_receipt = tree / ".histb-source-sha256"
    if (not (tree / "lib/systemd/systemd").is_file()
            or not tree_receipt.is_file() or tree_receipt.read_text().strip() != source_hash):
        # Never reuse an extraction of another base (for example before Kodi's
        # Debian packages were installed). Keep the old review tree until the
        # replacement has actually been extracted and checked.
        tree.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="rootfs-extract-", dir=tree.parent) as temporary:
            extracted = Path(temporary) / "rootfs"
            extracted.mkdir()
            run("debugfs", "-R", "rdump / " + quote(extracted), original)
            if not (extracted / "lib/systemd/systemd").is_file():
                raise SystemExit("Could not extract the original Debian system")
            if tree.exists():
                if tree.is_symlink() or tree == Path('/') or tree in (PROJECT, SDK, WORK_ROOT):
                    raise SystemExit("Unsafe rootfs review directory: " + str(tree))
                shutil.rmtree(tree)
            extracted.rename(tree)
            tree_receipt.write_text(source_hash + "\n")
    # Debian 12 installs a merged-/usr layout: /lib, /bin and /sbin are
    # symlinks. debugfs and depmod must operate on the real directories.
    usr_merge = (tree / "lib").is_symlink() and (tree / "lib").resolve() == (tree / "usr/lib").resolve()

    def image_path(relative):
        path = Path(str(relative).lstrip("/"))
        if usr_merge and path.parts and path.parts[0] in ("lib", "bin", "sbin"):
            return Path("usr") / path
        return path

    profile = kernel_profile(args.kernel_profile)
    kernel_build = profile["kernel_build"]
    # The common package is an immutable, checksummed snapshot. The live build
    # tree may have been reconfigured since it was published.
    kernel_metadata = kernel_build if profile["legacy_4_4"] else profile["kernel_images"]
    release_file = kernel_metadata / ("include/config/kernel.release" if profile["legacy_4_4"] else "kernel-release.txt")
    kernel_config = kernel_metadata / (".config" if profile["legacy_4_4"] else "kernel.config")
    release = release_file.read_text().strip()
    if not release:
        raise SystemExit("Kernel release is empty: " + str(release_file))
    if profile["legacy_4_4"] and release != "4.4.35_hi3798mv2x":
        raise SystemExit("Unexpected 4.4 kernel release: " + release)
    if not profile["legacy_4_4"] and not release.startswith("6.12."):
        raise SystemExit("Unexpected 6.12 kernel release: " + release)
    requested_size = str(args.size_mib).strip()
    if requested_size.lower() != "auto":
        try:
            requested_size = int(requested_size)
        except ValueError:
            raise SystemExit("--size-mib expects an integer MiB value or 'auto'")
        if requested_size < 500:
            raise SystemExit("Use at least 500 MiB for this Debian image; shrinking is not automatic")
    else:
        requested_size = "auto"
    publish_output = output
    publish_output.parent.mkdir(parents=True, exist_ok=True)
    board_config = PROJECT / "configs/hi3798mv200"
    bootargs_source = board_config / "emmc_bootargs.txt" if profile["legacy_4_4"] else profile["kernel_images"] / "emmc_bootargs.txt"
    bootargs = debian_bootargs(bootargs_source.read_text(), profile["name"])
    exists_cache = {}

    def image_exists(path):
        name = "/" + str(image_path(path))
        if name not in exists_cache:
            result = run("debugfs", "-R", "stat " + quote(name), original,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            exists_cache[name] = "Inode:" in result.stdout
        return exists_cache[name]

    def image_text(path):
        return run("debugfs", "-R", "cat " + quote("/" + str(image_path(path))), original,
                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True).stdout

    with tempfile.TemporaryDirectory(prefix="debian-adapt-", dir=publish_output.parent) as tmp:
        workspace = Path(tmp)
        output = workspace / "package"
        output.mkdir()
        overlay = workspace / "overlay"
        overlay.mkdir()
        modes = {}
        cleanup = slim_plan(original, workspace) if args.slim else []

        def put(destination, contents=None, source=None, mode=0o644):
            path = overlay / str(image_path(destination))
            path.parent.mkdir(parents=True, exist_ok=True)
            if source is not None:
                shutil.copyfile(source, path)
            else:
                path.write_text(contents)
            path.chmod(mode)
            modes[path.relative_to(overlay)] = mode

        module_dir = str(image_path("lib/modules/" + release))
        modules = []
        if profile["legacy_4_4"]:
            module_sources = [(Path(entry.removeprefix("kernel/")), kernel_build / entry.removeprefix("kernel/"))
                              for entry in (kernel_build / "modules.order").read_text().splitlines()]
        else:
            module_sources = profile["modules"]
        # The SDK may rebuild AIAO separately after the kernel module pass.
        # Use that ALSA-enabled artifact when the selected SDK config requires it.
        if (profile["legacy_4_4"] and
                "CFG_HI_SND_ALSA_AO_SUPPORT=y" in (SDK / "cfg.mak").read_text().splitlines()):
            alsa_module = BOARD / "obj64/source/msp/drv/aiao/aiao_v1_1/hi_aiao.ko"
            nm = SDK / "tools/linux/toolchains/aarch64-histbv100-linux/bin/aarch64-histbv100-linux-nm"
            if not alsa_module.is_file():
                raise SystemExit("Build the SDK AIAO driver with ALSA output before generating the Debian image")
            symbols = subprocess.check_output([str(nm), str(alsa_module)], text=True)
            if not any(line.endswith(" T AO_ALSA_ModInit") for line in symbols.splitlines()):
                raise SystemExit("SDK hi_aiao.ko does not provide ALSA output; rebuild the AIAO driver")
            module_sources = [(relative, alsa_module if relative.name == "hi_aiao.ko" else source)
                              for relative, source in module_sources]
        if args.with_rtl8188fu:
            if profile["legacy_4_4"]:
                if "CONFIG_CFG80211=m" not in (kernel_build / ".config").read_text().splitlines():
                    raise SystemExit("RTL8188FU requires CONFIG_CFG80211=m in this kernel build")
                driver = workspace / "rtl8188fu"
                run("make", "-C", SDK, "-f", "rtl8188fu.mak", "HISI_LINUX_ENV=ok",
                    "RTL8188FU_BUILD_DIR=" + str(driver), "-j" + str(int(os.environ.get("RTL8188FU_JOBS", "8"))),
                    "rtl8188fu")
                module_sources.append((Path("drivers/net/wireless/rtl8188fu/rtl8188fu.ko"), driver / "rtl8188fu.ko"))
            else:
                # Linux 6.12 ships rtl8xxxu in-tree; it covers RTL8188FU USB devices
                # and is loaded as a module after the root filesystem is mounted.
                if "CONFIG_RTL8XXXU=m" not in kernel_config.read_text().splitlines():
                    raise SystemExit("--with-rtl8188fu with the 6.12 profile requires CONFIG_RTL8XXXU=m"
                                     " in the selected kernel build")
                print("6.12 profile: RTL8188FU uses the in-tree rtl8xxxu driver (CONFIG_RTL8XXXU=m)")
        for relative, module in module_sources:
            with module.open("rb") as binary:
                header = binary.read(20)
            if header[:6] != b"\x7fELF\x02\x01" or struct.unpack("<H", header[18:20])[0] != 183:
                raise SystemExit("Module is not AArch64: " + str(module))
            # Select the target release so host built-in modules with the same
            # name cannot override metadata from the explicitly supplied file.
            vermagic = subprocess.check_output(["modinfo", "-k", release, "-F", "vermagic", str(module)], text=True)
            if not vermagic.split() or vermagic.split()[0] != release:
                raise SystemExit("Module/kernel mismatch: " + str(module))
            destination = module_dir + "/" + profile["module_root"] + "/" + str(relative)
            put(destination, source=module)
            modules.append({"path": profile["module_root"] + "/" + str(relative), "sha256": digest(module)})
        for name in ("modules.order", "modules.builtin"):
            source = kernel_metadata / name
            if source.is_file():
                put(module_dir + "/" + name, source=source)
        if args.with_rtl8188fu and profile["legacy_4_4"]:
            order = overlay / module_dir / "modules.order"
            order.write_text(order.read_text().rstrip() + "\nkernel/drivers/net/wireless/rtl8188fu/rtl8188fu.ko\n")
        if usr_merge and not (overlay / "lib").exists():
            (overlay / "lib").symlink_to("usr/lib")
        run("depmod", "-b", overlay, "-F", kernel_metadata / "System.map", release)
        for path in (overlay / module_dir).glob("modules.*"):
            modes[path.relative_to(overlay)] = 0o644

        if not profile["legacy_4_4"]:
            for executable in ["/usr/sbin/iw", "/usr/sbin/wpa_supplicant", "/sbin/dhclient"]:
                if not image_exists(executable):
                    raise SystemExit("Wireless runtime missing from base: " + executable +
                                     "; rebuild the base with the updated configs/base/bookworm.json")
            firmware = profile["kernel_images"] / "firmware"
            put("lib/firmware/rtlwifi/rtl8188fufw.bin", source=firmware / "rtl8188fufw.bin")
            for name in ["LICENCE.rtlwifi_firmware.txt", "source.json"]:
                put("usr/share/doc/hisilicon/wifi/" + name, source=firmware / name)

        # Static files mirror their destination paths in the image.
        # Permissions are explicit rather than inherited from the host checkout.
        rootfs = TEMPLATES / "rootfs"
        for required in ("usr/sbin/histb-resize-root", "usr/sbin/histb-mbr-grow",
                         "usr/sbin/histb-deviceinfo", "usr/sbin/local-resize2fs.sh"):
            if not (rootfs / required).is_file():
                raise SystemExit("resize helper missing from template rootfs: " + required)
        for required in ("etc/systemd/system/histb-deviceinfo-mac.service",
                         "usr/sbin/histb-deviceinfo-mac.sh"):
            if not (rootfs / required).is_file():
                raise SystemExit("deviceinfo MAC service missing from template rootfs: " + required)
        executable_dirs = {Path("usr/local/sbin"), Path("usr/sbin"), Path("etc/update-motd.d")}
        for source in sorted(rootfs.rglob("*")):
            if source.is_symlink():
                raise SystemExit("Static rootfs symlinks must be declared in links: " + str(source))
            if source.is_file():
                relative = source.relative_to(rootfs)
                mode = 0o755 if relative.parent in executable_dirs else 0o644
                put(str(relative), source=source, mode=mode)
        # Debian 12 moved udevadm from /sbin to /usr/bin; accept either layout.
        runtime_tools = (("/bin/bash",), ("/usr/bin/flock",), ("/usr/bin/timeout",),
                         ("/usr/bin/sha256sum",), ("/bin/mount",), ("/bin/umount",),
                         ("/bin/findmnt",), ("/sbin/udevadm", "/usr/bin/udevadm"))
        for candidates in runtime_tools:
            if not any(image_exists(path) for path in candidates):
                raise SystemExit("Removable media runtime dependency missing from image: " + candidates[0])
        put("boot/config-" + release, source=kernel_config)
        put("boot/System.map-" + release, source=kernel_metadata / "System.map")
        fstab = image_text("/etc/fstab")
        if any(line.split() and not line.lstrip().startswith("#") and len(line.split()) > 1
               and line.split()[1] == "/" for line in fstab.splitlines()):
            raise SystemExit("Existing root fstab entry requires explicit review")
        put("etc/fstab", contents=fstab.rstrip() + "\n/dev/mmcblk0p8 / ext4 defaults,noatime 0 1\n")
        if image_exists("/etc/systemd/system/resize2fs.service"):
            put("usr/share/doc/hisilicon/resize2fs.service.original",
                contents=image_text("/etc/systemd/system/resize2fs.service"))
        links = {
            "etc/systemd/system/sysinit.target.wants/hisilicon-modules.service": "../hisilicon-modules.service",
            "etc/systemd/system/getty.target.wants/serial-getty@ttyAMA0.service": "/lib/systemd/system/serial-getty@.service",
            "etc/systemd/system/local-fs-pre.target.wants/resize2fs.service": "../resize2fs.service",
            "etc/systemd/system/network-pre.target.wants/histb-deviceinfo-mac.service": "../histb-deviceinfo-mac.service",
            # Nothing pulls network-pre.target at boot on ifupdown Debian, so
            # the MAC unit is also linked into a real boot target.
            "etc/systemd/system/multi-user.target.wants/histb-deviceinfo-mac.service": "../histb-deviceinfo-mac.service",
            "etc/systemd/system/multi-user.target.wants/removable-media-scan.service": "../removable-media-scan.service",
        }
        if args.overlay:
            for source in sorted(args.overlay.resolve().rglob("*")):
                relative = source.relative_to(args.overlay.resolve())
                if source.is_symlink():
                    links[str(image_path(relative))] = os.readlink(source)
                elif source.is_file():
                    put(str(relative), source=source, mode=stat.S_IMODE(source.stat().st_mode))
        removals = [folder.relative_to(tree) / "resize2fs.service"
                    for folder in (tree / "etc/systemd/system").iterdir()
                    if folder.is_dir() and folder.name.endswith((".wants", ".requires"))
                    and image_exists(folder.relative_to(tree) / "resize2fs.service")]
        manifest = {"source_image": str(original), "source_image_sha256": source_hash, "kernel_release": release,
                    "kernel_profile": profile["name"], "kernel_build": str(kernel_build),
                    "kernel_images": str(profile["kernel_images"]),
                    "rootfs_start_mib": 50,
                    "rootfs_partition_size": "remaining eMMC after 50 MiB; no others partition",
                    "root_device": "/dev/mmcblk0p8",
                    "deviceinfo_partition": "p7, 4 MiB at 46 MiB (512 KiB record, 0xFF padded)",
                    "modules": modules,
                    "resize_service": "enabled; histb-resize-root grows the partition and ext4 on eMMC, TF card or USB",
                    "removable_media": {"root": "/mnt/media", "identity": "filesystem UUID",
                                        "startup_scan": "enabled", "hotplug": "udev + systemd device-bound service",
                                        "optional_helpers": {name: image_exists("/sbin/" + name)
                                                             for name in ("mount.exfat", "mount.ntfs-3g")}},
                    "not_installed": ["SDK BusyBox/udev/libc", "prebuilt fusion.ko/tntfs.ko", "Docker binaries"]}
        if root_password:
            password_source = "--root-password-file" if args.root_password_file else "configs/base/bookworm.json"
            manifest["root_password_policy"] = "fixed at adaptation time from " + password_source
        if args.slim:
            manifest["cleanup"] = {"entries": len(cleanup), "languages_retained": ["English", "Chinese", "C/POSIX"],
                                   "documentation_retained": ["copyright/license notices", "HiSilicon adaptation records"],
                                   "packages_removed": [], "services_disabled": []}

        # The overlay is complete at this point, so an 'auto' request can be
        # resolved from the base image's used blocks plus everything injected.
        if requested_size == "auto":
            size_mib = estimate_size_mib(original, overlay)
            print("Auto root filesystem size: %d MiB (base usage %d MiB + overlay %d MiB)"
                  % (size_mib, filesystem_used_bytes(original) // (1024 * 1024),
                     overlay_bytes(overlay) // (1024 * 1024)))
        else:
            size_mib = requested_size
        manifest["rootfs_size_mib"] = size_mib
        put("usr/share/doc/hisilicon/adaptation.json", contents=json.dumps(manifest, indent=2) + "\n")

        raw = workspace / "rootfs-debian.img"
        shutil.copyfile(original, raw)
        run("e2fsck", "-f", "-p", raw)
        with raw.open("r+b") as image:
            image.truncate(size_mib * 1024 * 1024)
        run("resize2fs", raw, str(size_mib) + "M")
        run("tune2fs", "-m", "1", "-L", "SYSTEM", raw)

        commands = []
        for path, directory in cleanup:
            commands.append(("rmdir " if directory else "rm ") + quote("/" + str(path)))
        directories = sorted({path.parent for path in modes} | {
            Path(name).parent for name in links}, key=lambda path: len(path.parts))
        all_directories = set()
        for directory in directories:
            all_directories.add(directory)
            all_directories.update(parent for parent in directory.parents if str(parent) != ".")
        for directory in sorted(all_directories, key=lambda path: (len(path.parts), str(path))):
            if str(directory) == "." or image_exists(directory):
                continue
            commands.extend(["mkdir " + quote("/" + str(directory)),
                             "set_inode_field " + quote("/" + str(directory)) + " mode 040755"])
        for path in removals:
            commands.append("rm " + quote("/" + str(path)))
        for path, mode in sorted(modes.items()):
            target = "/" + str(path)
            if image_exists(path):
                commands.append("rm " + quote(target))
            commands.extend(["write " + quote(overlay / path) + " " + quote(target),
                             "set_inode_field " + quote(target) + " mode 0%o" % (stat.S_IFREG | mode)])
        for name, target in links.items():
            if image_exists(name):
                if Path(name) not in removals:
                    commands.append("rm " + quote("/" + name))
            commands.append("symlink " + quote("/" + name) + " " + quote(target))
        command_file = workspace / "debugfs.commands"
        command_file.write_text("\n".join(commands) + "\n")
        with (output / "debugfs-adaptation.log").open("w") as log:
            run("debugfs", "-w", "-f", command_file, raw, stdout=log, stderr=subprocess.STDOUT)
        log_text = (output / "debugfs-adaptation.log").read_text()
        for message in ("File not found", "already exists", "Could not", "Command not found", "Usage:", "No space left"):
            if message in log_text:
                raise SystemExit("debugfs failed: inspect debugfs-adaptation.log")
        if root_password:
            apply_root_password(raw, workspace, root_password, tree)
        run("e2fsck", "-f", "-n", raw)
        if args.slim:
            zero_free_blocks(raw)
            run("e2fsck", "-f", "-n", raw)

        # Apply the same overlay to the extracted directory for review.
        slim_tree(tree, cleanup)
        for path in removals:
            (tree / path).unlink(missing_ok=True)
        for path, mode in modes.items():
            destination = tree / path
            destination.parent.mkdir(parents=True, exist_ok=True)
            if destination.is_symlink():
                destination.unlink()
            shutil.copyfile(overlay / path, destination)
            destination.chmod(mode)
        for name, target in links.items():
            destination = tree / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            if destination.exists() or destination.is_symlink():
                destination.unlink()
            destination.symlink_to(target)

        name = "rootfs_debian_%dM.ext4" % size_mib
        with raw.open("rb") as image:
            image.seek(1024)
            superblock = image.read(1024)
        block = 1024 << struct.unpack_from("<I", superblock, 24)[0]
        blocks = struct.unpack_from("<I", superblock, 4)[0]
        if block * blocks != size_mib * 1024 * 1024:
            raise SystemExit("Filesystem size does not match the requested image size")
        if profile["legacy_4_4"]:
            pack(raw, output / name, block, blocks)
        raw_output.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(raw, raw_output)

        if not profile["legacy_4_4"]:
            run("python3", SDK / "scripts/images/package.py", "--system", args.system,
                "--rootfs", raw_output, "--platform", profile["kernel_images"], "--output", output / "images")
            packaged = output / "images"
            for item in list(packaged.iterdir()):
                item.rename(output / item.name)
            packaged.rmdir()
            name = "partitions/rootfs.ext4"
        else:
            sdk_images = BOARD / "image/emmc_image"
            for image in ("fastboot.bin", "baseparam.img", "pq_param.bin", "logo.img",
                          "deviceinfo.img"):
                source = sdk_images / image
                if not source.is_file():
                    raise SystemExit("4.4 flash artifact missing: " + str(source)
                                     + "; build the SDK prebuilts first")
                shutil.copyfile(source, output / image)
            if (output / "deviceinfo.img").stat().st_size != 512 * 1024:
                raise SystemExit("deviceinfo.img must be 512 KiB: " + str(output / "deviceinfo.img"))
            shutil.copyfile(profile["kernel_images"] / "hi_kernel.bin", output / "hi_kernel.bin")
            (output / "emmc_bootargs.txt").write_text(bootargs)
            run("mkbootargs", "-s", "64", "-r", output / "emmc_bootargs.txt", "-o", output / "bootargs.bin")
            xml = (board_config / "emmc_partitions.xml").read_bytes()
            # The template ships a p7 deviceinfo row at 46M; only the rootfs
            # length and rootfs file name are rewritten for the adapted size.
            if b'PartitionName="deviceinfo"' not in xml or b'Start="46M" Length="4M"' not in xml:
                raise SystemExit("4.4 partition template lacks the p7 deviceinfo row")
            if b'PartitionName="rootfs"' not in xml or b'Start="50M"' not in xml:
                raise SystemExit("4.4 partition template rootfs must start at 50M")
            xml = xml.replace(b'Length="512M"', ('Length="%dM"' % size_mib).encode())
            xml = xml.replace(b"rootfs_debian_512M.ext4", name.encode())
            (output / "emmc_partitions.xml").write_bytes(xml)
        shutil.copyfile(TEMPLATES / "README.md", output / "README.md")
        partition_dir = output if profile["legacy_4_4"] else output / "partitions"
        manifest["artifacts"] = {
            str(path.relative_to(output)): digest(path)
            for path in sorted(output.rglob('*')) if path.is_file()
        }
        manifest["sparse_zero_blocks"] = "FILL zero; no DONT_CARE chunks"
        (output / "adaptation.json").write_text(json.dumps(manifest, indent=2) + "\n")
        (output / "verification.txt").write_text(
            "Filesystem: e2fsck -fn passed before sparse encoding\n"
            "Sparse zero blocks: explicit FILL, no DONT_CARE\n"
            "Modules: matching AArch64 ELF and kernel vermagic\n"
            "Rootfs image: %d MiB at 50 MiB, /dev/mmcblk0p8\n" % size_mib
            + "Runtime root partition: remaining eMMC; filesystem grows on first boot\n"
            + "Resize service: enabled; partition and ext4 growth on external media\n"
            + "Source image SHA256: " + source_hash + "\n"
            + "Hardware boot: requires on-device validation\n"
        )
        if digest(original) != source_hash:
            raise SystemExit("Original image changed unexpectedly")
        sums = "".join(digest(path) + "  " + str(path.relative_to(output)) + "\n"
                       for path in sorted(output.rglob("*")) if path.is_file() and path != output / "SHA256SUMS")
        (output / "SHA256SUMS").write_text(sums)
        previous = workspace / "previous-package"
        if publish_output.exists():
            publish_output.rename(previous)
        try:
            output.rename(publish_output)
        except OSError:
            if previous.exists():
                previous.rename(publish_output)
            raise
    if digest(original) != source_hash:
        raise SystemExit("Original image changed unexpectedly")
    print("Adapted Debian directory:", tree)
    print("Flash image directory:", publish_output)
    print("Source image unchanged:", source_hash)


if __name__ == "__main__":
    main()
