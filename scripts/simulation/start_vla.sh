#!/usr/bin/env bash
set -eo pipefail

workspace_dir=$(cd -- "$(dirname -- "$(realpath -- "${BASH_SOURCE[0]}")")/../.." && pwd -P)
isaaclab_root=${ISAACLAB_ROOT:-/home/jimmy/IsaacLab}
isaaclab_venv=${ISAACLAB_VENV:-$isaaclab_root/env_isaaclab}
ros_setup=${ROS_SETUP:-/opt/ros/humble/setup.bash}

for required in "$ros_setup" "$isaaclab_venv/bin/activate" "$isaaclab_root/isaaclab.sh"; do
    if [[ ! -f "$required" ]]; then
        echo "找不到 $required；請設定 ISAACLAB_ROOT、ISAACLAB_VENV 或 ROS_SETUP。" >&2
        exit 1
    fi
done
source "$ros_setup"
unset CONDA_PREFIX CONDA_DEFAULT_ENV CONDA_PROMPT_MODIFIER
source "$isaaclab_venv/bin/activate"
export RMW_IMPLEMENTATION=rmw_cyclonedds_cpp
export ROS_DOMAIN_ID=${ROS_DOMAIN_ID:-65}
cd "$isaaclab_root"
exec ./isaaclab.sh -p "$workspace_dir/scripts/simulation/vla_scene.py" --enable_cameras --device cpu "$@"
