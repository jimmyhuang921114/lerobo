"""Track half-open segment ranges within one uninterrupted LeRobot episode."""
import json
import os
from pathlib import Path


class Take:
    def __init__(self, prompts):
        self.prompts = prompts
        self.segments = []
        self.frames = 0

    @property
    def index(self):
        return len(self.segments)

    def mark(self):
        start = self.segments[-1]["end_frame_exclusive"] if self.segments else 0
        if start == self.frames or self.index >= len(self.prompts):
            return False
        self.segments.append(dict(start_frame=start, end_frame_exclusive=self.frames,
                                  prompt=self.prompts[self.index]))
        return True


def save_segments(root, episode_index, segments):
    path = Path(root) / "meta/segments.json"
    data = json.loads(path.read_text()) if path.exists() else {"episodes": []}
    if "episodes" not in data:
        data = {"episodes": [data]}
    if any(entry["episode_index"] == episode_index for entry in data["episodes"]):
        raise ValueError("Segment metadata already exists for this episode")
    data["episodes"].append({"episode_index": episode_index, "segments": segments})
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2))
    tmp.replace(path)


def valid_clip(path, length, fps, shape):
    if not path.exists():
        return False
    import av
    try:
        with av.open(str(path)) as container:
            stream = container.streams.video[0]
            return (stream.frames == length and [stream.height, stream.width] == shape[:2]
                    and stream.average_rate == fps and stream.start_time == 0)
    except (av.error.FFmpegError, IndexError, OSError):
        return False


def export_clips(root, segments, episode_index=0, episode=None):
    from tools.vla.groot import split_video
    info = json.loads((root / "meta/info.json").read_text())
    for key, feature in info["features"].items():
        if feature["dtype"] != "video":
            continue
        chunk = int(episode[f"videos/{key}/chunk_index"]) if episode is not None else 0
        file_index = int(episode[f"videos/{key}/file_index"]) if episode is not None else 0
        offset = float(episode[f"videos/{key}/from_timestamp"]) if episode is not None else 0
        src = root / info["video_path"].format(video_key=key, chunk_index=chunk, file_index=file_index)
        for i, seg in enumerate(segments, 1):
            a, b = seg["start_frame"], seg["end_frame_exclusive"]
            target = root / "clips" / f"episode_{episode_index:06d}" / f"segment_{i:03d}_{key.split('.')[-1]}.mp4"
            target.parent.mkdir(parents=True, exist_ok=True)
            if valid_clip(target, b-a, info["fps"], feature["shape"]):
                continue
            temp = target.with_suffix(".partial.mp4")
            temp.unlink(missing_ok=True)
            split_video(src, temp, offset + a / info["fps"], offset + b / info["fps"], b-a, info["fps"], feature["shape"], threads=2)
            temp.replace(target)
            if os.geteuid() == 0:
                owner = Path(__file__).stat()
                os.chown(target, owner.st_uid, owner.st_gid)


if __name__ == "__main__":
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    root = Path(sys.argv[1])
    import fcntl
    # Serialize exports so sessions cannot overwrite each other's partial files.
    export_lock = (root / "meta/clip-export.lock").open("a")
    fcntl.flock(export_lock, fcntl.LOCK_EX)
    os.nice(10)
    import pandas as pd
    data = json.loads((root / "meta/segments.json").read_text())
    episodes = pd.read_parquet(root / "meta/episodes").set_index("episode_index")
    for entry in data.get("episodes", [data]):
        index = entry["episode_index"]
        export_clips(root, entry["segments"], index, episodes.loc[index])
