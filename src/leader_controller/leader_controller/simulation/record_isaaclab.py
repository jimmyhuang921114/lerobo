"""Record Isaac Lab using the standard recorder or the right-arm dashboard."""

import argparse
import math
import sys
import time
from pathlib import Path
from threading import Event, Lock, Thread

import cv2
from lerobot.teleoperators.so_leader import SO101Leader, SO101LeaderConfig

from leader_controller.simulation.episode_controls import EpisodeControls, start_dashboard
from leader_controller.simulation.episode_writer import EpisodeWriter
from leader_controller.simulation.isaaclab_so101 import IsaacLabSO101, IsaacLabSO101Config


def run_dashboard(argv):
    parser = argparse.ArgumentParser(description="Control and record the simulated right SO-101 arm.")
    parser.add_argument("--port", required=True, help="Physical SO-101 Leader serial device")
    parser.add_argument("--calibration", required=True, type=Path, help="Leader calibration JSON")
    parser.add_argument("--root", required=True, type=Path, help="New local LeRobot dataset directory")
    parser.add_argument("--task", required=True, help="Task description to store in the dataset")
    parser.add_argument("--control-fps", type=int, default=30)
    parser.add_argument("--record-fps", type=int, default=30)
    parser.add_argument("--max-episode-s", type=float, default=60.0)
    parser.add_argument("--ui-port", type=int, default=8765)
    parser.add_argument("--preview", action="store_true")
    parser.add_argument("--num-episodes", type=int, default=50)
    parser.add_argument("--reset-seconds", type=float, default=60)
    args = parser.parse_args(argv)
    if args.num_episodes < 1 or not math.isfinite(args.reset_seconds) or args.reset_seconds < 0:
        parser.error("Expected positive episode count and nonnegative reset time")
    if args.calibration.suffix != ".json" or not args.calibration.is_file():
        parser.error("--calibration must point to an existing Leader JSON")
    if args.root.exists():
        parser.error("--root must be a new dataset directory")
    if not 1 <= args.record_fps <= args.control_fps <= 100:
        parser.error("Expected 1 <= record-fps <= control-fps <= 100")
    if not math.isfinite(args.max_episode_s) or args.max_episode_s <= 0:
        parser.error("--max-episode-s must be positive and finite")
    if not 1024 <= args.ui_port <= 65535:
        parser.error("--ui-port must be between 1024 and 65535")

    leader = SO101Leader(SO101LeaderConfig(
        port=args.port, id=args.calibration.stem, calibration_dir=args.calibration.parent, use_degrees=True
    ))
    robot = IsaacLabSO101(IsaacLabSO101Config(
        arm="right", command_smoothing_s=0.035, command_rate_limit_deg_s=150.0, connection_timeout_s=30.0
    ))
    writer = EpisodeWriter(args.root, f"local/{args.root.name}", args.record_fps, args.task, official_defaults=True)
    controls = EpisodeControls()
    stop = Event()
    drive_lock = Lock()

    def drive():
        period = 1 / args.control_fps
        try:
            while not stop.is_set():
                started = time.monotonic()
                if drive_lock.acquire(blocking=False):
                    try:
                        robot.send_action(leader.get_action())
                    finally:
                        drive_lock.release()
                stop.wait(max(0.0, period - (time.monotonic() - started)))
        except Exception as error:
            controls.update(mode="error", message=f"遙控停止：{error}", complete=True)
            stop.set()

    # Verify the stored calibration before starting the Leader; a mismatch never triggers an interactive recalibration.
    leader.bus.connect()
    try:
        if not leader.bus.is_calibrated:
            raise RuntimeError("Leader 校正檔與馬達設定不符。")
    finally:
        leader.bus.disconnect(disable_torque=False)

    server = server_thread = driver = None
    try:
        robot.connect()
        leader.connect(calibrate=False)
        server, server_thread = start_dashboard(controls, args.ui_port)
        print(f"右臂錄製介面 http://127.0.0.1:{args.ui_port}/", flush=True)
        driver = Thread(target=drive, name="right-arm-control")
        driver.start()
        _run_episode_loop(robot, writer, controls, stop, drive_lock, args)
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        if driver is not None:
            driver.join()
        if server is not None:
            server.shutdown()
            server.server_close()
            server_thread.join()
        try:
            writer.discard()
        finally:
            try:
                writer.close()
            finally:
                robot.disconnect()
                if leader.bus.is_connected:
                    leader.disconnect()


