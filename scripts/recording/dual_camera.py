"""Dual RGB capture using the installed LeRobot, without changing Docker."""
import argparse
from contextlib import contextmanager
from datetime import datetime
import fcntl
import json
import os
from pathlib import Path
import re
import shlex
import signal
import socket
import struct
import subprocess
import sys
import time
from urllib.parse import urlencode

ROOT = Path(__file__).resolve().parents[2]
JOINTS = {'shoulder_pan', 'shoulder_lift', 'elbow_flex', 'wrist_flex', 'wrist_roll', 'gripper'}


def positive(value):
    result = int(value)
    if result <= 0:
        raise argparse.ArgumentTypeError('Must be a positive integer')
    return result


def restore_dataset_owner(path):
    if os.geteuid() == 0 and path.exists() and not path.is_symlink():
        owner = ROOT.stat()
        for item in [path, *path.rglob('*')]:
            if not item.is_symlink():
                os.chown(item, owner.st_uid, owner.st_gid)


def camera_settings(which='both'):
    settings = {}
    for role in ('table', 'wrist'):
        if which not in ('both', role):
            continue
        prefix = f'{role.upper()}_CAMERA_'
        settings[role] = dict(
            type='opencv', index_or_path=os.environ[prefix + 'DEVICE'],
            width=int(os.environ.get(prefix + 'WIDTH', os.environ['CAMERA_WIDTH'])),
            height=int(os.environ.get(prefix + 'HEIGHT', os.environ['CAMERA_HEIGHT'])),
            fps=int(os.environ['CAMERA_FPS']), fourcc=os.environ.get(prefix + 'FOURCC', 'MJPG'),
        )
    return settings


def camera_errors(which='both'):
    settings = camera_settings(which)
    paths = {role: Path(cfg['index_or_path']) for role, cfg in settings.items() if cfg['index_or_path']}
    errors = [f'尚未設定 {role.upper()}_CAMERA_DEVICE' for role in settings if role not in paths]
    errors.extend(f'{role} 相機裝置不存在：{path}' for role, path in paths.items() if not path.is_char_device())
    if len({p.resolve() for p in paths.values()}) != len(paths):
        errors.append('桌面與手腕相機指向相同裝置，請設定兩台不同的相機。')
    return errors


def validate_resume_cameras(info):
    expected = {f'observation.images.{role}': [cfg['height'], cfg['width'], 3]
                for role, cfg in camera_settings().items()}
    actual = {key: feature.get('shape') for key, feature in info['features'].items()
              if key.startswith('observation.images.')}
    if actual != expected or info['fps'] != int(os.environ['CAMERA_FPS']):
        raise ValueError('所選資料集的相機欄位、解析度或 FPS 與雙 USB 設定不同，請建立新資料集。')


@contextmanager
def camera_lock():
    path = ROOT / '.runtime/dual-camera.lock'
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a') as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError('Another camera preview/check/recording is running. Stop it first.')
        yield


@contextmanager
def open_cameras(which='both'):
    from lerobot.cameras.opencv import OpenCVCamera, OpenCVCameraConfig
    errors = camera_errors(which)
    if errors:
        raise RuntimeError('\n'.join(errors))
    configs = camera_settings(which)
    cameras = {}
    try:
        for name, config in configs.items():
            config = dict(config)
            config.pop('type')
            focus = os.environ.get(f"{name.upper()}_CAMERA_FOCUS")
            if focus is not None:
                # Linux V4L2 VIDIOC_S_CTRL: select continuous autofocus or a fixed lens position.
                with open(config["index_or_path"], "rb+", buffering=0) as device:
                    controls = [(0x009a090c, 1)] if focus == "auto" else [(0x009a090c, 0), (0x009a090a, int(focus))]
                    for control, value in controls:
                        fcntl.ioctl(device, 0xc008561c, struct.pack("Ii", control, value))
            sharpness = os.environ.get(f"{name.upper()}_CAMERA_SHARPNESS")
            if sharpness is not None:
                with open(config["index_or_path"], "rb+", buffering=0) as device:
                    fcntl.ioctl(device, 0xc008561c, struct.pack("Ii", 0x0098091b, int(sharpness)))
            camera = OpenCVCamera(OpenCVCameraConfig(**config))
            cameras[name] = camera
            camera.connect()
        for name, camera in cameras.items():
            config = configs[name]
            frame = camera.read_latest()
            expected = (config['height'], config['width'], 3)
            if frame.shape != expected or str(frame.dtype) != 'uint8':
                raise RuntimeError(f'{name}: expected uint8 {expected}, got {frame.dtype} {frame.shape}')
            print(f'OK {name}: {frame.shape}, {frame.dtype}', flush=True)
        yield cameras
    finally:
        for camera in reversed(list(cameras.values())):
            if camera.is_connected:
                camera.disconnect()


