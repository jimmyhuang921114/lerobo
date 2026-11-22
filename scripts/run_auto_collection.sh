#!/usr/bin/env bash
set -euo pipefail

vla_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
repo_dir=$(cd -- "$vla_dir/../.." && pwd -P)
if [[ $# -lt 1 || ${1:-} == --help ]]; then
    echo "Usage: $0 RUN_NAME [Isaac Lab options, e.g. --episodes 3 --max-attempts 50 --seed 42]"
    exit "$(( $# == 0 ))"
fi
name=$1
shift
if [[ ! $name =~ ^[a-zA-Z0-9][a-zA-Z0-9_-]*$ ]]; then
    echo "RUN_NAME must contain only letters, digits, underscores, or hyphens." >&2
    exit 2
fi
for flag in "$@"; do
    case "$flag" in
        --spool*|--record-fps*) echo "The runner manages spool and FPS. Set VLA_RECORD_FPS to change FPS." >&2; exit 2 ;;
    esac
done

fps=${VLA_RECORD_FPS:-5}
output="$vla_dir/datasets"
mkdir -p "$output"
for path in "$output/$name" "$output/${name}_gr00t"; do
    if [[ -e $path || -L $path ]]; then
        echo "Output already exists: $path" >&2
        exit 1
    fi
done
work=$(mktemp -d "$output/.auto-$name.XXXXXX")
relative="datasets/${work##*/}"
trap 'echo "Pipeline stopped. Working directory: $work" >&2' ERR
if ! (
    unset CONDA_PREFIX CONDA_DEFAULT_ENV CONDA_PROMPT_MODIFIER
    source "${VLA_ISAAC_ENV:-/home/jimmy/IsaacLab/env_isaaclab}/bin/activate"
    cd "$repo_dir"
    ./isaaclab.sh -p "$vla_dir/scripts/collect_isaaclab_auto.py" --headless --enable_cameras --device cpu --rendering_mode performance \
        --spool "$work/episodes" --record-fps "$fps" "$@"
); then
    echo "Collection failed. Working directory: $work" >&2
    exit 1
fi

if [[ ! -f $work/episodes/complete ]]; then
    echo "Collection ended before reaching the requested count. Working directory: $work" >&2
    exit 1
fi

container=(docker run --rm --user "$(id -u):$(id -g)" --env HOME=/tmp
    --mount "type=bind,source=$vla_dir,target=/workspace" --workdir /workspace
    lerobot:feetech)
"${container[@]}" bash -c '
    export PYTHONPATH="/workspace/src/leader_controller${PYTHONPATH:+:$PYTHONPATH}"
    exec python3 scripts/collect_isaaclab_auto.py write-dataset "$@"
' _ --spool "/workspace/$relative/episodes" --root "/workspace/$relative/lerobot" --record-fps "$fps"
mv --no-clobber --no-target-directory -- "$work/lerobot" "$output/$name"
if [[ -e $work/lerobot ]]; then
    echo "Output already exists: $output/$name. Saved dataset: $work/lerobot" >&2
    exit 1
fi
"${container[@]}" bash scripts/convert_gr00t.sh --input "/workspace/datasets/$name" --output "/workspace/datasets/${name}_gr00t"
rm -r -- "$work"
