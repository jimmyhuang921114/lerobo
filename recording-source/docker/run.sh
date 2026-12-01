#!/usr/bin/env bash
set -euo pipefail

# 取得路徑
script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
workspace_dir=$(cd -- "$script_dir/.." && pwd -P)

# Docker 參數
docker_args=(
    --rm -i
    --user work

    # 完整硬體存取權限
    --privileged

    # 掛載所有主機裝置
    -v /dev:/dev

    # 使用主機網路
    --network host
    --env ROS_DOMAIN_ID

    # 共用 IPC
    --ipc host

    # 掛載工作空間
    --mount "type=bind,source=$workspace_dir,target=/workspace"

    # 設定工作目錄
    --workdir /workspace
)

if [[ -t 0 && -t 1 ]]; then
    docker_args+=(--tty)
fi

# 保留主機 dialout 群組的 GID，讓容器的一般使用者可讀取串列埠。
if dialout_entry=$(getent group dialout); then
    IFS=: read -r _ _ dialout_gid _ <<< "$dialout_entry"
    docker_args+=(--group-add "$dialout_gid")
fi

# 掛載 udev 資訊（若存在）
if [[ -d /run/udev ]]; then
    docker_args+=(
        -v /run/udev:/run/udev:ro
    )
fi

docker_args+=(--env PYTHONPATH=/workspace/src/lerobot/src)

image=lerobot:feetech
if [[ ${LEROBOT_RECORDING_SLIM:-0} == 1 ]]; then
    image=lerobot:recording-slim
    if video_entry=$(getent group video); then
        IFS=: read -r _ _ video_gid _ <<< "$video_entry"
        docker_args+=(--group-add "$video_gid")
    fi
else
    docker_args+=(--runtime=nvidia --gpus all --env NVIDIA_DRIVER_CAPABILITIES=all)
fi

# 啟動 Docker
exec docker run \
    "${docker_args[@]}" \
    "$image" "$@"
