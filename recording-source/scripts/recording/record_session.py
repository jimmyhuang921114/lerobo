"""Dashboard-managed LeRobot recorder with manual episode boundaries."""
import inspect
import json
import math
import os
from pathlib import Path
import sys
import subprocess
import threading
import time


JOINTS = ("shoulder_pan", "shoulder_lift", "elbow_flex", "wrist_flex", "wrist_roll", "gripper")


class MotionStartDetector:
    """Compare live Leader joints with their position when the episode became ready."""

    def __init__(self, threshold):
        if not math.isfinite(threshold) or threshold <= 0:
            raise ValueError("RECORDING_START_MOTION_THRESHOLD must be positive and finite")
        self.threshold = threshold
        self.reference = None

    def update(self, action):
        values = tuple(float(action[f"{joint}.pos"]) for joint in JOINTS)
        if not all(map(math.isfinite, values)):
            return False
        if self.reference is None:
            self.reference = values
            return False
        return any(abs(value - reference) >= self.threshold
                   for value, reference in zip(values, self.reference, strict=True))


def consume_cut_request(path, episode, segment):
    if not path.exists():
        return False, None
    text = path.read_text()
    path.unlink(missing_ok=True)
    if not text.strip():
        return True, None  # Compatibility with existing local marker producers.
    try:
        request = json.loads(text)
        if request.get('episode') == episode and request.get('segment') == segment:
            return True, None
    except (ValueError, AttributeError):
        pass
    return False, '小節已經切換；這次切段指令未套用到下一小節。'


def preview_observation(observation):
    """Keep table-camera detail; letterbox wrist preview without changing dataset images."""
    import cv2

    preview = observation.copy()
    for key in ("table", "wrist"):
        image = observation.get(key)
        if image is None:
            continue
        # Send full-resolution overview images so enlarging the viewer retains detail.
        if key == "table":
            continue
        height, width = image.shape[:2]
        scale = min(640 / width, 480 / height, 1)
        if scale < 1:
            size = (max(1, round(width * scale)), max(1, round(height * scale)))
            image = cv2.resize(image, size, interpolation=cv2.INTER_AREA)
        height, width = image.shape[:2]
        top, left = (480 - height) // 2, (640 - width) // 2
        preview[key] = cv2.copyMakeBorder(
            image, top, 480 - height - top, left, 640 - width - left,
            cv2.BORDER_CONSTANT, value=(0, 0, 0))
    return preview


