"""Supervise the two real-arm ROS nodes in one container; stop both on exit."""

import argparse
import os
import signal
import subprocess
import sys
import time


def supervise(commands):
    children = []
    stopping = False

    def request_stop(signum, frame):
        nonlocal stopping
        stopping = True

    previous = {sig: signal.signal(sig, request_stop) for sig in (signal.SIGINT, signal.SIGTERM)}
    try:
        for command in commands:
            if stopping:
                break
            children.append(subprocess.Popen(command, start_new_session=True))
        while not stopping:
            for child in children:
                result = child.poll()
                if result is not None:
                    print(f"Control node exited ({result}); stopping both nodes.", flush=True)
                    return result if result > 0 else 1
            time.sleep(0.1)
        return 0
    finally:
        # Give each node time to disconnect normally (Follower attempts position hold).
        for child in children:
            if child.poll() is None:
                try:
                    os.killpg(child.pid, signal.SIGINT)
                except ProcessLookupError:
                    pass
        deadline = time.monotonic() + 10
        for child in children:
            try:
                child.wait(timeout=max(0.01, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                print("Node did not stop within 10 seconds; forcing exit. Check the arm manually.", flush=True)
                try:
                    os.killpg(child.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                child.wait()
        for sig, handler in previous.items():
            signal.signal(sig, handler)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--leader-port", required=True)
    parser.add_argument("--follower-port", required=True)
    parser.add_argument("--leader-calibration", required=True)
    parser.add_argument("--follower-calibration", required=True)
    parser.add_argument("--arm", choices=("left", "right"), default="right")
    parser.add_argument("--fps", type=int, default=40)
    parser.add_argument("--speed-deg-s", type=float, default=30)
    parser.add_argument("--gripper-percent-s", type=float, default=30)
    args = parser.parse_args()
    if os.path.realpath(args.leader_port) == os.path.realpath(args.follower_port):
        parser.error("Leader and Follower must use different serial devices")
    common = ["--arm", args.arm, "--fps", str(args.fps)]
    commands = [
        [sys.executable, "-m", "leader_controller.physical.follower_receiver",
         "--port", args.follower_port, "--calibration", args.follower_calibration,
         "--speed-deg-s", str(args.speed_deg_s), "--gripper-percent-s", str(args.gripper_percent_s), *common],
        [sys.executable, "-m", "leader_controller.common.leader_publisher", "--target", "real",
         "--port", args.leader_port, "--calibration", args.leader_calibration, *common],
    ]
    return supervise(commands)


if __name__ == "__main__":
    sys.exit(main())
