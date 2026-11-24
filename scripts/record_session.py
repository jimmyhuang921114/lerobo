"""Translate the local dashboard stop request into LeRobot episode events."""
import inspect
import json
import os
from pathlib import Path
import sys
import threading
import time


def run():
    import draccus
    from lerobot.scripts import lerobot_record as recorder
    from lerobot.datasets.lerobot_dataset import LeRobotDataset

    config = draccus.parse(config_class=recorder.RecordConfig, args=sys.argv[1:])
    stop_file = Path(os.environ['LEROBOT_STOP_FILE'])
    state_file = Path(os.environ['LEROBOT_STATUS_FILE'])
    guard = threading.RLock()
    events = {'exit_early': False, 'rerecord_episode': False, 'stop_recording': False}
    state = {'phase': 'initializing', 'completed': 0, 'frames': 0,
             'total': config.dataset.num_episodes, 'phase_started': time.time()}
    shutdown = threading.Event()

    def publish(**updates):
        with guard:
            state.update(updates)
            temp = state_file.with_suffix('.tmp')
            temp.write_text(json.dumps(state))
            temp.replace(state_file)

    def watch():
        while not shutdown.wait(0.1):
            with guard:
                # Wait for a real frame before ending an episode, avoiding an empty save.
                if stop_file.exists() and (state['frames'] > 0 or state['phase'] == 'resetting'):
                    events['stop_recording'] = True
                    events['exit_early'] = True

    class Listener:
        def stop(self):
            shutdown.set()

    original_loop = recorder.record_loop
    original_add = LeRobotDataset.add_frame
    original_save = LeRobotDataset.save_episode

    def loop(*args, **kwargs):
        recording = kwargs.get('dataset') is not None
        publish(phase='recording' if recording else 'resetting',
                phase_started=time.time(), frames=0 if recording else state['frames'])
        return original_loop(*args, **kwargs)

    def add_frame(dataset, frame):
        result = original_add(dataset, frame)
        with guard:
            state['frames'] += 1
            if state['frames'] == 1 or state['frames'] % 15 == 0:
                publish()
        return result

    def save_episode(dataset, *args, **kwargs):
        publish(phase='saving', phase_started=time.time())
        result = original_save(dataset, *args, **kwargs)
        publish(completed=dataset.num_episodes)
        return result

    recorder.init_keyboard_listener = lambda: (Listener(), events)
    recorder.record_loop = loop
    LeRobotDataset.add_frame = add_frame
    LeRobotDataset.save_episode = save_episode
    publish()
    thread = threading.Thread(target=watch, daemon=True)
    thread.start()
    try:
        inspect.unwrap(recorder.record)(config)
        publish(phase='stopped' if stop_file.exists() else 'completed', phase_started=time.time())
    except KeyboardInterrupt:
        publish(phase='cancelled', phase_started=time.time())
    except BaseException as exc:
        publish(phase='error', error=str(exc), phase_started=time.time())
        raise
    finally:
        shutdown.set()
        thread.join(timeout=2)
        recorder.record_loop = original_loop
        LeRobotDataset.add_frame = original_add
        LeRobotDataset.save_episode = original_save


if __name__ == '__main__':
    run()
