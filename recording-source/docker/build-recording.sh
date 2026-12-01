#!/usr/bin/env bash
set -euo pipefail

workspace=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
host_uid=${SUDO_UID:-$(id -u)}
host_gid=${SUDO_GID:-$(id -g)}
if [[ "$host_uid" == 0 || "$host_gid" == 0 ]]; then
    echo "Run this script from a regular user account." >&2
    exit 1
fi

# Send only the build inputs. The workspace contains large datasets and checkpoints.
tar -C "$workspace" -cf - docker/Dockerfile.recording configs/camera-requirements.txt |
    docker build "$@" \
        --file docker/Dockerfile.recording \
        --build-arg "WORK_UID=$host_uid" \
        --build-arg "WORK_GID=$host_gid" \
        --tag lerobot:recording-slim -
