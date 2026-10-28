"""Trim regenerable/package documentation data; preserve packages and services."""

from pathlib import Path
import struct
import subprocess


ROOTS = ("var/cache/apt", "var/lib/apt/lists", "usr/share/locale",
         "usr/share/doc", "usr/share/man", "usr/share/info")


def plan(original, workspace):
    snapshot = workspace / "cleanup-source"
    for name in ROOTS:
        destination = snapshot / Path(name).parent
        destination.mkdir(parents=True, exist_ok=True)
        result = subprocess.run(["debugfs", "-R", 'rdump /%s "%s"' % (name, destination),
                                 str(original)], capture_output=True, text=True, check=True)
        if not (snapshot / name).is_dir():
            raise RuntimeError("Could not inspect original image directory: " + name)
        if "short read" in result.stderr or "File not found" in result.stderr:
            raise RuntimeError(result.stderr)

    remove = {}
    for name in ROOTS:
        root = snapshot / name
        entries = sorted(root.rglob("*"), key=lambda path: len(path.parts), reverse=True)
        for path in entries:
            relative = path.relative_to(snapshot)
            within = path.relative_to(root)
            directory = path.is_dir() and not path.is_symlink()
            selected = False
            if name == "var/cache/apt":
                selected = (within.as_posix() in ("pkgcache.bin", "srcpkgcache.bin") or
                            (within.parts[0] == "archives" and len(within.parts) > 1 and
                             within.as_posix() not in ("archives/lock", "archives/partial")))
            elif name == "var/lib/apt/lists":
                selected = within.as_posix() not in ("lock", "partial")
            elif name == "usr/share/locale":
                language = within.parts[0]
                selected = ((root / language).is_dir() and language not in ("C", "POSIX", "en", "zh")
                            and not language.startswith(("C.", "en_", "en@", "zh_", "zh@")))
            elif name == "usr/share/doc":
                selected = (within.parts[0] != "hisilicon" and not path.is_symlink() and
                            not path.name.lower().startswith(("copyright", "license", "licence", "copying")))
            else:
                selected = True
            # Retain directories containing any retained files or symlinks.
            if selected and directory:
                selected = all(child.relative_to(snapshot) in remove for child in path.iterdir())
            if selected:
                remove[relative] = directory
    return sorted(remove.items(), key=lambda item: (-len(item[0].parts), str(item[0])))


def apply_tree(tree, removals):
    for relative, directory in removals:
        path = tree / relative
        if path.is_symlink() or (path.exists() and not directory):
            path.unlink()
        elif directory and path.is_dir():
            path.rmdir()


def zero_free_blocks(image):
    # debugfs interprets ext4 bitmaps, including uninitialized block groups.
    # Only zero blocks it reports as free, on the private unmounted image copy.
    with image.open("rb") as source:
        source.seek(1024)
        sb = source.read(1024)
    block_size = 1024 << struct.unpack_from("<I", sb, 24)[0]
    free = struct.unpack_from("<I", sb, 12)[0]
    if not free:
        return
    result = subprocess.run(["debugfs", "-R", "ffb %d" % free, str(image)],
                            capture_output=True, text=True, check=True)
    prefix = "Free blocks found:"
    if not result.stdout.startswith(prefix):
        raise RuntimeError("Could not enumerate ext4 free blocks")
    blocks = [int(value) for value in result.stdout[len(prefix):].split()]
    if len(blocks) != free or len(set(blocks)) != free:
        raise RuntimeError("Unexpected ext4 free-block list")
    zero = bytes(block_size)
    with image.open("r+b") as target:
        for block in blocks:
            target.seek(block * block_size)
            target.write(zero)
