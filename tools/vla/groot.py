"""Convert finalized Isaac Lab right-arm LeRobot v3 datasets to GR00T's v2 layout."""

import argparse
import json
import math
import shutil
import subprocess
from collections import defaultdict
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory


JOINTS = ["shoulder_pan", "shoulder_lift", "elbow_flex", "wrist_flex", "wrist_roll", "gripper"]
CAMERAS = {name: f"observation.images.{name}" for name in ("wrist", "table")}
ANNOTATION = "annotation.human.task_description"
DATA_PATH = "data/chunk-{episode_chunk:03d}/episode_{episode_index:06d}.parquet"
VIDEO_PATH = "videos/chunk-{episode_chunk:03d}/{video_key}/episode_{episode_index:06d}.mp4"


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def write_jsonl(path, records):
    with path.open("w", encoding="utf-8") as stream:
        for record in records:
            stream.write(json.dumps(record, ensure_ascii=False) + "\n")


def run_video_command(command):
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(f"{command[0]}: {result.stderr.strip()}")
    return result.stdout


def split_video(source, destination, start, end, length, fps, shape):
    # LeRobot v3 stores a half-open time interval per episode on a constant FPS grid.
    first_frame = round(start * fps)
    if (
        first_frame < 0
        or not math.isclose(start * fps, first_frame, abs_tol=1e-3)
        or not math.isclose(end * fps, first_frame + length, abs_tol=1e-3)
    ):
        raise ValueError(f"Video interval does not match {length} frames: {source} [{start}, {end})")
    destination.parent.mkdir(parents=True, exist_ok=True)
    # Accurate seek decodes across keyframes, so a new episode can start mid-GOP.
    run_video_command([
        "ffmpeg", "-v", "error", "-nostdin", "-ss", f"{first_frame / fps:.9f}",
        "-i", str(source), "-map", "0:v:0", "-an", "-frames:v", str(length),
        "-fps_mode", "passthrough", "-c:v", "libx264", "-preset", "fast",
        "-crf", "18", "-pix_fmt", "yuv420p", str(destination),
    ])
    probe = json.loads(run_video_command([
        "ffprobe", "-v", "error", "-select_streams", "v:0", "-count_frames",
        "-show_entries", "stream=nb_read_frames,width,height,avg_frame_rate,start_time",
        "-of", "json", str(destination),
    ]))["streams"][0]
    if (
        int(probe["nb_read_frames"]) != length
        or [probe["height"], probe["width"]] != shape[:2]
        or Fraction(probe["avg_frame_rate"]) != fps
        or float(probe["start_time"]) != 0
    ):
        raise ValueError(f"Unexpected video length, resolution or timing: {destination}: {probe}")


def validate_schema(info, cameras=CAMERAS):
    if info["codebase_version"] != "v3.0":
        raise ValueError("Expected a finalized LeRobot v3.0 dataset")
    features = info["features"]
    for key in ("observation.state", "action"):
        feature = features[key]
        if feature["shape"] != [len(JOINTS)] or feature["names"] not in (JOINTS, [name + ".pos" for name in JOINTS]):
            raise ValueError(f"{key} must use the right SO-101 joint order: {JOINTS}")
    video_keys = {key for key, value in features.items() if value["dtype"] == "video"}
    if video_keys != set(cameras.values()) or not info["video_path"]:
        raise ValueError(f"Expected these MP4 camera features: {list(cameras.values())}")
    if info["fps"] <= 0 or info["chunks_size"] <= 0:
        raise ValueError("FPS and chunks_size must be positive")


def convert_episode(table, offset, episode, tasks, fps, destination, parquet):
    index = episode["episode_index"]
    start, stop = episode["dataset_from_index"], episode["dataset_to_index"]
    length = episode["length"]
    frames = table.slice(start - offset, length)
    if (
        length <= 0 or stop - start != length or len(frames) != length
        or frames["index"].to_pylist() != list(range(start, stop))
        or frames["episode_index"].to_pylist() != [index] * length
        or frames["frame_index"].to_pylist() != list(range(length))
    ):
        raise ValueError(f"Inconsistent frame indices in episode {index}")
    if any(
        value is None or not math.isclose(value, frame / fps, abs_tol=1e-4, rel_tol=1e-7)
        for frame, value in enumerate(frames["timestamp"].to_pylist())
    ):
        raise ValueError(f"Inconsistent timestamps in episode {index}")
    if not set(frames["task_index"].to_pylist()).issubset(tasks):
        raise ValueError(f"Unknown task_index in episode {index}")
    for key in ("observation.state", "action"):
        if any(
            vector is None or len(vector) != len(JOINTS)
            or any(value is None or not math.isfinite(value) for value in vector)
            for vector in frames[key].to_pylist()
        ):
            raise ValueError(f"Invalid {key} values in episode {index}")
    frames = frames.append_column(ANNOTATION, frames["task_index"])
    destination.parent.mkdir(parents=True, exist_ok=True)
    parquet.write_table(frames, destination)


