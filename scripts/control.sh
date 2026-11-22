#!/usr/bin/env bash
# Interactive entry point; all paths are resolved relative to this repository.
set -euo pipefail
workspace_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
mode=""
dry_run=false
for arg in "$@"; do
    case "$arg" in
        --dry-run) dry_run=true ;;
        -h|--help)
            cat <<'HELP'
Usage: bash scripts/control.sh [scene|sim|real|record|build] [--dry-run]
No mode: interactive menu. Ctrl+C stops the selected operation.
Environment:
  LEADER_PORT=/dev/ttyACM0  FOLLOWER_PORT=/dev/ttyACM1  ARM=right
  LEADER_CALIBRATION=calibration/my_so101_leader.json
  FOLLOWER_CALIBRATION=calibration/my_so101_follower.json
  ROS_DOMAIN_ID=65  CONTROL_FPS=40  SPEED_DEG_S=30  GRIPPER_PERCENT_S=30
  TASK='Your demonstrated task'  DATASET_ROOT=datasets/new_name
  RECORD_FPS=5  UI_PORT=8766
Calibration and dataset paths must be inside this repository (host paths).
scene: start Isaac Sim; sim/record: connect to a scene already running.
real: run both Leader and Follower in one container; does not record.
--dry-run: show command without accessing Docker or hardware.
HELP
            exit 0 ;;
        scene|sim|real|record|build)
            [[ -z "$mode" ]] || { echo "Specify only one mode." >&2; exit 2; }
            mode=$arg ;;
        *) echo "Unknown argument: $arg (use --help)" >&2; exit 2 ;;
    esac
done

prompt() {
    local variable=$1 label=$2 answer
    read -r -p "$label [${!variable}]: " answer
    if [[ -n "$answer" ]]; then printf -v "$variable" '%s' "$answer"; fi
}
: "${LEADER_PORT:=/dev/ttyACM0}" "${FOLLOWER_PORT:=/dev/ttyACM1}" "${ARM:=right}"
: "${LEADER_CALIBRATION:=calibration/my_so101_leader.json}"
: "${FOLLOWER_CALIBRATION:=calibration/my_so101_follower.json}"
: "${CONTROL_FPS:=40}" "${SPEED_DEG_S:=30}" "${GRIPPER_PERCENT_S:=30}"
: "${RECORD_FPS:=5}" "${UI_PORT:=8766}" "${TASK:=}"
: "${DATASET_ROOT:=datasets/right_$(date +%Y%m%d_%H%M%S_%N)}"
export ROS_DOMAIN_ID=${ROS_DOMAIN_ID:-65}

if [[ -z "$mode" ]]; then
    cat <<'MENU'
1) 開啟 Isaac Sim 場景（保持此終端開啟）
2) 模擬遙控（需先開場景）
3) 實體遙控（同時啟動 Leader + Follower；不錄製）
4) 模擬錄製 dashboard（需先開場景；限右臂）
5) 建置 Docker 環境
0) 離開
MENU
    read -r -p '選擇 [0-5]: ' choice
    case "$choice" in
        1) mode=scene ;; 2) mode=sim ;; 3) mode=real ;; 4) mode=record ;; 5) mode=build ;;
        0) exit 0 ;; *) echo '無效選項。' >&2; exit 2 ;;
    esac
    if [[ "$mode" == sim || "$mode" == real || "$mode" == record ]]; then
        prompt LEADER_PORT 'Leader USB 裝置'
        prompt LEADER_CALIBRATION 'Leader 校正檔（主機路徑）'
        if [[ "$mode" != record ]]; then prompt ARM '手臂 namespace（left/right）'; fi
    fi
    if [[ "$mode" == real ]]; then
        prompt FOLLOWER_PORT 'Follower USB 裝置'
        prompt FOLLOWER_CALIBRATION 'Follower 校正檔（主機路徑）'
    elif [[ "$mode" == record ]]; then
        prompt TASK '此次示範任務（必填）'
        prompt DATASET_ROOT '新資料集目錄（主機路徑）'
    fi
fi