def check_arms():
    errors = []
    for role in ('LEADER', 'FOLLOWER'):
        port = Path(os.environ[f'{role}_PORT'])
        if not port.exists():
            errors.append(f'{role} port missing: {port}')
        path = Path(os.environ[f'{role}_CALIBRATION_DIR']) / (os.environ[f'{role}_ID'] + '.json')
        try:
            data = json.loads(path.read_text())
            if not isinstance(data, dict) or set(data) != JOINTS:
                raise ValueError('expected six SO-101 joints')
            for joint in data.values():
                if not {'id', 'drive_mode', 'homing_offset', 'range_min', 'range_max'} <= joint.keys():
                    raise ValueError('incomplete calibration fields')
        except (OSError, ValueError, AttributeError) as exc:
            errors.append(f'{role} calibration invalid: {path}: {exc}')
    leader, follower = Path(os.environ['LEADER_PORT']), Path(os.environ['FOLLOWER_PORT'])
    if leader.exists() and follower.exists() and leader.resolve() == follower.resolve():
        errors.append('Leader and follower must use different serial ports')
    return errors


@contextmanager
def web_preview(enabled=True):
    if not enabled:
        yield
        return
    web, grpc = int(os.environ['PREVIEW_PORT']), int(os.environ['RERUN_PORT'])
    if web == grpc:
        raise RuntimeError('PREVIEW_PORT and RERUN_PORT must differ')
    def listening(port):
        # A bind probe incorrectly treats TIME_WAIT as an active server.
        with socket.socket() as sock:
            sock.settimeout(0.2)
            return sock.connect_ex(('127.0.0.1', port)) == 0

    for port in (web, grpc):
        if listening(port):
            raise OSError(98, f'Preview port {port} is already served by another process')
    log_dir = ROOT / 'logs'
    log_dir.mkdir(exist_ok=True)
    with (log_dir / 'camera-preview.log').open('a') as log:
        proc = subprocess.Popen(['rerun', '--serve-web', '--bind', '127.0.0.1',
            '--port', str(grpc), '--web-viewer-port', str(web), '--server-memory-limit', '256MiB'],
            stdout=log, stderr=log, start_new_session=True)
        try:
            deadline = time.monotonic() + 15
            while True:
                if proc.poll() is not None:
                    raise RuntimeError(f'Preview server failed; see {log_dir}/camera-preview.log')
                try:
                    with socket.create_connection(('127.0.0.1', web), timeout=0.2):
                        break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise RuntimeError('Preview server startup timed out')
                    time.sleep(0.1)
            query = urlencode({'url': f'rerun+http://localhost:{grpc}/proxy'})
            print(f'Preview: http://localhost:{web}/?{query} (open in your host browser)', flush=True)
            yield
        finally:
            if proc.poll() is None:
                os.killpg(proc.pid, signal.SIGTERM)
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    os.killpg(proc.pid, signal.SIGKILL)
                    proc.wait()
            # The rerun Python launcher may exit before its native child has
            # released the sockets. Wait for both listeners, not just the launcher.
            deadline = time.monotonic() + 5
            while any(listening(port) for port in (web, grpc)):
                if time.monotonic() >= deadline:
                    raise RuntimeError('Preview server has not released its ports yet; wait before restarting')
                time.sleep(0.05)