def convert(source, output, cameras=CAMERAS):
    import pyarrow.parquet as parquet

    info = json.loads((source / "meta/info.json").read_text(encoding="utf-8"))
    validate_schema(info, cameras)
    episodes = sorted(
        (row for path in (source / "meta/episodes").rglob("*.parquet")
         for row in parquet.read_table(path).to_pylist()),
        key=lambda row: row["episode_index"],
    )
    if not episodes or [row["episode_index"] for row in episodes] != list(range(info["total_episodes"])):
        raise ValueError("Episode metadata does not match meta/info.json")

    task_rows = parquet.read_table(source / "meta/tasks.parquet").to_pylist()
    tasks = {row["task_index"]: row["task"] for row in task_rows}
    if len(tasks) != len(task_rows) or len(tasks) != info["total_tasks"]:
        raise ValueError("Task metadata does not match meta/info.json")

    groups = defaultdict(list)
    frame_count = 0
    for episode in episodes:
        if episode["dataset_from_index"] != frame_count:
            raise ValueError(f"Non-contiguous dataset indices in episode {episode['episode_index']}")
        frame_count = episode["dataset_to_index"]
        groups[episode["data/chunk_index"], episode["data/file_index"]].append(episode)
    if frame_count != info["total_frames"]:
        raise ValueError("Frame metadata does not match meta/info.json")

    fps, chunks_size = info["fps"], info["chunks_size"]
    for (chunk_index, file_index), records in groups.items():
        table = parquet.read_table(source / info["data_path"].format(chunk_index=chunk_index, file_index=file_index))
        offset = records[0]["dataset_from_index"]
        if table.num_rows != sum(row["length"] for row in records):
            raise ValueError(f"Unexpected row count in data shard {chunk_index}/{file_index}")
        for episode in records:
            index = episode["episode_index"]
            location = {"episode_chunk": index // chunks_size, "episode_index": index}
            convert_episode(table, offset, episode, tasks, fps, output / DATA_PATH.format(**location), parquet)
            for key in cameras.values():
                prefix = f"videos/{key}/"
                video_source = source / info["video_path"].format(
                    video_key=key,
                    chunk_index=episode[prefix + "chunk_index"],
                    file_index=episode[prefix + "file_index"],
                )
                split_video(
                    video_source, output / VIDEO_PATH.format(video_key=key, **location),
                    episode[prefix + "from_timestamp"], episode[prefix + "to_timestamp"],
                    episode["length"], fps, info["features"][key]["shape"],
                )
            print(f"Converted episode {index + 1}/{len(episodes)}", flush=True)

    meta = output / "meta"
    meta.mkdir()
    write_jsonl(meta / "tasks.jsonl", (
        {"task_index": index, "task": task} for index, task in sorted(tasks.items())
    ))
    write_jsonl(meta / "episodes.jsonl", (
        {key: row[key] for key in ("episode_index", "tasks", "length")} for row in episodes
    ))
    stats_path = source / "meta/stats.json"
    if stats_path.is_file():
        shutil.copyfile(stats_path, meta / "stats.json")

    groups = {"single_arm": {"start": 0, "end": 5}, "gripper": {"start": 5, "end": 6}}
    write_json(meta / "modality.json", {
        "state": groups,
        "action": groups,
        "video": {name: {"original_key": key} for name, key in cameras.items()},
        "annotation": {ANNOTATION.removeprefix("annotation."): {"original_key": ANNOTATION}},
    })
    info.pop("data_files_size_in_mb", None)
    info.pop("video_files_size_in_mb", None)
    info["features"][ANNOTATION] = dict(info["features"]["task_index"])
    for key in cameras.values():
        info["features"][key]["info"].update({
            "video.codec": "h264", "video.pix_fmt": "yuv420p", "video.crf": 18, "video.preset": "fast",
        })
        for setting in ("video.g", "video.fast_decode", "video.video_backend", "video.extra_options"):
            info["features"][key]["info"].pop(setting, None)
    info.update(
        codebase_version="v2.1", data_path=DATA_PATH, video_path=VIDEO_PATH,
        total_chunks=math.ceil(len(episodes) / chunks_size), total_videos=len(episodes) * len(cameras),
    )
    write_json(meta / "info.json", info)


def export(source, output, cameras):
    if output.is_symlink() or output.exists() or output.resolve().is_relative_to(source.resolve()):
        raise ValueError("Output must be a new directory outside the source dataset")
    for executable in ("ffmpeg", "ffprobe"):
        if shutil.which(executable) is None:
            raise RuntimeError(f"Missing executable: {executable}")
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".gr00t-convert-", dir=output.parent) as temp:
        staging = Path(temp) / "dataset"
        convert(source, staging, cameras)
        # Directory creation reserves the output name without replacing existing datasets.
        output.mkdir()
        try:
            staging.rename(output)
        except OSError:
            output.rmdir()
            raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True, help="Finalized LeRobot v3 dataset directory")
    parser.add_argument("--output", type=Path, required=True, help="New GR00T dataset directory")
    parser.add_argument("--table-camera", default="table")
    parser.add_argument("--wrist-camera", default="wrist")
    args = parser.parse_args()
    cameras = {"table": "observation.images." + args.table_camera,
               "wrist": "observation.images." + args.wrist_camera}
    if len(set(cameras.values())) != 2:
        parser.error("Choose two different cameras")
    source, output = args.input.resolve(), args.output.resolve()
    try:
        export(source, args.output.absolute(), cameras)
    except (ImportError, OSError, RuntimeError, ValueError, KeyError) as error:
        parser.exit(1, f"Conversion failed: {error}\n")
    print(f"GR00T dataset: {output}")


if __name__ == "__main__":
    main()