fail() { echo "$*" >&2; exit 2; }
container_path() {
    local absolute relative
    if [[ "$1" == /* ]]; then absolute=$(realpath -m -- "$1");
    else absolute=$(realpath -m -- "$workspace_dir/$1"); fi
    relative=$(realpath -m --relative-to="$workspace_dir" -- "$absolute")
    [[ "$relative" != .. && "$relative" != ../* && "$relative" != . ]] || fail "路徑需位於專案內: $1"
    printf '/workspace/%s' "$relative"
}
check_calibration() {
    local path=$1
    [[ "$path" == /* ]] || path="$workspace_dir/$path"
    [[ "$path" == *.json && -f "$path" ]] || fail "找不到校正 JSON: $path"
}
command=(bash "$workspace_dir/docker/run.sh" env PYTHONPATH=/workspace/src/leader_controller python3)
case "$mode" in
    build) command=(bash "$workspace_dir/docker/build.sh") ;;
    scene) command=(bash "$workspace_dir/scripts/start_vla.sh") ;;
    sim|real|record)
        [[ "$ARM" == left || "$ARM" == right ]] || fail 'ARM 必須是 left 或 right。'
        leader_calibration=$(container_path "$LEADER_CALIBRATION")
        if ! $dry_run; then
            check_calibration "$LEADER_CALIBRATION"
            [[ -c "$LEADER_PORT" ]] || fail "找不到 Leader 裝置: $LEADER_PORT"
        fi
        case "$mode" in
            sim)
                echo '請先在另一終端啟動 Isaac Sim；此模式只發送控制指令。'
                command+=(-m leader_controller.leader_publisher --target sim --arm "$ARM"
                    --port "$LEADER_PORT" --calibration "$leader_calibration" --fps "$CONTROL_FPS") ;;
            real)
                follower_calibration=$(container_path "$FOLLOWER_CALIBRATION")
                [[ "$(realpath -m -- "$LEADER_PORT")" != "$(realpath -m -- "$FOLLOWER_PORT")" ]] || fail 'Leader 與 Follower 不可使用相同裝置。'
                if ! $dry_run; then
                    check_calibration "$FOLLOWER_CALIBRATION"
                    [[ -c "$FOLLOWER_PORT" ]] || fail "找不到 Follower 裝置: $FOLLOWER_PORT"
                fi
                command+=(/workspace/scripts/run_real_pair.py --leader-port "$LEADER_PORT"
                    --leader-calibration "$leader_calibration" --follower-port "$FOLLOWER_PORT"
                    --follower-calibration "$follower_calibration" --arm "$ARM" --fps "$CONTROL_FPS"
                    --speed-deg-s "$SPEED_DEG_S" --gripper-percent-s "$GRIPPER_PERCENT_S") ;;
            record)
                [[ "$ARM" == right ]] || fail '目前 dashboard 僅支援右臂，請設 ARM=right。'
                [[ -n "${TASK//[[:space:]]/}" ]] || fail '請設定 TASK 為此次示範的任務描述。'
                dataset=$(container_path "$DATASET_ROOT")
                [[ ! -e "$workspace_dir/${dataset#/workspace/}" ]] || fail '資料集目錄已存在，請使用新的 DATASET_ROOT。'
                echo "請先開啟 Isaac Sim。介面準備好後開啟 http://127.0.0.1:$UI_PORT/"
                command+=(-m leader_controller.record_isaaclab dashboard --port "$LEADER_PORT"
                    --calibration "$leader_calibration" --root "$dataset" --task "$TASK"
                    --control-fps "$CONTROL_FPS" --record-fps "$RECORD_FPS" --ui-port "$UI_PORT") ;;
        esac ;;
esac
printf 'ROS_DOMAIN_ID=%s\n' "$ROS_DOMAIN_ID"
printf '%q ' "${command[@]}"
printf '\n'
if $dry_run; then exit 0; fi
# Serialize launcher-managed Leader access, including dashboard and both targets.
if [[ "$mode" == sim || "$mode" == real || "$mode" == record ]]; then
    exec 9>"${XDG_RUNTIME_DIR:-/tmp}/lerobo-control-$(id -u).lock"
    flock -n 9 || fail '另一個 control.sh 遙控／錄製工作仍在執行，請先停止它。'
fi
exec "${command[@]}"