def _run_episode_loop(robot, writer, controls, stop, drive_lock, args):
    previous_receipts = (0.0, 0.0)
    preview_receipts = {}
    started_at = next_capture = next_preview = 0.0
    resume_at = time.monotonic()
    while True:
        now = time.monotonic()
        action = None if controls.commands.empty() else controls.commands.get_nowait()
        if action == "quit":
            return
        if stop.is_set():
            time.sleep(0.03)
            continue
        if action is None and controls.mode == "recording" and now - started_at >= args.max_episode_s:
            if not writer.frames:
                raise RuntimeError("整段示範沒有收到相機資料。")
            action = "save"
        if action is None and controls.mode == "idle" and now >= resume_at:
            action = "toggle"
        if action == "toggle":
            if controls.mode == "idle":
                started_at = next_capture = now
                previous_receipts = (0.0, 0.0)
                controls.update(mode="recording", message="正在錄製右臂示範。", frames=0, complete=True)
            else:
                _finish_recording(writer, controls)
        elif action == "save":
            controls.update(mode="saving", message="正在編碼並保留本段。", complete=True)
            try:
                writer.save()
            except Exception as error:
                stop.set()
                controls.update(mode="error", message=f"儲存失敗：{error}")
                continue
            if writer.saved >= args.num_episodes:
                return
            resume_at = time.monotonic() + args.reset_seconds
            controls.update(mode="idle", frames=0, saved=writer.saved, message="已保留本段。")
        elif action == "discard":
            writer.discard()
            controls.update(mode="idle", frames=0, message="已丟棄本段。", complete=True)
        elif action in ("reset", "random_reset"):
            randomize = action == "random_reset"
            message = "正在隨機擺放藥局物品。" if randomize else "正在重置右臂和桌面物件。"
            controls.update(mode="resetting", message=message, complete=True)
            try:
                with drive_lock:
                    robot.reset_scene(randomize=randomize)
            except Exception as error:
                stop.set()
                controls.update(mode="error", message=f"重置失敗，遙控已暫停：{error}")
                continue
            message = "藥局物品已在右臂前方重新擺放。" if randomize else "場景已重置，右臂已平順接回 Leader。"
            controls.update(mode="idle", message=message)

        if controls.mode == "recording":
            if now >= next_capture:
                sample = robot.capture_record_sample(previous_receipts, started_at)
                if sample is not None:
                    previous_receipts, frame = sample
                    writer.add(frame)
                    controls.update(frames=writer.frames)
                    next_capture = max(next_capture + 1 / args.record_fps, now)

        if args.preview and now >= next_preview and controls.mode not in ("review", "saving"):
            next_preview = now + 0.12
            for key in robot.cameras:
                preview = robot.latest_preview(key)
                if preview is None or preview[0] == preview_receipts.get(key):
                    continue
                receipt, message = preview
                rgb = robot._image_array(message)
                success, jpeg = cv2.imencode(".jpg", cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR), [cv2.IMWRITE_JPEG_QUALITY, 78])
                if success:
                    controls.preview(key, receipt, jpeg.tobytes())
                    preview_receipts[key] = receipt
        time.sleep(0.01)


def _finish_recording(writer, controls):
    if writer.frames:
        controls.update(mode="review", message="保留 (Y) 或丟棄 (N) 本段。", complete=True)
    else:
        controls.update(mode="idle", message="本段沒有收到可用影格。", complete=True)


def main():
    if sys.argv[1:2] == ["dashboard"]:
        run_dashboard(sys.argv[2:])
    else:
        from lerobot.scripts.lerobot_record import main as record_main

        record_main()


if __name__ == "__main__":
    main()
