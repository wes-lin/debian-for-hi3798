#!/bin/sh
# Grow only the filesystem inside the root partition defined by bootargs.
set -eu
PATH=/usr/sbin:/usr/bin:/sbin:/bin
export PATH

partition=/dev/mmcblk0p7
root_source=$(findmnt -n -o SOURCE /)
if [ "$(readlink -f "$root_source")" != "$partition" ] ||
   [ "$(findmnt -n -o FSTYPE /)" != ext4 ]; then
    echo "resize2fs: expected ext4 root on $partition; found $root_source" >&2
    exit 1
fi

# sysfs reports 512-byte sectors: rootfs starts at 46 MiB, after kernel.
start=$(cat /sys/class/block/mmcblk0p7/start)
sectors=$(cat /sys/class/block/mmcblk0p7/size)
disk_sectors=$(cat /sys/class/block/mmcblk0/size)
if [ "$start" != 94208 ] || [ "$sectors" -lt 1048576 ]; then
    echo "resize2fs: unexpected root partition layout ($start:$sectors)" >&2
    exit 1
fi

if [ "$((start + sectors))" -ne "$disk_sectors" ]; then
    echo "resize2fs: root partition does not cover remaining eMMC; use Debian bootargs with -(rootfs)" >&2
    exit 1
fi

state=/var/lib/hisilicon/rootfs-resized
layout="$start:$sectors"
if [ -f "$state" ] && [ "$(cat "$state")" = "$layout" ]; then
    exit 0
fi

# The service runs after systemd-remount-fs; online growth needs writable root.
case ",$(findmnt -n -o OPTIONS /)," in
    *,rw,*) ;;
    *) echo "resize2fs: root filesystem is not writable" >&2; exit 1 ;;
esac
echo "resize2fs: growing $partition within its existing $sectors sectors"
resize2fs "$partition"
mkdir -p /var/lib/hisilicon
printf '%s\n' "$layout" > "$state.tmp"
mv "$state.tmp" "$state"
echo "resize2fs: root filesystem ready"
