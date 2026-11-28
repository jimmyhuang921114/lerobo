"""Prepare a finalized SO-101 LeRobot dataset for a selected VLA."""
import argparse
import json
from pathlib import Path
import shlex
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
from convert_lerobot_to_gr00t import validate_schema


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", choices=["groot", "smolvla", "pi0", "pi05"])
    parser.add_argument("dataset", type=Path, help="Finalized LeRobot v3 directory")
    parser.add_argument("--table-camera", default="table", help="Dataset camera name for the table view")
    parser.add_argument("--wrist-camera", default="wrist", help="Dataset camera name for the wrist view")
    parser.add_argument("--output", type=Path, help="New GR00T directory or new training launcher file")
    args = parser.parse_args()
    source = args.dataset.resolve()
    cameras = {"table": "observation.images." + args.table_camera,
               "wrist": "observation.images." + args.wrist_camera}
    if args.table_camera == args.wrist_camera:
        parser.error("桌面和手腕必須選不同的相機")
    try:
        info = json.loads((source / "meta/info.json").read_text())
        available = [k for k, v in info["features"].items() if v["dtype"] == "video"]
        if set(cameras.values()) != set(available):
            parser.error(f"請用 --table-camera 和 --wrist-camera 指定實際視角。可用欄位：{available}")
        validate_schema(info, cameras)
        if info["total_episodes"] < 1 or not (source / "meta/tasks.parquet").is_file():
            parser.error("請選擇已完成並儲存回合的資料集")
        if args.target == "groot":
            output = args.output or source.with_name(source.name + "_gr00t")
            subprocess.run([sys.executable, str(ROOT / "tools/convert_lerobot_to_gr00t.py"),
                            "--input", str(source), "--output", str(output),
                            "--table-camera", args.table_camera, "--wrist-camera", args.wrist_camera], check=True)
            return
        stats = json.loads((source / "meta/stats.json").read_text())
        if args.target == "pi05" and any(not {"q01", "q99"} <= stats[k].keys()
                                         for k in ("action", "observation.state")):
            parser.error("π0.5 需要 observation.state 與 action 的 q01、q99 統計")
        keys = ("camera1", "camera2") if args.target == "smolvla" else ("base_0_rgb", "right_wrist_0_rgb")
        mapping = {cameras[role]: "observation.images." + key for role, key in zip(("table", "wrist"), keys)}
        command = ["lerobot-train", f"--policy.path=lerobot/{args.target}_base",
                   "--policy.push_to_hub=false", f"--dataset.repo_id=local/{source.name}",
                   f"--dataset.root={source}", "--rename_map=" + json.dumps(mapping, separators=(",", ":"))]
        output = (args.output or source.parent / f"{source.name}_{args.target}_train.sh").resolve()
        if output.is_relative_to(source):
            parser.error("請將啟動腳本輸出到資料集以外")
        output.parent.mkdir(parents=True, exist_ok=True)
        with output.open("x") as stream:
            stream.write('#!/usr/bin/env bash\nset -euo pipefail\nexec ' + shlex.join(command) + ' "$@"\n')
        print(f"訓練腳本：{output}\n資料集：{source}（{info['total_episodes']} 回合）")
    except (OSError, KeyError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"準備失敗：{error}\n")


if __name__ == "__main__":
    main()
