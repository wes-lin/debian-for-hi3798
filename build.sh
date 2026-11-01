#!/bin/bash
# Build the Debian image using the external SDK artifacts.
set -euo pipefail
PROJECT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
if [ "${1:-}" = --from-base ]; then
    shift
fi
exec python3 "$PROJECT_DIR/scripts/adapt_debian_rootfs.py" --size-mib 512 --slim "$@"
