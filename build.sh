#!/bin/bash
# Compatibility entry: the workspace owns dependency scheduling.
set -euo pipefail
workspace=${HISTB_WORKSPACE_ROOT:-$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)}
while [[ ! -f "$workspace/workspace.lock.json" && "$workspace" != / ]]; do workspace=$(dirname "$workspace"); done
[[ -f "$workspace/workspace.lock.json" ]] || { echo 'Set HISTB_WORKSPACE_ROOT to the histb-workspace checkout' >&2; exit 1; }
exec bash "$workspace/build.sh" debian "$@"
