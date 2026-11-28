from .native import copy_dataset, write_launcher


def convert(source, destination, cameras):
    copy_dataset(source, destination)
    write_launcher(destination / "train.sh", "smolvla", source.name, cameras, ("camera1", "camera2"))
