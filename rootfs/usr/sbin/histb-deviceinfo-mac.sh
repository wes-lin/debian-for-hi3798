#!/bin/sh
# Apply the MAC address stored in the eMMC p7 deviceinfo record to the NIC.
#
# This is a thin wrapper around histb-deviceinfo; the shared tool validates the
# record and uses SIOCSIFHWADDR itself, so no iproute2 dependency is needed.
# Runs before networking.service/ifupdown so DHCP requests use the programmed
# MAC.  Any failure is logged but never blocks the boot.
set -u

DEVICEINFO=/usr/sbin/histb-deviceinfo
IFACE=${1:-eth0}

i=0
while [ ! -e "/sys/class/net/${IFACE}" ]; do
    [ "$i" -lt 20 ] || {
        echo "histb-deviceinfo-mac: ${IFACE} did not appear; leaving its MAC unchanged" >&2
        exit 0
    }
    sleep 0.25
    i=$((i + 1))
done

if [ ! -x "$DEVICEINFO" ]; then
    echo "histb-deviceinfo-mac: ${DEVICEINFO} is missing; leaving ${IFACE} MAC unchanged" >&2
    exit 0
fi

if "$DEVICEINFO" apply-mac "$IFACE" >/dev/null 2>&1; then
    echo "histb-deviceinfo-mac: applied deviceinfo MAC to ${IFACE}"
else
    echo "histb-deviceinfo-mac: no usable MAC in deviceinfo; leaving ${IFACE} MAC unchanged" >&2
fi
exit 0
