
    
  
#!/usr/bin/env bash
set -euo pipefail

script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
host_uid=${SUDO_UID:-$(id -u)}
host_gid=${SUDO_GID:-$(id -g)}

if [[ "$host_uid" == 0 || "$host_gid" == 0 ]]; then
    echo "Run this script from a regular user account." >&2
    exit 1
fi

exec docker build \
    --build-arg "WORK_UID=$host_uid" \
    --build-arg "WORK_GID=$host_gid" \
    --tag lerobot:feetech \
    "$script_dir"