def preview(args):
    import rerun as rr
    from lerobot.utils.visualization_utils import init_rerun, log_rerun_data
    with camera_lock(), open_cameras(args.camera) as cameras, web_preview():
        init_rerun('lerobot_camera_preview', ip='127.0.0.1', port=int(os.environ['RERUN_PORT']))
        deadline = time.monotonic() + args.seconds if args.seconds else float('inf')
        try:
            while time.monotonic() < deadline:
                log_rerun_data(observation={f'observation.images.{name}': camera.read_latest()
                    for name, camera in cameras.items()}, compress_images=True)
                time.sleep(1 / 15)
        finally:
            rr.disconnect()


def record(args):
    from lerobot.scripts.lerobot_record import RecordConfig
    import draccus
    name = args.name or datetime.now().strftime('so101_dual_%Y%m%d_%H%M%S')
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]*', name) or name.startswith('eval_'):
        raise ValueError('Use a dataset name containing letters, digits, underscores or hyphens, without eval_ prefix')
    output = Path(os.environ['DATASET_DIR']) / name
    if args.resume and (output.is_symlink() or not (output / 'meta/info.json').is_file()):
        raise ValueError(f'找不到可接續的本機資料集：{output}')
    if args.resume:
        info = json.loads((output / 'meta/info.json').read_text())
        validate_resume_cameras(info)
    if output.exists() and not args.resume:
        raise FileExistsError(f'Dataset already exists; choose a new name: {output}')
    flags = [
        '--robot.type=so101_follower', f"--robot.port={os.environ['FOLLOWER_PORT']}",
        f"--robot.id={os.environ['FOLLOWER_ID']}",
        f"--robot.calibration_dir={os.environ['FOLLOWER_CALIBRATION_DIR']}",
        '--robot.cameras=' + json.dumps(camera_settings()),
        '--teleop.type=so101_leader', f"--teleop.port={os.environ['LEADER_PORT']}",
        f"--teleop.id={os.environ['LEADER_ID']}",
        f"--teleop.calibration_dir={os.environ['LEADER_CALIBRATION_DIR']}",
        f'--dataset.repo_id=local/{name}', f'--dataset.root={output}',
        f'--dataset.single_task={args.task}', f"--dataset.fps={os.environ['CAMERA_FPS']}",
        f'--dataset.num_episodes={args.episodes}', f'--dataset.episode_time_s={args.episode_seconds}',
        f'--dataset.reset_time_s={args.reset_seconds}',
        '--dataset.push_to_hub=false',
        '--play_sounds=false', f'--display_data={str(args.preview).lower()}',
    ]
    if os.environ.get('LEROBOT_STOP_FILE'):
        flags.append('--dataset.streaming_encoding=true')
        if not args.resume:
            flags.extend(['--dataset.rgb_encoder.vcodec=h264', '--dataset.rgb_encoder.crf=18'])
    if args.resume:
        flags.append('--resume=true')
        # Preserve the encoding of existing H.264 episodes when appending.
        video = info['features']['observation.images.table']
        if video.get('info', {}).get('video.codec') == 'h264':
            flags.append('--dataset.rgb_encoder.vcodec=h264')
    if args.preview:
        flags += ['--display_ip=127.0.0.1', f"--display_port={os.environ['RERUN_PORT']}"]
    # Validate against the installed LeRobot API before touching devices.
    draccus.parse(config_class=RecordConfig, args=flags)
    command = [sys.executable, str(ROOT / 'scripts/recording/record_session.py'), *flags]
    print(shlex.join(command), flush=True)
    if args.dry_run:
        print('DRY RUN: no camera or motor connection was made.', flush=True)
        return
    errors = check_arms()
    if errors:
        raise RuntimeError('\n'.join(errors))
    with camera_lock():
        # Fail early if either camera is busy or unusable, before any motor connection.
        with open_cameras():
            pass
        with web_preview(args.preview):
            print('Starting teleoperation recording. Keep the follower workspace clear. Ctrl+C stops.', flush=True)
            proc = subprocess.Popen(command, start_new_session=True)
            try:
                try:
                    code = proc.wait()
                except KeyboardInterrupt:
                    previous = signal.signal(signal.SIGINT, signal.SIG_IGN)
                    try:
                        if proc.poll() is None:
                            os.killpg(proc.pid, signal.SIGINT)
                        print('Waiting for LeRobot to close the dataset and disconnect...', flush=True)
                        code = proc.wait()
                    finally:
                        signal.signal(signal.SIGINT, previous)
            finally:
                restore_dataset_owner(output)
            if code not in (0, -signal.SIGINT, 130):
                raise RuntimeError(f'LeRobot exited with code {code}')


