#!/usr/bin/env bash
set -euo pipefail

app=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
port=${LEROBOT_RECORDING_PORT:-18766}
url="http://127.0.0.1:$port"
cd "$app"
mode=dashboard
if [[ ${1:-} == --calibrate ]]; then
    mode=calibrate
    shift
fi

open_browser() {
    if command -v xdg-open >/dev/null && [[ -n ${DISPLAY:-}${WAYLAND_DISPLAY:-} ]]; then
        xdg-open "$url" >/dev/null 2>&1 &
    fi
}

dashboard_ready() {
    python3 - "$url" <<'PY'
import sys
from urllib.request import urlopen

try:
    with urlopen(sys.argv[1], timeout=1) as response:
        if 'SO-101' in response.read().decode():
            sys.exit(0)
except OSError:
    pass
sys.exit(1)
PY
}

if ! command -v docker >/dev/null || ! docker info >/dev/null 2>&1; then
    echo '請先安裝並啟動 Docker Engine，確認目前帳號可以執行 docker info。' >&2
    if [[ -t 0 ]]; then read -r -p '按 Enter 關閉。' || true; fi
    exit 1
fi

mkdir -p .runtime
exec 9>.runtime/portable-launch.lock
if ! flock -n 9; then
    if [[ $mode == calibrate ]]; then
        echo '請先結束錄製並關閉 LeRobot，再開始校正。' >&2
        if [[ -t 0 ]]; then read -r -p '按 Enter 關閉。' || true; fi
        exit 1
    elif dashboard_ready; then
        open_browser
    else
        echo 'LeRobot 正在啟動，完成後會自動開啟錄製面板。'
    fi
    exit 0
fi

if [[ $mode == dashboard ]] && python3 - "$port" <<'PY'
import socket
import sys
with socket.socket() as sock:
    sys.exit(sock.connect_ex(('127.0.0.1', int(sys.argv[1]))))
PY
then
    echo "連接埠 $port 已被占用，請先關閉使用該連接埠的程式。" >&2
    if [[ -t 0 ]]; then read -r -p '按 Enter 關閉。' || true; fi
    exit 1
fi

if ! docker image inspect lerobot:recording-slim >/dev/null 2>&1; then
    echo '首次啟動，正在下載並建置錄製環境。'
    if ! ./docker/build-recording.sh; then
        if [[ -t 0 ]]; then read -r -p '建置失敗。按 Enter 關閉。' || true; fi
        exit 1
    fi
fi

if [[ $mode == calibrate ]]; then
    status=0
    LEROBOT_RECORDING_SLIM=1 ./scripts/recording/camera_entry.sh calibrate "$@" || status=$?
    if [[ -t 0 ]]; then read -r -p '按 Enter 關閉校正視窗。' || true; fi
    exit "$status"
fi

echo "錄製面板 $url"
echo '錄製結束時，請先在面板儲存並結束錄製，再關閉此視窗。'
(
    for ((attempt=0; attempt<30; attempt++)); do
        if dashboard_ready; then
            open_browser
            exit 0
        fi
        sleep 1
    done
) &
LEROBOT_RECORDING_SLIM=1 ./scripts/recording/open_recording_ui.sh --port "$port"
