#!/bin/sh
# Debian/systemd wrapper for the shared rootfs resize core.
#
# The historical path is kept because resize2fs.service calls it and existing
# installs expect it.  All real work happens in /usr/sbin/histb-resize-root,
# which is shared with EmuELEC and handles eMMC, TF cards and USB sticks.
exec /usr/sbin/histb-resize-root "$@"
