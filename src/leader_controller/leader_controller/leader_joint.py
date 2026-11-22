import argparse
import math
import time
from pathlib import Path

from lerobot.teleoperators.so_leader import SO101Leader, SO101LeaderConfig


def main():
    parser = argparse.ArgumentParser(description="讀取 SO-101 主臂 tick 和關節位置")
    parser.add_argument("--port", required=True, help="need argument the port name")
    parser.add_argument(
        "--calibration",
        required=True,
        type=Path,
        help="主臂的 LeRobot 校正 JSON",
    )
    args = parser.parse_args()

    calibration_file = args.calibration
    if calibration_file.suffix != ".json" or not calibration_file.is_file():
        parser.error("--calibration lerobo JSON")

    leader = SO101Leader(
        SO101LeaderConfig(
            port=args.port,
            id=calibration_file.stem,
            calibration_dir=calibration_file.parent,
            use_degrees=True,
        )
    )


    bus = leader.bus
    bus.connect()
    try:
        if not bus.is_calibrated:
            raise SystemExit("calibration parameter is not same as arm setting,please check JSON。")

        for name, calibration in leader.calibration.items():
            if calibration.range_max <= calibration.range_min:
                raise SystemExit(f"{name} has the wrong path,check the file route")

        # 沿用 LeRobot 的角度換算。STS3215 的編碼器解析度為 4096。
        max_tick = bus.resolution("sts3215") - 1

        while True:
            ticks = bus.sync_read(
                "Present_Position",
                normalize=False,
                num_retry=2,
            )

            lines = ["--------------------------------------------"]
            for name, tick in ticks.items():
                calibration = leader.calibration[name]
                lower = calibration.range_min
                upper = calibration.range_max

                if name == "gripper":
                    bounded_tick = max(lower, min(upper, tick))
                    percent = 100 * (bounded_tick - lower) / (upper - lower)
                    lines.append(f"{name:14s} {tick:4d} ticks  {percent:6.1f}%")
                else:
                    zero_tick = (lower + upper) / 2
                    radians = (tick - zero_tick) * math.tau / max_tick
                    lines.append(f"{name:14s} {tick:4d} ticks  {radians:+.4f} rad")

            print("\n".join(lines), flush=True)
            time.sleep(0.1)

    except KeyboardInterrupt:
        pass
    finally:
        bus.disconnect(disable_torque=False)


if __name__ == "__main__":
    main()