def run():
    import draccus
    from lerobot.scripts import lerobot_record as recorder
    from lerobot.datasets.lerobot_dataset import LeRobotDataset

    if not os.environ.get("LEROBOT_STOP_FILE"):
        return recorder.record()

    config = draccus.parse(config_class=recorder.RecordConfig, args=sys.argv[1:])
    manual = os.environ.get("LEROBOT_MANUAL_EPISODES") == "1"
    prompts = json.loads(os.environ.get("LEROBOT_SEGMENT_PROMPTS", "[]"))
    grouped = bool(prompts)
    take = None
    approved = False
    if grouped:
        group_root = Path(config.dataset.root)
        from continuous_take import Take
        group_root.parent.mkdir(parents=True, exist_ok=True)
        # Keep one dataset open across approved takes; save_episode appends each take.
        config.dataset.num_episodes = 1_000_000
        take = Take(prompts)
    segment_index = 0
    stop_file = Path(os.environ["LEROBOT_STOP_FILE"])
    state_file = Path(os.environ["LEROBOT_STATUS_FILE"])
    start_file = Path(os.environ.get("LEROBOT_EPISODE_START_FILE", state_file.with_name("episode-start")))
    episode_stop_file = Path(os.environ.get("LEROBOT_EPISODE_STOP_FILE", state_file.with_name("episode-stop")))
    finish_file = Path(os.environ.get("LEROBOT_FINISH_FILE", state_file.with_name("dataset-finish")))
    discard_file = state_file.with_name("dashboard-discard")
    guard = threading.RLock()
    events = {"exit_early": False, "rerecord_episode": False, "stop_recording": False}
    state = {
        "phase": "initializing", "completed": 0, "frames": 0,
        "total": config.dataset.num_episodes, "phase_started": time.time(),
        "joints": list(JOINTS), "history": [],
    }
    shutdown = threading.Event()
    manual_state = {"pending_start": False, "skip_save": False}
    saved_buffer = {"dataset": None}
    from recording_worker import RecordingWorker
    start_motion_threshold = float(os.environ.get("RECORDING_START_MOTION_THRESHOLD", "0.6"))
    start_detector = MotionStartDetector(start_motion_threshold)
    recording_worker = RecordingWorker(capacity=32)
    control_call = None

    def publish(**updates):
        with guard:
            state.update(updates)
            temp = state_file.with_suffix(".tmp")
            temp.write_text(json.dumps(state, ensure_ascii=False))
            temp.replace(state_file)

    autofocus_segment = int(os.environ.get("TABLE_CAMERA_AUTOFOCUS_SEGMENT", "0"))
    focus_mode = None
    region_focus = None
    center_region_enabled = os.environ.get("TABLE_CAMERA_CENTER_AUTOFOCUS", "0") == "1"
    if not center_region_enabled:
        autofocus_segment = 0
        state["focus_status"] = "中央框僅作定位參考；錄製期間不自動調焦"
    center_focus_initialized = False
    center_region = (0.35, 0.30, 0.30, 0.40)

    def apply_focus(index):
        nonlocal focus_mode, region_focus
        if center_region_enabled or not autofocus_segment:
            return
        autofocus = index is not None and index + 1 == autofocus_segment
        if autofocus == focus_mode:
            return
        from segment_focus import set_table_focus, RegionFocus
        try:
            device = os.environ["TABLE_CAMERA_DEVICE"]
            desktop = int(os.environ["TABLE_CAMERA_FOCUS"])
            region = os.environ.get("TABLE_CAMERA_FOCUS_REGION", "")
            region_focus = None
            if autofocus and region:
                def move(position):
                    set_table_focus(device, autofocus=False, desktop_position=position)
                move(desktop)
                region_focus = RegionFocus([float(v) for v in region.split(",")], move, desktop)
            else:
                set_table_focus(device, autofocus=autofocus, desktop_position=desktop)
            focus_mode = autofocus
        except OSError as exc:
            print(f"Table camera focus change failed: {exc}", flush=True)

    def live_slice(args, kwargs, *, observe_leader=None):
        slice_kwargs = dict(kwargs)
        slice_kwargs["dataset"] = None
        slice_kwargs["control_time_s"] = 0.05
        slice_kwargs.pop("timer", None)
        if observe_leader is not None:
            processor = slice_kwargs["teleop_action_processor"]

            def sample_leader(pair):
                observe_leader(pair[0])
                return processor(pair)

            slice_kwargs["teleop_action_processor"] = sample_leader
        events["exit_early"] = False
        original_loop(*args, **slice_kwargs)

    def wait_for_manual_event(args, kwargs, *, recording_wait):
        start_detector.reference = None
        moved = False

        def observe_leader(action):
            nonlocal moved
            if start_detector.update(action):
                moved = True
                events["exit_early"] = True

        while not shutdown.is_set():
            # The watcher may consume the finish marker first and set this event.
            if events["stop_recording"]:
                return "finish"
            if finish_file.exists():
                finish_file.unlink(missing_ok=True)
                events["stop_recording"] = True
                events["exit_early"] = True
                publish(phase="finishing", phase_started=time.time())
                return "finish"
            if moved or start_file.exists():
                start_file.unlink(missing_ok=True)
                events["exit_early"] = False
                manual_state["pending_start"] = True
                if recording_wait:
                    manual_state["pending_start"] = False
                return "start"
            publish(phase="waiting", phase_started=state.get("phase_started", time.time()))
            live_slice(args, kwargs, observe_leader=observe_leader)
        return "finish"

    def watch():
        if grouped:
            return
        while not shutdown.wait(0.05):
            if finish_file.with_suffix(".discard").exists():
                finish_file.with_suffix(".discard").unlink(missing_ok=True)
                events.update(rerecord_episode=True, stop_recording=True, exit_early=True)
                publish(phase="discarding", phase_started=time.time())
                return
            if finish_file.exists():
                finish_file.unlink(missing_ok=True)
                events["stop_recording"] = True
                events["exit_early"] = True
                publish(phase="saving" if state.get("phase") == "recording" else "finishing",
                        phase_started=time.time())
            elif not manual and start_file.exists() and state["phase"] == "resetting":
                start_file.unlink(missing_ok=True)
                events["exit_early"] = True
            elif discard_file.exists() and state.get("phase") == "recording":
                publish(phase="discarding", phase_started=time.time())
                events["rerecord_episode"] = True
                events["exit_early"] = True
                discard_file.unlink(missing_ok=True)
            elif episode_stop_file.exists():
                episode_stop_file.unlink(missing_ok=True)
                if state.get("phase") == "recording":
                    events["exit_early"] = True
                    publish(phase="saving", phase_started=time.time())
            if stop_file.exists() and not manual and (state["frames"] > 0 or state["phase"] == "resetting"):
                events["stop_recording"] = True
                events["exit_early"] = True

    class Listener:
        def stop(self):
            shutdown.set()

    original_loop = recorder.record_loop
    original_visualization = recorder.log_visualization_data
    original_add = LeRobotDataset.add_frame
    original_save = LeRobotDataset.save_episode
    original_clear = LeRobotDataset.clear_episode_buffer
    original_finalize = LeRobotDataset.finalize
    visualization_state = {"last": 0.0}

    blueprint_sent = False

    def process_visualization(*args, **kwargs):
        nonlocal blueprint_sent, region_focus, center_focus_initialized
        observation = kwargs.get("observation")
        if observation is not None and observation.get("table") is not None:
            image = observation["table"]
            if center_region_enabled and not center_focus_initialized:
                center_focus_initialized = True
                from segment_focus import set_table_focus, RegionFocus
                try:
                    desktop = int(os.environ.get("TABLE_CAMERA_FOCUS", "20"))
                    def move(position):
                        set_table_focus(os.environ["TABLE_CAMERA_DEVICE"],
                                        autofocus=False, desktop_position=position)
                    move(desktop)
                    region_focus = RegionFocus(center_region, move, desktop)
                except (OSError, ValueError) as exc:
                    publish(focus_status=f"對焦失敗：{exc}")
            if center_region_enabled and region_focus is not None:
                try:
                    region_focus.update(image, time.monotonic())
                    message = (f"已鎖定焦點 {region_focus.position}；清晰度下降時重新對焦"
                               if region_focus.baseline is not None else "中央框對焦中，請保持藥品位置")
                    if state.get("focus_status") != message:
                        publish(focus_status=message)
                except (OSError, ValueError) as exc:
                    region_focus = None
                    publish(focus_status=f"對焦失敗：{exc}")
        if not blueprint_sent:
            import rerun as rr
            import rerun.blueprint as rrb

            cameras = rrb.Horizontal(*(
                rrb.Spatial2DView(name=name, origin=f"/observation.{name}")
                for name in ("table", "wrist")
            ))
            curves = [
                rrb.TimeSeriesView(name=joint, contents=[
                    f"/action.{joint}.pos", f"/observation.{joint}.pos"
                ]) for joint in JOINTS
            ]
            layout = rrb.Vertical(cameras, rrb.Horizontal(*curves[:3]),
                                  rrb.Horizontal(*curves[3:]), row_shares=[2, 1, 1])
            rr.send_blueprint(rrb.Blueprint(layout, collapse_panels=True))
            blueprint_sent = True
        if observation is not None and observation.get("table") is not None:
            import rerun as rr
            height, width = observation["table"].shape[:2]
            x, y, w, h = center_region
            rr.log("observation.table/focus_region", rr.Boxes2D(
                mins=[[x * width, y * height]], sizes=[[w * width, h * height]],
                colors=[[115, 234, 211]], labels=["Target"] ))
        # Keep the operator preview useful without encoding and sending both camera
        # images on every 30 Hz control tick. Dataset capture remains full-rate.
        now = time.monotonic()
        if now - visualization_state["last"] >= 1 / 10:
            visualization_state["last"] = now
            if kwargs.get("observation") is not None:
                kwargs["observation"] = preview_observation(kwargs["observation"])
            return original_visualization(*args, **kwargs)

    def loop(*args, **kwargs):
        nonlocal take, approved, control_call
        control_call = (args, dict(kwargs))
        dataset = kwargs.get("dataset")
        if grouped:
            if dataset is None:
                return
            take = Take(prompts)
            approved = False
            state["command_error"] = ""
            events["exit_early"] = False
            episode_stop_file.unlink(missing_ok=True)
            apply_focus(None)
            publish(phase="waiting", segment=0, frames=0, completed=dataset.num_episodes, phase_started=time.time())
            start_detector.reference = None
            kwargs["control_time_s"] = float("inf")
            try:
                original_loop(*args, **kwargs)
            finally:
                apply_focus(None)
            if events["rerecord_episode"] or events["stop_recording"]:
                return
            publish(phase="review", phase_started=time.time())
            while not shutdown.is_set():
                if discard_file.exists() or finish_file.with_suffix(".discard").exists():
                    events["stop_recording"] = finish_file.with_suffix(".discard").exists()
                    events["rerecord_episode"] = True
                    discard_file.unlink(missing_ok=True)
                    finish_file.with_suffix(".discard").unlink(missing_ok=True)
                    return
                if finish_file.exists():
                    finish_file.unlink()
                    approved = True
                    publish(phase="saving", phase_started=time.time())
                    return
                live_slice(args, kwargs)
            return
        if prompts or not manual:
            if dataset is None:
                return
            publish(phase="waiting", segment=segment_index if prompts else None,
                    completed=0 if grouped else dataset.num_episodes, frames=0, phase_started=time.time())
            if wait_for_manual_event(args, kwargs, recording_wait=True) != "start":
                return
            if prompts:
                kwargs["single_task"] = prompts[segment_index]
            kwargs["control_time_s"] = float("inf")
            publish(phase="recording", segment=segment_index if prompts else None, frames=0, phase_started=time.time())
            return original_loop(*args, **kwargs)
        if dataset is None:
            if events["rerecord_episode"]:
                # Native recorder clears the buffer and restarts the same episode.
                saved_buffer["dataset"] = None
                publish(frames=0)
                return None
            # Save the just-finished episode before waiting, so each stop is durable
            # immediately and the next episode can be started independently.
            if saved_buffer["dataset"] is not None:
                publish(phase="saving", phase_started=time.time())
                saved_dataset = saved_buffer["dataset"]
                await_write(recording_worker.submit(original_save, saved_dataset))
                saved_buffer["dataset"] = None
                manual_state["skip_save"] = True
                publish(completed=saved_dataset.num_episodes, frames=0,
                        phase="waiting", phase_started=time.time())
            wait_for_manual_event(args, kwargs, recording_wait=False)
            return None

        if config.resume and not state["completed"]:
            publish(completed=dataset.num_episodes)
        if not manual_state["pending_start"]:
            result = wait_for_manual_event(args, kwargs, recording_wait=True)
            if result == "finish":
                return None
        manual_state["pending_start"] = False
        publish(phase="recording", frames=0, phase_started=time.time())
        saved_buffer["dataset"] = dataset
        # Manual episodes end only when the operator presses Stop; the value in the
        # ordinary LeRobot config is only a required parser field.
        kwargs["control_time_s"] = float("inf")
        return original_loop(*args, **kwargs)

    def add_frame(dataset, frame):
        nonlocal region_focus
        if grouped and state["phase"] == "waiting":
            if finish_file.exists():
                finish_file.unlink(missing_ok=True)
                events.update(stop_recording=True, exit_early=True)
                publish(phase="finishing", phase_started=time.time())
                return

            names = dataset.features["action"]["names"]
            leader = dict(zip(names, frame["action"], strict=True))
            if not (start_file.exists() or start_detector.update(leader)):
                return

            start_file.unlink(missing_ok=True)
            apply_focus(0)
            # The frame that detects motion is also the first frame written.
            publish(phase="recording", phase_started=time.time())

        if region_focus is not None and not center_region_enabled:
            try:
                region_focus.update(frame["observation.images.table"], time.monotonic())
            except OSError as exc:
                print(f"Table camera ROI focus unavailable: {exc}", flush=True)
                region_focus = None
        latest = {}
        for role, key in (("leader", "action"), ("follower", "observation.state")):
            names = dataset.features[key]["names"]
            latest[role] = {name.removesuffix(".pos"): float(value)
                            for name, value in zip(names, frame[key])}
        if grouped:
            frame["task"] = prompts[take.index]
        # Copy the frame before handing it to the writer: camera buffers may be reused.
        import numpy as np
        queued = {key: value.copy() if isinstance(value, (np.ndarray, list, dict)) else value
                  for key, value in frame.items()}
        recording_worker.frame(original_add, dataset, queued)
        result = None
        if grouped:
            take.frames += 1
            manual_cut, command_error = consume_cut_request(episode_stop_file, state['completed'], take.index)
            if command_error:
                publish(command_error=command_error)
            if discard_file.exists() or finish_file.with_suffix(".discard").exists():
                events.update(exit_early=True, rerecord_episode=True,
                              stop_recording=finish_file.with_suffix(".discard").exists())
                discard_file.unlink(missing_ok=True)
                finish_file.with_suffix(".discard").unlink(missing_ok=True)
                episode_stop_file.unlink(missing_ok=True)
                publish(phase="discarding")
            elif manual_cut and take.mark():
                if take.index == len(prompts):
                    events["exit_early"] = True
                    publish(phase="marking")
                else:
                    apply_focus(take.index)
                    publish(segment=take.index)
        with guard:
            state["latest"] = latest
            state["frames"] += 1
            if state["frames"] == 1 or state["frames"] % 5 == 0:
                publish()
        return result

    def await_write(future, *, keep_control=True):
        while not future.done():
            if keep_control and control_call is not None and not shutdown.is_set():
                live_slice(*control_call)
            else:
                time.sleep(0.005)
        return future.result()

    def clear_episode_buffer(dataset, *args, **kwargs):
        if threading.current_thread() is recording_worker.thread:
            return original_clear(dataset, *args, **kwargs)
        # Clear only after all queued writes for the discarded take have completed.
        return await_write(recording_worker.submit(original_clear, dataset, *args, **kwargs))

    def finalize(dataset, *args, **kwargs):
        if threading.current_thread() is recording_worker.thread:
            return original_finalize(dataset, *args, **kwargs)
        # Native recorder disconnects motors after finalization; never start control here.
        return await_write(recording_worker.submit(original_finalize, dataset, *args,
                                                   cleanup=True, **kwargs), keep_control=False)

    def save_episode(dataset, *args, **kwargs):
        nonlocal segment_index
        if grouped and not approved:
            return
        if not manual and not state["frames"]:
            return None
        if manual and manual_state["skip_save"]:
            manual_state["skip_save"] = False
            return None
        if manual and state.get("frames", 0) == 0:
            return None
        publish(phase="saving", phase_started=time.time())
        # Use a small positive shard threshold; zero makes saved metadata unloadable.
        # LeRobot checks this threshold at episode boundaries.
        dataset.meta.info.video_files_size_in_mb = 1
        result = await_write(recording_worker.submit(original_save, dataset, *args, **kwargs))
        if prompts:
            segment_index += 1
        if grouped:
            from continuous_take import save_segments
            save_segments(Path(config.dataset.root), dataset.num_episodes - 1, take.segments)
        publish(completed=dataset.num_episodes, frames=0,
                phase="waiting" if (manual or grouped) else state.get("phase"), phase_started=time.time())
        return result

    from latest_preview import LatestPreview
    preview_worker = LatestPreview(process_visualization)

    recorder.init_keyboard_listener = lambda: (Listener(), events)
    recorder.record_loop = loop
    recorder.log_visualization_data = preview_worker.submit
    LeRobotDataset.add_frame = add_frame
    LeRobotDataset.save_episode = save_episode
    LeRobotDataset.clear_episode_buffer = clear_episode_buffer
    LeRobotDataset.finalize = finalize
    publish()
    thread = threading.Thread(target=watch, daemon=True)
    thread.start()
    try:
        inspect.unwrap(recorder.record)(config)
        if not grouped:
            publish(phase="completed", phase_started=time.time())
    except KeyboardInterrupt:
        publish(phase="cancelled", phase_started=time.time())
    except BaseException as exc:
        publish(phase="error", error=str(exc), phase_started=time.time())
        raise
    finally:
        shutdown.set()
        recording_worker.close()
        if control_call is not None:
            for device in (control_call[1].get('robot'), control_call[1].get('teleop')):
                if device is not None and getattr(device, 'is_connected', False):
                    try:
                        device.disconnect()
                    except Exception as exc:
                        print(f'Disconnect failed: {exc}', flush=True)
        preview_worker.close()
        thread.join(timeout=2)
        recorder.record_loop = original_loop
        recorder.log_visualization_data = original_visualization
        LeRobotDataset.add_frame = original_add
        LeRobotDataset.save_episode = original_save
        LeRobotDataset.clear_episode_buffer = original_clear
        LeRobotDataset.finalize = original_finalize

    if grouped:
        if state["completed"]:
            with (group_root / "meta/clip-export.log").open("a") as log:
                subprocess.Popen([sys.executable, str(Path(__file__).with_name("continuous_take.py")),
                                  str(group_root)], stdout=log, stderr=log, start_new_session=True)
        publish(phase="completed" if state["completed"] else "stopped", frames=0,
                phase_started=time.time())


if __name__ == "__main__":
    run()
