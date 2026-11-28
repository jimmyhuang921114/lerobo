#!/usr/bin/env bash
# Preserve host paths, UID and GID inside the conversion environment.
set -euo pipefail
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)
if [[ $(id -u) == 0 ]]; then echo '請以一般使用者執行。' >&2; exit 1; fi
exec docker run --rm --user "$(id -u):$(id -g)" --env HOME=/tmp \
    --mount "type=bind,source=$root,target=$root" --workdir "$PWD" \
    lerobot:feetech python3 "$root/tools/convert_vla.py" "$@"
