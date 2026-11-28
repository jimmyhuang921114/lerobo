"""Dashboard-managed LeRobot recorder with manual episode boundaries."""
import inspect
import json
import os
from pathlib import Path
import sys
import subprocess
from tempfile import TemporaryDirectory
import threading
import time


JOINTS = ("shoulder_pan", "shoulder_lift", "elbow_flex", "wrist_flex", "wrist_roll", "gripper")


def preview_observation(observation):
    """Fit just the dashboard camera feeds into a 640x360 preview."""
    import cv2

    preview = observation.copy()
    for key in ("table", "wrist"):
        image = observation.get(key)
        if image is None:
            continue
        height, width = image.shape[:2]
        scale = min(640 / width, 360 / height)
        if scale < 1:
            size = (max(1, round(width * scale)), max(1, round(height * scale)))
            preview[key] = cv2.resize(image, size, interpolation=cv2.INTER_AREA)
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
    grouped = bool(prompts) and not config.resume
    take = None
    approved = False
    if grouped:
        group_root = Path(config.dataset.root)
        from continuous_take import Take
        group_root.parent.mkdir(parents=True, exist_ok=True)
        staging = TemporaryDirectory(prefix=".recording-", dir=group_root.parent)
        config.dataset.root = Path(staging.name) / "take"
        config.dataset.num_episodes = 1
        take = Take(prompts)
        approved = False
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


    def publish(**updates):
        with guard:
            state.update(updates)
            temp = state_file.with_suffix(".tmp")
            temp.write_text(json.dumps(state, ensure_ascii=False))
            temp.replace(state_file)

    autofocus_segment = int(os.environ.get("TABLE_CAMERA_AUTOFOCUS_SEGMENT", "0"))
    focus_mode = None
    region_focus = None

    def apply_focus(index):
        nonlocal focus_mode, region_focus
        if not autofocus_segment:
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

    def live_slice(args, kwargs):
        slice_kwargs = dict(kwargs)
        slice_kwargs["dataset"] = None
        slice_kwargs["control_time_s"] = 0.25
        slice_kwargs.pop("timer", None)
        events["exit_early"] = False
        original_loop(*args, **slice_kwargs)

    def wait_for_manual_event(args, kwargs, *, recording_wait):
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
            if start_file.exists():
                start_file.unlink(missing_ok=True)
                manual_state["pending_start"] = True
                if recording_wait:
                    manual_state["pending_start"] = False
                return "start"
            publish(phase="waiting", phase_started=state.get("phase_started", time.time()))
            live_slice(args, kwargs)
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
    visualization_state = {"last": 0.0}

    blueprint_sent = False

    def log_visualization_data(*args, **kwargs):
        nonlocal blueprint_sent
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
        # Keep the operator preview useful without encoding and sending both camera
        # images on every 30 Hz control tick. Dataset capture remains full-rate.
        now = time.monotonic()
        if now - visualization_state["last"] >= 1 / 10:
            visualization_state["last"] = now
            if kwargs.get("observation") is not None:
                kwargs["observation"] = preview_observation(kwargs["observation"])
            return original_visualization(*args, **kwargs)

    def loop(*args, **kwargs):
        nonlocal take, approved
        dataset = kwargs.get("dataset")
        if grouped:
            if dataset is None:
                return
            take = Take(prompts)
            apply_focus(None)
            publish(phase="waiting", segment=0, frames=0, phase_started=time.time())
            if wait_for_manual_event(args, kwargs, recording_wait=True) != "start":
                return
            apply_focus(0)
            publish(phase="recording", segment=0, frames=0, phase_started=time.time())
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
                original_save(saved_dataset)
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
        if region_focus is not None:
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
        result = original_add(dataset, frame)
        if grouped:
            take.frames += 1
            if discard_file.exists() or finish_file.with_suffix(".discard").exists():
                events.update(exit_early=True, rerecord_episode=True,
                              stop_recording=finish_file.with_suffix(".discard").exists())
                discard_file.unlink(missing_ok=True)
                finish_file.with_suffix(".discard").unlink(missing_ok=True)
                episode_stop_file.unlink(missing_ok=True)
                publish(phase="discarding")
            elif episode_stop_file.exists():
                # Keep the marker until the new segment is visible to the dashboard.
                take.mark()
                if take.index == len(prompts):
                    events["exit_early"] = True
                    publish(phase="marking")
                else:
                    apply_focus(take.index)
                    publish(segment=take.index)
                episode_stop_file.unlink(missing_ok=True)
        with guard:
            state["latest"] = latest
            state["frames"] += 1
            if state["frames"] == 1 or state["frames"] % 15 == 0:
                publish()
        return result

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
        # Rotate the LeRobot v3 video shard at each segment, including short takes.
        # Keep the normal per-camera path and episode metadata for training readers.
        dataset.meta.info.video_files_size_in_mb = 0
        result = original_save(dataset, *args, **kwargs)
        if prompts:
            segment_index += 1
        publish(completed=0 if grouped else dataset.num_episodes, frames=0,
                phase="waiting" if manual else state.get("phase"), phase_started=time.time())
        return result

    recorder.init_keyboard_listener = lambda: (Listener(), events)
    recorder.record_loop = loop
    recorder.log_visualization_data = log_visualization_data
    LeRobotDataset.add_frame = add_frame
    LeRobotDataset.save_episode = save_episode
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
        thread.join(timeout=2)
        recorder.record_loop = original_loop
        recorder.log_visualization_data = original_visualization
        LeRobotDataset.add_frame = original_add
        LeRobotDataset.save_episode = original_save

    if grouped:
        if approved and state["phase"] != "cancelled":
            source = Path(config.dataset.root)
            (source / "meta/segments.json").write_text(json.dumps(
                {"episode_index": 0, "segments": take.segments}, ensure_ascii=False, indent=2))
            if group_root.exists():
                raise FileExistsError(group_root)
            source.rename(group_root)
            # A separate process can export clips after the arms have disconnected.
            with (group_root / "meta/clip-export.log").open("w") as log:
                subprocess.Popen([sys.executable, str(Path(__file__).with_name("continuous_take.py")),
                                  str(group_root)], stdout=log, stderr=log, start_new_session=True)
            publish(phase="completed", completed=1, phase_started=time.time())
        else:
            publish(phase="stopped", completed=0, frames=0, phase_started=time.time())
        staging.cleanup()


if __name__ == "__main__":
    run()
