#!/usr/bin/env bash
set -euo pipefail

vla_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd -P)
exec "${PYTHON:-python3}" "$vla_dir/tools/convert_lerobot_to_gr00t.py" "$@"