def smoke(args):
    """Real camera-only dataset test, with no robot connections or fabricated actions."""
    from lerobot.datasets.lerobot_dataset import LeRobotDataset
    from lerobot.configs.video import RGBEncoderConfig
    import av
    fps = int(os.environ['CAMERA_FPS'])
    name = datetime.now().strftime('camera_smoke_%Y%m%d_%H%M%S')
    path = Path(os.environ['DATASET_DIR']) / name
    with camera_lock(), open_cameras() as cameras:
        features = {f'observation.images.{key}': {'dtype': 'video',
            'shape': (camera.height, camera.width, 3),
            'names': ['height', 'width', 'channels']} for key, camera in cameras.items()}
        dataset = LeRobotDataset.create(f'local/{name}', fps, features, root=path,
            image_writer_threads=4, rgb_encoder=RGBEncoderConfig(vcodec='h264'), encoder_threads=2)
        try:
            for i in range(fps * args.seconds):
                start = time.monotonic()
                frame = {f'observation.images.{key}': camera.read_latest() for key, camera in cameras.items()}
                dataset.add_frame({**frame, 'task': 'Camera-only installation check; no robot actions'})
                time.sleep(max(0, 1 / fps - (time.monotonic() - start)))
            dataset.save_episode()
        finally:
            dataset.finalize()
            restore_dataset_owner(path)
        for key in cameras:
            files = list((path / 'videos' / f'observation.images.{key}').rglob('*.mp4'))
            if not files:
                raise RuntimeError(f'Missing encoded video: {key}')
            with av.open(str(files[0])) as video:
                count = sum(1 for _ in video.decode(video=0))
            if count != fps * args.seconds:
                raise RuntimeError(f'{key}: expected {fps * args.seconds} decoded frames, got {count}')
            print(f'VIDEO VERIFIED {key}: {count} frames', flush=True)
        print(f'Camera-only test dataset: {path}', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='mode', required=True)
    sub.add_parser('check', help='Read both cameras; report arm readiness without connecting motors')
    p = sub.add_parser('preview', help='Browser preview; no recording or motor connection')
    p.add_argument('--camera', choices=['both', 'table', 'wrist'], default='both')
    p.add_argument('--seconds', type=positive)
    p = sub.add_parser('record', help='Start both cameras and LeRobot teleoperation recording')
    p.add_argument('--resume', action='store_true')
    p.add_argument('--name')
    p.add_argument('--task', required=True)
    p.add_argument('--episodes', type=positive, default=50)
    p.add_argument('--episode-seconds', type=positive, default=60)
    p.add_argument('--reset-seconds', type=positive, default=60)
    p.add_argument('--preview', action='store_true')
    p.add_argument('--no-preview', action='store_false', dest='preview')
    p.set_defaults(preview=False)
    p.add_argument('--dry-run', action='store_true')
    p = sub.add_parser('smoke', help='Save and decode a short camera-only test dataset; no motor connection')
    p.add_argument('--seconds', type=positive, default=2)
    args = parser.parse_args()
    if args.mode == 'check':
        with camera_lock(), open_cameras():
            pass
        errors = check_arms()
        print('\n'.join('ARM NOT READY: ' + e for e in errors) if errors else 'Arm ports and calibration files present (motors not connected).')
    else:
        {'record': record, 'preview': preview, 'smoke': smoke}[args.mode](args)


if __name__ == '__main__':
    # A long-running dashboard can span changes to the camera configuration.
    if os.environ.get('LEROBOT_STOP_FILE') and not os.environ.get('LEROBOT_CAMERA_CONFIG_LOADED'):
        os.environ['LEROBOT_CAMERA_CONFIG_LOADED'] = '1'
        launcher = ROOT / 'scripts/recording/camera_entry.sh'
        os.execvp('bash', ['bash', str(launcher), *sys.argv[1:]])
    try:
        main()
    except KeyboardInterrupt:
        print('Stopped.', flush=True)
    except Exception as exc:
        print(f'ERROR: {exc}', file=sys.stderr)
        sys.exit(1)
