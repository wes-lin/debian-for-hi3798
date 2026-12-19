"""Ensure 6.12 image assembly never mixes live and published kernel metadata."""
import ast
from pathlib import Path
import unittest


class CommonKernelMetadata(unittest.TestCase):
    def test_profile_uses_published_config(self):
        source = (Path(__file__).resolve().parents[1] / 'scripts/adapt_debian_rootfs.py').read_text()
        tree = ast.parse(source)
        profile = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == 'kernel_profile')
        body = ast.get_source_segment(source, profile)
        self.assertIn('(images / "kernel.config").read_text()', body)
        self.assertNotIn('(kernel_build / ".config").read_text()', body)

    def test_release_symbols_and_boot_metadata_share_snapshot(self):
        source = (Path(__file__).resolve().parents[1] / 'scripts/adapt_debian_rootfs.py').read_text()
        self.assertIn('kernel_metadata = kernel_build if profile["legacy_4_4"] else profile["kernel_images"]', source)
        self.assertIn('else "kernel-release.txt"', source)
        self.assertIn('else "kernel.config"', source)
        self.assertIn('"-F", kernel_metadata / "System.map", release)', source)
        self.assertIn('source=kernel_config)', source)
        self.assertIn('source=kernel_metadata / "System.map")', source)


if __name__ == '__main__':
    unittest.main()
