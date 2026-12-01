#!/usr/bin/env bash
set -euo pipefail

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
output=${1:-LeRobot-Recording-Linux.run}
if [[ $# -gt 1 || -e "$output" ]]; then
    echo 'Usage: build-installer.sh [new-output.run]' >&2
    exit 2
fi

scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
app="$scratch/app"
mkdir -p "$app"/{configs,docker,docs,scripts/physical,scripts/recording,web}
cp "$root"/configs/{camera-requirements.txt,recording.env.example} "$app/configs/"
cp "$root"/docker/{Dockerfile.recording,Dockerfile.codex,build-recording.sh,run.sh} "$app/docker/"
cp "$root"/docs/record_dual_camera.md "$app/docs/"
cp "$root"/scripts/physical/{calibrate_arms.py,snapshot_recording_hardware.sh} "$app/scripts/physical/"
cp "$root"/scripts/recording/{*.py,camera_entry.sh,open_recording_ui.sh} "$app/scripts/recording/"
cp "$root"/web/recording.html "$app/web/"
cp "$root"/{recording-launch.sh,codex-launch.sh} "$app/"
cat "$root/scripts/recording/portable/installer.sh" > "$scratch/installer"
tar -czf - -C "$scratch" app >> "$scratch/installer"
install -m 755 "$scratch/installer" "$output"
