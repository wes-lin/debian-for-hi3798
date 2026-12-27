"""Login welcome helpers: board model and fastboot reg parser without a device."""
import json
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest

PROJECT = Path(__file__).resolve().parents[1]
HELPER = PROJECT / "rootfs/usr/local/sbin/histb-welcome-info"
MOTD = PROJECT / "rootfs/etc/update-motd.d/60-welcome"


def reg_table(name):
    body = bytearray(0x2000)
    header = b"v120v1.6.0\\\x00" + b"2017/12/12 16:53:03\x00" + name.encode() + b"\x00"
    body[:len(header)] = header
    body[len(header):len(header) + 64] = bytes(range(64))
    return bytes(body)


def fastboot(reg_name, listed=(), extra=()):
    image = bytearray(0xc7a00)
    reg = reg_table(reg_name)
    image[0x480:0x480 + len(reg)] = reg
    if listed:
        start = 0xc7a00
        image[0x2FE0:0x2FE4] = struct.pack("<I", 1)
        image[0x2FE4:0x2FE8] = struct.pack("<I", start)
        image[0x2FE8:0x2FEC] = struct.pack("<I", 0x2000)
        for index, name in enumerate(listed):
            if name is None:
                continue
            slot = bytearray(0x2000)
            table = reg_table(name)
            slot[:len(table)] = table
            offset = start + index * 0x2000
            if offset + 0x2000 > len(image):
                image.extend(bytes(offset + 0x2000 - len(image)))
            image[offset:offset + 0x2000] = slot
    if extra:
        image.extend(extra)
    return bytes(image)


def run_helper(model, fastboot_bytes, extra_env=None):
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        (root / "model").write_bytes(model)
        device = root / "p1"
        device.write_bytes(fastboot_bytes)
        env = {"HISTB_DEVICE_MODEL": str(root / "model"),
               "HISTB_FASTBOOT_DEV": str(device),
               "HISTB_REGNAME_FILE": str(root / "missing")}
        env.update(extra_env or {})
        output = subprocess.check_output(["sh", str(HELPER)], text=True, env=env)
    return dict(line.split("=", 1) for line in output.splitlines() if "=" in line)


class WelcomeInfoTests(unittest.TestCase):
    def test_default_reg_and_all_embedded_regs_ignore_empty_slot_and_tail(self):
        # Slot 3 is empty while slots 4 and 5 are populated; bootloader images
        # can be smaller than the 1 MiB partition and leave old bytes behind.
        names = [
            "hi3798mv2dma_hi3798mv200_DDR3-1866_1GB_16bitx2_2layers.reg",
            "hi3798mv2dmb_hi3798mv200_DDR4-2133_2GB_16bitx2_2layers.reg",
            None,
            None,
            "hi3798mv2dme_hi3798mv200_DDR4-2133_2GB_16bitx2_8layers.reg",
            "hi3798mv2dmp_hi3798mv200_DDR3-1866_1GB_16bitx2_2layers.reg",
        ]
        old = b"hi3798mv2dmd_old_hi3798mv200_DDR3-1866_1GB_16bitx2_2layers.reg\x00"
        info = run_helper(b"HiSilicon Hi3798MV200 physical MMZ bring-up\x00",
                          fastboot(names[0], names, extra=old))
        self.assertEqual(info["board"], "HiSilicon Hi3798MV200")
        self.assertIn("hi3798mv2dma (DDR3-1866 1GB 16bitx2 2layers)", info["module"])
        self.assertIn("regs: dma, dmb, dme, dmp", info["module"])
        self.assertNotIn("dmd", info["module"])
        self.assertNotIn("Hi3798MV200 physical MMZ", info["board"])

    def test_single_reg_variant_reports_its_own_reg_table(self):
        name = "hi3798mv2dmg_hi3798mv200_DDR4-2133_2GB_16bitx2_2layers.reg"
        info = run_helper(b"HiSilicon Hi3798MV200\x00", fastboot(name))
        self.assertEqual(info["board"], "HiSilicon Hi3798MV200")
        self.assertEqual(info["module"],
                         "hi3798mv2dmg (DDR4-2133 2GB 16bitx2 2layers) | regs: dmg")

    def test_missing_files_render_empty_values(self):
        info = run_helper(b"", b"")
        self.assertEqual(info, {"board": "", "module": ""})

    def test_motd_uses_shared_helper(self):
        script = MOTD.read_text()
        self.assertIn("/usr/local/sbin/histb-welcome-info", script)
        self.assertNotIn("egrep -oa", script)
        self.assertNotIn("hi3798.+reg", script)


if __name__ == "__main__":
    unittest.main()
