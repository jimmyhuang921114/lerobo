#!/usr/bin/env bash
set -eo pipefail

VLA_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"

if [[ -f /opt/ros/humble/setup.bash ]]; then
    # Isaac Sim 5's installed ROS 2 Bridge is configured for Humble on this machine.
    source /opt/ros/humble/setup.bash
else
    echo "ROS 2 Humble was not found at /opt/ros/humble." >&2
    exit 1
fi

unset CONDA_PREFIX CONDA_DEFAULT_ENV CONDA_PROMPT_MODIFIER
source /home/jimmy/IsaacLab/env_isaaclab/bin/activate
export ROS_DISTRO=humble
export RMW_IMPLEMENTATION=rmw_cyclonedds_cpp
cd "$VLA_ROOT"
exec ./isaaclab.sh -p workspace/VLA/scripts/vla_scene.py --enable_cameras --device cpu "$@"
