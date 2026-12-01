#!/usr/bin/env bash
set -euo pipefail
workspace=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)
if [[ ! -f /.dockerenv || "$workspace" != /workspace ]]; then
    if [[ ${LEROBOT_RECORDING_SLIM:-0} == 1 ]]; then
        exec "$workspace/docker/run.sh" bash /workspace/scripts/recording/camera_entry.sh "$@"
    fi
    container=${LEROBOT_CONTAINER:-}
    if [[ -z "$container" ]]; then
        matches=()
        while read -r candidate; do
            image=$(docker inspect --format '{{.Config.Image}}' "$candidate")
            mount=$(docker inspect --format '{{range .Mounts}}{{if eq .Destination "/workspace"}}{{.Source}}{{end}}{{end}}' "$candidate")
            if [[ "$image" == lerobot:feetech && "$mount" == "$workspace" ]]; then
                matches+=("$candidate")
            fi
        done < <(docker ps --format '{{.Names}}')
        if ((${#matches[@]} > 1)); then
            echo 'Multiple LeRobot containers found. Set LEROBOT_CONTAINER.' >&2; exit 1
        elif ((${#matches[@]} == 1)); then
            container=${matches[0]}
        fi
    fi
    if [[ -n "$container" ]]; then
        args=(-i)
        if [[ -t 0 && -t 1 ]]; then args+=(-t); fi
        exec docker exec "${args[@]}" --user work "$container" \
            bash /workspace/scripts/recording/camera_entry.sh "$@"
    fi
    exec "$workspace/docker/run.sh" bash /workspace/scripts/recording/camera_entry.sh "$@"
fi
config="$workspace/configs/recording.env"
[[ -f "$config" ]] || config="$workspace/configs/recording.env.example"
set -a
source "$config"
set +a
if [[ ${LEROBOT_RECORDING_SLIM_IMAGE:-0} == 1 ]]; then
    # The slim image includes the camera packages. Shared overlays may contain
    # binaries installed by a different image.
    unset PYTHONPATH
else
    export PYTHONPATH="$workspace/.runtime/dual-camera:$workspace/.runtime/dual-camera/rerun_sdk"
    export PATH="$workspace/.runtime/dual-camera/bin:/opt/lerobot-venv/bin:$PATH"
fi
if [[ ${1:-} == calibrate ]]; then
    shift
    exec python "$workspace/scripts/physical/calibrate_arms.py" "$@"
fi
if [[ ${1:-} == setup ]]; then
    if [[ ${LEROBOT_RECORDING_SLIM_IMAGE:-0} == 1 ]]; then
        exec python -m pip check
    fi
    exec python -m pip install --no-deps --upgrade \
        --target "$workspace/.runtime/dual-camera" -r "$workspace/configs/camera-requirements.txt"
fi
if [[ ${1:-} == dashboard ]]; then
    shift
    exec python "$workspace/scripts/recording/recording_dashboard.py" "$@"
fi
if [[ ${1:-} == check ]]; then
    exec python "$workspace/scripts/recording/dual_camera.py" check
fi
if [[ ${1:-} == record || ${1:-} == preview ]]; then
    exec python "$workspace/scripts/recording/dual_camera.py" "$@"
fi
if [[ ${1:-} == --help || ${1:-} == -h ]]; then
    cat <<'HELP'
Usage:
  ./scripts/recording/camera_entry.sh dashboard [--port 8766]
  ./scripts/recording/camera_entry.sh check
  ./scripts/recording/camera_entry.sh preview [--camera both|table|wrist] [--seconds N]
  ./scripts/recording/camera_entry.sh record --task TEXT [--name NAME --episodes N]
  ./scripts/recording/camera_entry.sh calibrate [both|leader|follower] [--leader-usb-id ID] [--follower-usb-id ID]
  ./scripts/recording/camera_entry.sh setup
HELP
    exit 0
fi
exec python "$workspace/scripts/recording/dual_camera.py" "$@"
