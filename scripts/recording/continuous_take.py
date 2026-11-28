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


def export_clips(root, segments):
    from tools.vla.groot import split_video
    info = json.loads((root / "meta/info.json").read_text())
    for key, feature in info["features"].items():
        if feature["dtype"] != "video":
            continue
        src = root / info["video_path"].format(video_key=key, chunk_index=0, file_index=0)
        for i, seg in enumerate(segments, 1):
            a, b = seg["start_frame"], seg["end_frame_exclusive"]
            target = root / "clips" / f"segment_{i:03d}_{key.split('.')[-1]}.mp4"
            temp = target.with_suffix(".partial.mp4")
            split_video(src, temp, a / info["fps"], b / info["fps"], b-a, info["fps"], feature["shape"])
            temp.replace(target)
            if os.geteuid() == 0:
                owner = Path(__file__).stat()
                os.chown(target, owner.st_uid, owner.st_gid)


if __name__ == "__main__":
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    root = Path(sys.argv[1])
    export_clips(root, json.loads((root / "meta/segments.json").read_text())["segments"])
