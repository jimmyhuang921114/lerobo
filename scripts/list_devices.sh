#!/usr/bin/env bash
# Read Linux device metadata without opening cameras or serial ports.
set -eu
shopt -s nullglob
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
config="$root/configs/recording.env"
[[ -f "$config" ]] || config="$root/configs/recording.env.example"
source "$config"
printf '目前設定（%s）\n' "$config"
for key in TABLE_CAMERA_DEVICE WRIST_CAMERA_DEVICE LEADER_USB_ID FOLLOWER_USB_ID; do
    printf '  %s=%s\n' "$key" "${!key:-（未設定）}"
done

# Print all stable aliases, preferring by-id when generating copyable examples.
show_aliases() {
    local node=$1 link
    shift
    preferred=$node
    for link in "$@"; do
        if [[ "$link" -ef "$node" ]]; then
            printf '  %s\n' "$link"
            if [[ "$preferred" == "$node" ]]; then preferred=$link; fi
        fi
    done
}

printf '\n相機（主要影像節點）\n'
count=0
for cam in /sys/class/video4linux/video*; do
    node="/dev/${cam##*/}"
    [[ -c "$node" && $(<"$cam/index") == 0 ]] || continue
    count=$((count+1))
    printf '\n%s  %s\n' "$node" "$(<"$cam/name")"
    show_aliases "$node" /dev/v4l/by-id/* /dev/v4l/by-path/*
    for key in TABLE_CAMERA_DEVICE WRIST_CAMERA_DEVICE; do
        if [[ "${!key:-}" -ef "$node" ]]; then printf '  目前配對：%s\n' "$key"; fi
    done
    printf '  依安裝位置擇一複製：\n    TABLE_CAMERA_DEVICE=%q\n    WRIST_CAMERA_DEVICE=%q\n' "$preferred" "$preferred"
done
if ((count == 0)); then echo '  未偵測到相機。'; fi

printf '\n可能的手臂控制板（USB 串列裝置）\n'
count=0
for node in /dev/ttyUSB* /dev/ttyACM*; do
    [[ -c "$node" ]] || continue
    count=$((count+1))
    printf '\n%s\n' "$node"
    show_aliases "$node" /dev/serial/by-id/* /dev/serial/by-path/*
    serial=''
    if command -v udevadm >/dev/null; then
        serial=$(udevadm info -q property -n "$node" | sed -n 's/^ID_SERIAL_SHORT=//p')
    fi
    for role in LEADER FOLLOWER; do
        key=${role}_PORT
        if [[ "${!key:-}" -ef "$node" ]]; then printf '  目前配對：%s\n' "$role"; fi
    done
    if [[ -n "$serial" && "/dev/serial/by-id/usb-1a86_USB_Single_Serial_${serial}-if00" -ef "$node" ]]; then
        printf '  依手臂角色擇一複製：\n    LEADER_USB_ID=%q\n    FOLLOWER_USB_ID=%q\n' "$serial" "$serial"
    else
        printf '  USB 序號：%s；此裝置請直接設定對應 PORT 路徑。\n' "${serial:-未提供}"
        printf '    LEADER_PORT=%q\n    FOLLOWER_PORT=%q\n' "$preferred" "$preferred"
    fi
done
if ((count == 0)); then echo '  未偵測到 USB 串列控制板。'; fi
