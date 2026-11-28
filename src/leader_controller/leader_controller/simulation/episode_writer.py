"""Commit or discard right-arm demonstration episodes in LeRobot format."""

from lerobot.configs.video import RGBEncoderConfig
from lerobot.datasets import LeRobotDataset

from leader_controller.simulation.isaaclab_so101 import JOINTS


class EpisodeWriter:
    def __init__(self, root, repo_id, fps, task, *, official_defaults=False):
        self.root = root
        self.official_defaults = official_defaults
        self.repo_id = repo_id
        self.fps = fps
        self.task = task
        self.frames = 0
        self.saved = 0
        self._dataset = None

    def add(self, frame):
        if self._dataset is None:
            joints = {"dtype": "float32", "shape": (len(JOINTS),), "names": list(JOINTS)}
            rgb = {"dtype": "video", "shape": (480, 640, 3), "names": ["height", "width", "channels"]}
            self._dataset = LeRobotDataset.create(
                repo_id=self.repo_id,
                root=self.root,
                fps=self.fps,
                robot_type="isaaclab_so101_right",
                features={
                    "action": joints,
                    "observation.state": joints,
                    "observation.images.wrist": rgb,
                    "observation.images.table": rgb,
                },
                use_videos=True,
                rgb_encoder=RGBEncoderConfig() if self.official_defaults else RGBEncoderConfig(vcodec="h264"),
                image_writer_threads=8 if self.official_defaults else 2,
                encoder_threads=None if self.official_defaults else 2,
            )
        self._dataset.add_frame({**frame, "task": self.task})
        self.frames += 1

    def save(self):
        if not self.frames:
            raise ValueError("There are no frames to save.")
        self._dataset.save_episode(parallel_encoding=False)
        self.saved += 1
        self.frames = 0

    def discard(self):
        if self.frames:
            self._dataset.clear_episode_buffer(delete_images=True)
            self.frames = 0

    def close(self):
        if self._dataset is not None:
            self._dataset.finalize()
