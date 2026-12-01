#!/usr/bin/env bash
set -euo pipefail

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
image=lerobot:recording-codex-0.172.0
if ! docker image inspect "$image" >/dev/null 2>&1; then
    docker build --tag "$image" - < "$root/docker/Dockerfile.codex"
fi

state="$root/.runtime/codex-home"
install -d -m 700 "$state"
terminal=(-i)
if [[ -t 0 && -t 1 ]]; then
    terminal+=(-t)
fi
exec docker run --rm "${terminal[@]}" --network host \
    --user "$(id -u):$(id -g)" \
    --env HOME=/codex-home \
    --mount "type=bind,source=$state,target=/codex-home" \
    --mount "type=bind,source=$root,target=/workspace" \
    "$image" "$@"
