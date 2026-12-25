#!/bin/sh
# Debian/systemd wrapper for the shared rootfs resize core.
#
# The historical path is kept because resize2fs.service calls it and existing
# installs expect it.  All real work happens in /usr/sbin/histb-resize-root,
# which is shared with EmuELEC and handles eMMC, TF cards, USB sticks and the
# one-shot boot-medium restore.
exec /usr/sbin/histb-resize-root "$@"
