"""Publish one LeRobot episode from its confirmed, individually playable segments."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import numpy as np
from lerobot.datasets import LeRobotDataset
from lerobot.configs.video import RGBEncoderConfig


def publish_group(root, repo_id, expected_segments):
    root = Path(root)
    clips = LeRobotDataset(repo_id, root=root / "segments", video_backend="pyav", return_uint8=True)
    if clips.num_episodes != expected_segments:
        raise ValueError(f"Expected {expected_segments} segments; found {clips.num_episodes}")
    auto = {"index", "episode_index", "frame_index", "timestamp", "task_index"}
    features = {k: deepcopy(v) for k, v in clips.features.items() if k not in auto}
    for feature in features.values():
        feature.pop("info", None)
        feature["shape"] = tuple(feature["shape"])
    with TemporaryDirectory(dir=root.parent) as tmp:
        output = Path(tmp) / "group"
        dataset = LeRobotDataset.create(repo_id, root=output, fps=clips.fps, features=features,
                                        robot_type=clips.meta.robot_type, streaming_encoding=True,
                                        rgb_encoder=RGBEncoderConfig(vcodec="h264"), encoder_threads=2)
        for index in range(len(clips)):
            sample = clips[index]
            frame = {"task": sample["task"]}
            for key, feature in features.items():
                data = sample[key].numpy()
                if feature["dtype"] == "video":
                    data = np.ascontiguousarray(data.transpose(1, 2, 0))
                frame[key] = data
            dataset.add_frame(frame)
        dataset.save_episode()
        dataset.finalize()
        for entry in sorted(output.iterdir(), key=lambda p: p.name == "meta"):
            entry.rename(root / entry.name)
