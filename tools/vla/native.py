"""Portable LeRobot snapshot and local training launcher."""
import json
import shlex
import shutil


def write_launcher(path, model, dataset_name, cameras, keys):
    mapping = {cameras[role]: "observation.images." + key for role, key in zip(("table", "wrist"), keys)}
    flags = [f"--policy.path=lerobot/{model}_base", "--policy.push_to_hub=false",
             f"--dataset.repo_id=local/{dataset_name}", "--rename_map=" + json.dumps(mapping)]
    path.write_text('#!/usr/bin/env bash\nset -euo pipefail\n'
                    'dataset=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)\n'
                    + 'exec lerobot-train "--dataset.root=$dataset" ' + shlex.join(flags) + ' "$@"\n')
    path.chmod(0o755)


def copy_dataset(source, destination):
    shutil.copytree(source, destination)
