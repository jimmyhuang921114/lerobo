#!/usr/bin/env bash
# Run on the Linux host after connecting the new arms and cameras.
set -euo pipefail
umask 077
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)
out=${1:-"recording-hardware-$(date +%Y%m%d-%H%M%S).txt"}
set -o noclobber
exec 3>"$out"
{
    printf 'Collected: %s\nHost: %s\nKernel: %s\nUser groups: %s\n' \
        "$(date -Iseconds)" "$(hostname)" "$(uname -srmo)" "$(id -Gn)"
    if [[ -r /etc/os-release ]]; then
        sed -n '/^PRETTY_NAME=/p' /etc/os-release
    fi
    if command -v docker >/dev/null; then docker --version || true; fi
    printf '\nDevice aliases and properties\n'
    shopt -s nullglob
    devices=(/dev/serial/by-id/* /dev/serial/by-path/* /dev/v4l/by-id/* /dev/v4l/by-path/* /dev/ttyACM* /dev/ttyUSB* /dev/video*)
    if ((${#devices[@]} == 0)); then printf 'No matching devices found.\n'; fi
    for device in "${devices[@]}"; do
        target=$(readlink -f -- "$device") || continue
        printf '\n%s -> %s\n' "$device" "$target"
        [[ "$device" == "$target" ]] || continue
        stat -Lc 'Permissions: %A %U:%G' -- "$target" || true
        if command -v udevadm >/dev/null; then
            udevadm info --query=property --name="$target" 2>/dev/null |
                sed -nE '/^(ID_(VENDOR(_ID)?|MODEL(_ID)?|SERIAL(_SHORT)?|PATH|USB_INTERFACE_NUM|V4L_(PRODUCT|CAPABILITIES)))=/p' || true
        fi
    done
    printf '\nPhysical role mapping (fill in stable alias or device path)\n'
    printf 'Leader (主臂):\nFollower (從臂):\nTable (全景相機):\nWrist (手腕相機):\n'
    printf 'Camera mounting, lens and lighting notes:\nCalibration file names or notes:\n'
} >&3
exec 3>&-
bundle="${out%.txt}.files"
mkdir -- "$bundle"
files=(.runtime/recording-hardware.json configs/recording.env configs/recording.env.example)
shopt -s globstar nullglob
for path in "$root"/calibration/**/*.json; do
    files+=("${path#"$root"/}")
done
{
    printf '\nConfiguration bundle: %s\n' "$bundle"
    for relative in "${files[@]}"; do
        if [[ -f "$root/$relative" ]]; then
            mkdir -p -- "$bundle/$(dirname -- "$relative")"
            cp -- "$root/$relative" "$bundle/$relative"
            printf 'Copied: %s\n' "$relative"
        else
            printf 'Missing: %s\n' "$relative"
        fi
    done
    if [[ ! -e "$bundle/configs/recording.env" ]]; then
        printf 'Recording configuration fallback: configs/recording.env.example\n'
    fi
    if [[ ! -d "$bundle/calibration" ]]; then
        printf 'No calibration JSON files found. Complete calibration first.\n'
    fi
} >> "$out"
printf 'Saved report: %s\nSaved configuration files: %s\n' "$out" "$bundle"
