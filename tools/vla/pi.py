import json

from .native import copy_dataset, write_launcher


def convert(source, destination, cameras, model="pi0"):
    if model == "pi05":
        stats = json.loads((source / "meta/stats.json").read_text())
        if any(not {"q01", "q99"} <= stats[key].keys() for key in ("action", "observation.state")):
            raise ValueError("π0.5 需要 action 與 observation.state 的 q01、q99 統計")
    copy_dataset(source, destination)
    write_launcher(destination / "train.sh", model, source.name, cameras, ("base_0_rgb", "right_wrist_0_rgb"))
