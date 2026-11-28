"""Export a finalized physical or simulated SO-101 dataset."""
import argparse
import os
from pathlib import Path

from vla import groot

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path)
    parser.add_argument("--target", choices=["all", "groot"], default="groot", help=argparse.SUPPRESS)
    parser.add_argument("--output-root", type=Path)
    parser.add_argument("--table-camera", default="table")
    parser.add_argument("--wrist-camera", default="wrist")
    args = parser.parse_args()
    if os.geteuid() == 0:
        parser.error("請以一般使用者執行；Docker 請指定 --user UID:GID")
    source = args.dataset.resolve()
    root = (args.output_root or source.parent / "vla_exports").resolve()
    cameras = {"table": "observation.images." + args.table_camera,
               "wrist": "observation.images." + args.wrist_camera}
    try:
        if root.is_relative_to(source) or len(set(cameras.values())) != 2:
            raise ValueError("輸出位置須在來源之外，兩個相機名稱須不同")
        output = root / "GR00T" / source.name
        groot.export(source, output, cameras)
        print(f"LeRobot 原始資料：{source}")
        print(f"GR00T 匯出：{output}")
    except (OSError, ImportError, KeyError, ValueError, RuntimeError) as error:
        parser.exit(1, f"轉換失敗：{error}\n")


if __name__ == "__main__":
    main()
