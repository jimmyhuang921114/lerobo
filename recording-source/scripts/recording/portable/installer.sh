#!/usr/bin/env bash
set -euo pipefail

if [[ $(uname -s) != Linux ]] || ! command -v python3 >/dev/null; then
    echo '需要 Linux 和 Python 3。' >&2
    exit 1
fi
if [[ $# -gt 1 || (${1:-} != "" && ${1:-} != --no-launch) ]]; then
    echo 'Usage: bash LeRobot-Recording-Linux.run [--no-launch]' >&2
    exit 2
fi

root="${XDG_DATA_HOME:-$HOME/.local/share}"
app="$root/lerobot-recording"
archive_line=$(awk '/^__LEROBOT_ARCHIVE__$/ { print NR + 1; exit }' "$0")
scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
tail -n "+$archive_line" "$0" | tar -xzf - -C "$scratch"
mkdir -p "$app/.runtime" "$root/applications"
exec 8>"$app/.runtime/portable-launch.lock"
if ! flock -n 8; then
    echo '請先正常結束錄製並關閉 LeRobot，再執行更新。' >&2
    exit 1
fi
cp -a -- "$scratch/app/." "$app/"
python3 - "$app" "$root/applications" <<'PY'
from pathlib import Path
import sys

app, applications = map(Path, sys.argv[1:])
launch = str(app / 'recording-launch.sh')
if '\n' in launch or '\r' in launch:
    raise SystemExit('Invalid app path')
quoted = ''.join('\\' + ch if ch in '\\"$`' else ch for ch in launch)
quoted = quoted.replace('\\', '\\\\').replace('%', '%%')
for filename, title, args, icon in (
    ('lerobot-recording.desktop', 'LeRobot 錄製程式', '', 'camera-video'),
    ('lerobot-calibration.desktop', 'LeRobot 手臂校正', ' --calibrate', 'preferences-system'),
):
    (applications / filename).write_text(
        f'[Desktop Entry]\nType=Application\nName={title}\n'
        f'Exec=/bin/bash "{quoted}"{args}\nTerminal=true\n'
        f'Icon={icon}\nCategories=Utility;\n',
        encoding='utf-8',
    )
PY
flock -u 8
exec 8>&-
echo "已安裝 LeRobot 錄製程式。資料集目錄：$app/datasets"
echo '之後可從應用程式選單搜尋「LeRobot 錄製程式」或「LeRobot 手臂校正」。'
if [[ ${1:-} != --no-launch ]]; then
    bash "$app/recording-launch.sh"
fi
exit 0
__LEROBOT_ARCHIVE__
