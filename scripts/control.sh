#!/usr/bin/env bash
# Direct control entry point; all paths are resolved relative to this repository.
set -euo pipefail
workspace_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
mode=""
dry_run=false
for arg in "$@"; do
    case "$arg" in
        --dry-run) dry_run=true ;;
        -h|--help)
            cat <<'HELP'
Usage: bash scripts/control.sh [virtual|scene|sim|real|send|receive|calibrate|calibrate-leader|calibrate-follower|record|build] [--dry-run]
No mode: show usage. virtual: start Isaac Sim and simulate Leader motion. Ctrl+C stops the selected operation.
Environment:
  USB paths and calibration files default to configs/recording.env. ARM=right
  ROS_DOMAIN_ID=65  CONTROL_FPS=40  SPEED_DEG_S=30  GRIPPER_PERCENT_S=30
  TASK='Your demonstrated task'  DATASET_ROOT=datasets/new_name
  RECORD_FPS=30  UI_PORT=8766
Calibration and dataset paths must be inside this repository (host paths).
scene: start Isaac Sim; sim/record: connect to a scene already running.
send: publish Leader commands to the physical Follower topic.
calibrate: interactively calibrate both arms.
receive: start the physical Follower receiver only.
real: run both Leader and Follower in one container; does not record.
--dry-run: show command without accessing Docker or hardware.
HELP
            exit 0 ;;
        virtual|scene|sim|real|send|receive|calibrate|calibrate-leader|calibrate-follower|record|build)
            [[ -z "$mode" ]] || { echo "Specify only one mode." >&2; exit 2; }
            mode=$arg ;;
        *) echo "Unknown argument: $arg (use --help)" >&2; exit 2 ;;
    esac
done

config="$workspace_dir/configs/recording.env"
[[ -f "$config" ]] || config="$workspace_dir/configs/recording.env.example"
mapfile -t arm_defaults < <(
    source "$config"
    printf '%s\n' "$LEADER_PORT" "$FOLLOWER_PORT" \
        "${LEADER_CALIBRATION_DIR#/workspace/}/$LEADER_ID.json" \
        "${FOLLOWER_CALIBRATION_DIR#/workspace/}/$FOLLOWER_ID.json"
)
: "${LEADER_PORT:=${arm_defaults[0]}}" "${FOLLOWER_PORT:=${arm_defaults[1]}}" "${ARM:=right}"
: "${LEADER_CALIBRATION:=${arm_defaults[2]}}" "${FOLLOWER_CALIBRATION:=${arm_defaults[3]}}"
default_control_fps=40
if [[ "$mode" == record ]]; then default_control_fps=30; fi
: "${CONTROL_FPS:=$default_control_fps}" "${SPEED_DEG_S:=30}" "${GRIPPER_PERCENT_S:=30}"
: "${RECORD_FPS:=30}" "${UI_PORT:=8766}" "${TASK:=}"
: "${DATASET_ROOT:=datasets/right_$(date +%Y%m%d_%H%M%S_%N)}"
export ROS_DOMAIN_ID=${ROS_DOMAIN_ID:-65}

if [[ -z "$mode" ]]; then exec bash "${BASH_SOURCE[0]}" --help; fi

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
command=(bash "$workspace_dir/docker/run.sh" bash -c 'export PYTHONPATH="/workspace/src/leader_controller${PYTHONPATH:+:$PYTHONPATH}"; exec python3 "$@"' bash)
case "$mode" in
    calibrate) command=(bash "$workspace_dir/scripts/recording/camera_entry.sh" calibrate both) ;;
    calibrate-leader|calibrate-follower)
        command=(bash "$workspace_dir/scripts/recording/camera_entry.sh" calibrate "${mode#calibrate-}") ;;
    build) command=(bash "$workspace_dir/docker/build.sh") ;;
    scene) command=(bash "$workspace_dir/scripts/simulation/start_vla.sh") ;;
    receive)
        [[ "$ARM" == left || "$ARM" == right ]] || fail 'ARM 必須是 left 或 right。'
        follower_calibration=$(container_path "$FOLLOWER_CALIBRATION")
        if ! $dry_run; then
            check_calibration "$FOLLOWER_CALIBRATION"
            [[ -c "$FOLLOWER_PORT" ]] || fail "找不到 Follower 裝置: $FOLLOWER_PORT"
        fi
        command+=(-m leader_controller.physical.follower_receiver --arm "$ARM"
            --port "$FOLLOWER_PORT" --calibration "$follower_calibration" --fps "$CONTROL_FPS"
            --speed-deg-s "$SPEED_DEG_S" --gripper-percent-s "$GRIPPER_PERCENT_S") ;;
    sim|send|real|virtual|record)
        [[ "$ARM" == left || "$ARM" == right ]] || fail 'ARM 必須是 left 或 right。'
        leader_calibration=$(container_path "$LEADER_CALIBRATION")
        if ! $dry_run; then
            check_calibration "$LEADER_CALIBRATION"
            [[ -c "$LEADER_PORT" ]] || fail "找不到 Leader 裝置: $LEADER_PORT"
        fi
        case "$mode" in
            sim|virtual|send)
                target=real
                if [[ "$mode" != send ]]; then
                    target=sim
                    if [[ "$mode" == sim ]]; then echo '請先在另一終端啟動 Isaac Sim。'; fi
                fi
                command+=(-m leader_controller.common.leader_publisher --target "$target" --arm "$ARM"
                    --port "$LEADER_PORT" --calibration "$leader_calibration" --fps "$CONTROL_FPS")
                if [[ "$mode" == virtual ]]; then
                    command=(python3 "$workspace_dir/scripts/start_virtual.py" "$workspace_dir/scripts/simulation/start_vla.sh" "${command[@]}")
                fi ;;
            real)
                follower_calibration=$(container_path "$FOLLOWER_CALIBRATION")
                [[ "$(realpath -m -- "$LEADER_PORT")" != "$(realpath -m -- "$FOLLOWER_PORT")" ]] || fail 'Leader 與 Follower 不可使用相同裝置。'
                if ! $dry_run; then
                    check_calibration "$FOLLOWER_CALIBRATION"
                    [[ -c "$FOLLOWER_PORT" ]] || fail "找不到 Follower 裝置: $FOLLOWER_PORT"
                fi
                command+=(/workspace/scripts/physical/run_real_pair.py --leader-port "$LEADER_PORT"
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
if [[ "$mode" == sim || "$mode" == send || "$mode" == real || "$mode" == record || "$mode" == virtual || "$mode" == calibrate || "$mode" == calibrate-leader ]]; then
    exec 9>"${XDG_RUNTIME_DIR:-/tmp}/lerobo-control-$(id -u).lock"
    flock -n 9 || fail '另一個 control.sh 遙控／錄製工作仍在執行，請先停止它。'
fi
if [[ "$mode" == receive || "$mode" == real || "$mode" == calibrate || "$mode" == calibrate-follower ]]; then
    exec 8>"${XDG_RUNTIME_DIR:-/tmp}/lerobo-follower-$(id -u).lock"
    flock -n 8 || fail '另一個工作正在使用 Follower。'
fi
exec "${command[@]}"
