#!/bin/bash
# Build a new ARM64 Debian base from the package archive.
set -euo pipefail
PROJECT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
exec python3 "$PROJECT_DIR/scripts/make_base.py" "$@"
