"""Local recording dashboard. Runs in the existing LeRobot container."""
import argparse
import base64
import json
import os
from pathlib import Path
import re
import secrets
import signal
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from dual_camera import ROOT, camera_lock, camera_errors, check_arms, validate_resume_cameras


class Session:
    def __init__(self):
        self.lock = threading.RLock()
        self.process = None
        self.mode = 'idle'
        self.name = ''
        self.parameters = {}
        self.started = None
        self.log_file = ROOT / 'logs/recording-dashboard-worker.log'
        self.state_file = ROOT / '.runtime/dashboard-session.json'
        self.stop_file = ROOT / '.runtime/dashboard-stop'
        self.episode_start_file = ROOT / '.runtime/dashboard-episode-start'
        self.episode_stop_file = ROOT / '.runtime/dashboard-episode-stop'
        self.discard_file = ROOT / ".runtime/dashboard-discard"
        self.finish_file = ROOT / '.runtime/dashboard-finish'
        self.log_file.parent.mkdir(exist_ok=True)
        self.state_file.parent.mkdir(exist_ok=True)

        self.hardware_file = ROOT / '.runtime/recording-hardware.json'
        self.bindings = {}
        if self.hardware_file.exists():
            self.bindings = json.loads(self.hardware_file.read_text())
            os.environ.update(self.bindings['selected'])

    def hardware(self):
        with self.lock:
            cameras = []
            seen = set()
            for directory in ('/dev/v4l/by-id', '/dev/v4l/by-path'):
                for path in sorted(Path(directory).glob('*-video-index0')):
                    if path.is_char_device() and path.resolve() not in seen:
                        cameras.append(str(path))
                        seen.add(path.resolve())
            arms = sorted(str(p) for p in Path('/dev/serial/by-id').glob('*') if p.is_char_device())
            choices = dict(TABLE_CAMERA_DEVICE=cameras, WRIST_CAMERA_DEVICE=cameras,
                           LEADER_PORT=arms, FOLLOWER_PORT=arms)
            known = dict(self.bindings.get('profiles', {}))
            for role in ('LEADER', 'FOLLOWER'):
                folder = Path(os.environ[role + '_CALIBRATION_DIR'])
                choices[role + '_ID'] = sorted(p.stem for p in folder.glob('*.json'))
                known.setdefault(role + ':' + os.environ[role + '_PORT'], os.environ[role + '_ID'])
            return dict(choices=choices, selected={k: os.environ[k] for k in choices}, profiles=known)

    def select_hardware(self, selection):
        with self.lock:
            if self.active():
                raise ValueError('請先結束目前工作階段再變更裝置。')
            inventory = self.hardware()
            choices = inventory['choices']
            if set(selection) != set(choices) or any(selection[k] not in options for k, options in choices.items()):
                raise ValueError('請接回裝置、重新掃描，並選好兩台相機、兩支手臂與對應校正檔。')
            for left, right in [('TABLE_CAMERA_DEVICE', 'WRIST_CAMERA_DEVICE'), ('LEADER_PORT', 'FOLLOWER_PORT')]:
                if Path(selection[left]).resolve() == Path(selection[right]).resolve():
                    raise ValueError('同一個裝置不能分配給兩個角色。')
            profiles = inventory['profiles']
            for role in ('LEADER', 'FOLLOWER'):
                profiles[role + ':' + selection[role + '_PORT']] = selection[role + '_ID']
            bindings = dict(selected=selection, profiles=profiles)
            tmp = self.hardware_file.with_suffix('.tmp')
            tmp.write_text(json.dumps(bindings))
            tmp.replace(self.hardware_file)
            self.bindings = bindings
            os.environ.update(selection)

    def snapshot(self, device):
        with self.lock:
            if self.active():
                raise ValueError('工作階段正在使用相機，請先結束工作階段再查看單張畫面。')
            if not device:
                raise ValueError('尚未收到相機選擇，請在這個「查看畫面」按鈕上方選擇相機。')
            if device not in self.hardware()['choices']['TABLE_CAMERA_DEVICE']:
                raise ValueError(f'選擇的相機已不在裝置清單中：{device}。請重新掃描並選擇相機。')
            import cv2
            with camera_lock():
                capture = cv2.VideoCapture(device, cv2.CAP_V4L2)
                try:
                    ok, frame = capture.read()
                    if not ok:
                        raise ValueError('相機無法取得畫面。')
                    ok, jpeg = cv2.imencode('.jpg', frame)
                    if not ok:
                        raise ValueError('無法產生預覽。')
                    return dict(image='data:image/jpeg;base64,' + base64.b64encode(jpeg).decode())
                finally:
                    capture.release()

    def active(self):
        return self.process is not None and self.process.poll() is None

    def status(self):
        with self.lock:
            active = self.active()
            state = {}
            if self.mode == 'record' and self.state_file.exists():
                try: state = json.loads(self.state_file.read_text())
                except (OSError, ValueError): pass
            phase = state.get('phase', 'starting' if active else 'idle')
            if self.mode == 'preview': phase = 'preview' if active else 'idle'
            if not active and self.process and self.process.returncode:
                phase = 'error'
            elif not active and phase in ('starting', 'initializing', 'recording', 'resetting', 'saving'):
                phase = 'stopped'
            try:
                with socket.create_connection(('127.0.0.1', int(os.environ['PREVIEW_PORT'])), timeout=0.1):
                    preview_ready = active
            except OSError: preview_ready = False
            try:
                with self.log_file.open('rb') as f:
                    f.seek(0, 2); size = f.tell(); f.seek(max(0, size - 12000))
                    log = f.read().decode('utf-8', errors='replace')
            except OSError: log = ''
            errors = check_arms()
            missing_cameras = camera_errors()
            errors.extend(missing_cameras)
            return dict(active=active, mode=self.mode, phase=phase, name=self.name,
                        started=self.started, completed=state.get('completed', 0),
                        frames=state.get('frames', 0), total=None if self.mode == 'record' else 0,
                        phase_started=state.get('phase_started'), parameters=self.parameters,
                        history=state.get('history', []), joints=state.get('joints', []),
                        latest=state.get('latest'), segment=state.get('segment'),
                        focus_status=state.get('focus_status', '中央框僅作定位參考；錄製期間不自動調焦'),
                        error=state.get('error', ''), readiness=errors,
                        command_pending=[name for name, path in (
                            ('開始錄製', self.episode_start_file), ('切換小節', self.episode_stop_file),
                            ('捨棄本筆', self.discard_file), ('儲存／結束', self.finish_file),
                            ('取消錄製', self.finish_file.with_suffix('.discard'))
                        ) if active and path.exists()],
                        command_error=state.get('command_error', ''),
                        stop_requested=self.stop_file.exists() and active,
                        usb_present=not missing_cameras, preview_ready=preview_ready,
                        preview_port=int(os.environ['PREVIEW_PORT']), grpc_port=int(os.environ['RERUN_PORT']),
                        output=f"~/lerobo/datasets/{self.name}" if self.name else '', log=log)

    def datasets(self):
        root = Path(os.environ['DATASET_DIR'])
        entries = []
        for path in root.glob('*/meta/info.json'):
            folder = path.parents[1]
            if folder.is_symlink() or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,79}', folder.name):
                continue
            try:
                count = int(json.loads(path.read_text())['total_episodes'])
                if count > 0:
                    entries.append(dict(name=folder.name, count=count, modified=path.stat().st_mtime))
            except (ValueError, OSError, KeyError):
                continue
        return sorted(entries, key=lambda entry: entry['modified'], reverse=True)

    def resume_dataset(self, source, prompts=None):
        import pyarrow.parquet as pq
        with self.lock:
            if self.active():
                raise ValueError('請先結束目前工作階段。')
            if source not in [item['name'] for item in self.datasets()]:
                raise ValueError('請選擇已有儲存回合的資料集。')
            root = Path(os.environ['DATASET_DIR'])
            folder = root / source
            info = json.loads((folder / 'meta/info.json').read_text())
            validate_resume_cameras(info)
            episodes = pq.read_table(folder / 'meta/episodes', columns=['episode_index', 'length'])
            indices = sorted(episodes.column('episode_index').to_pylist())
            frames = sum(pq.read_metadata(file).num_rows for file in (folder / 'data').glob('*/*.parquet'))
            if (indices != list(range(info['total_episodes'])) or frames != info['total_frames']
                    or sum(episodes.column('length').to_pylist()) != frames):
                raise ValueError('回合索引、影格數與資料集摘要不一致。請先檢查此資料集再接續。')
            if not isinstance(prompts, list) or not 1 <= len(prompts) <= 100 or any(
                    not isinstance(value, str) or not 1 <= len(value.strip()) <= 500 for value in prompts):
                raise ValueError('請在錄製設定中填好每段提示詞，再接續寫入。')
            self.launch('record', dict(name=source, prompts=prompts), resume=True)



    def launch(self, mode, payload, *, resume=False):
        with self.lock:
            if self.active() and self.mode == 'record':
                raise ValueError('已有錄製正在執行，請先停止並等待儲存完成。')
            args = []
            if mode == 'record':
                name, task = str(payload.get('name', '')).strip(), str(payload.get('task', '')).strip()
                if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,79}', name) or name.startswith('eval_'):
                    raise ValueError('資料集名稱請使用英文、數字、底線或連字號，且不能以 eval_ 開頭。')
                prompts = payload.get('prompts', [])
                if 'prompts' in payload:
                    if not isinstance(prompts, list) or not 1 <= len(prompts) <= 100 or any(
                        not isinstance(value, str) or not 1 <= len(value.strip()) <= 500 for value in prompts
                    ):
                        raise ValueError('請為每段填寫提示詞（每段 1–500 字，共 1–100 段）。')
                    prompts = [value.strip() for value in prompts]
                    task = prompts[0]
                if not task or len(task) > 500:
                    raise ValueError('請填入任務描述（1–500 字）。')
                if not resume and (Path(os.environ['DATASET_DIR']) / name).exists():
                    raise ValueError('資料集已存在，請改用新名稱。')
                errors = check_arms() + camera_errors()
                if errors: raise ValueError('\n'.join(errors))
                settings = {'manual_episodes': False, 'prompts': prompts, 'continuous': bool(prompts)}
                args = ['--name', name, '--task', task, '--preview']
                if prompts:
                    args += ['--episodes', '1' if not resume else str(len(prompts))]
                if resume:
                    args.append('--resume')
            if self.active():
                os.killpg(self.process.pid, signal.SIGINT)
                try: self.process.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    raise ValueError('預覽尚未關閉，請等待後重試。')
            self.state_file.unlink(missing_ok=True)
            self.stop_file.unlink(missing_ok=True)
            self.episode_start_file.unlink(missing_ok=True)
            self.episode_stop_file.unlink(missing_ok=True)
            self.finish_file.with_suffix(".discard").unlink(missing_ok=True)
            self.finish_file.unlink(missing_ok=True)
            self.discard_file.unlink(missing_ok=True)
            env = os.environ.copy()
            if mode == 'record':
                env.update(LEROBOT_STOP_FILE=str(self.stop_file), LEROBOT_STATUS_FILE=str(self.state_file),
                           LEROBOT_MANUAL_EPISODES='0',
                           LEROBOT_SEGMENT_PROMPTS=json.dumps(prompts, ensure_ascii=False),
                           LEROBOT_EPISODE_START_FILE=str(self.episode_start_file),
                           LEROBOT_EPISODE_STOP_FILE=str(self.episode_stop_file),
                           LEROBOT_FINISH_FILE=str(self.finish_file))
                self.name, self.parameters = name, settings
            else:
                self.name, self.parameters = '', {}
            with self.log_file.open('w') as log:
                self.process = subprocess.Popen([sys.executable, '-u', str(ROOT / 'scripts/recording/dual_camera.py'), mode, *args],
                    stdout=log, stderr=subprocess.STDOUT, env=env, start_new_session=True)
            self.mode, self.started = mode, time.time()

    def start_episode(self):
        with self.lock:
            status = self.status()
            if not self.active() or self.mode != 'record':
                raise ValueError('請先啟動收集工作階段。')
            if status['phase'] != 'waiting':
                raise ValueError('目前不是等待新回合的狀態。')
            self.episode_start_file.touch()

    def stop_episode(self, discard=False, segment=None):
        with self.lock:
            status = self.status()
            if not self.active() or self.mode != 'record' or status['phase'] not in (('recording', 'review') if discard else ('recording',)):
                raise ValueError('目前沒有錄製中的回合。')
            if self.parameters.get('prompts') and (segment != status.get('segment') or not status.get('frames')):
                raise ValueError('段次已變更或仍在等待第一幀。')
            if any(p.exists() for p in (self.episode_stop_file, self.discard_file, self.finish_file, self.finish_file.with_suffix(".discard"))):
                raise ValueError("正在結束本回合。")
            if discard:
                self.discard_file.touch()
            else:
                # Scope the cut to the take/segment the user actually saw.
                tmp = self.episode_stop_file.with_suffix('.tmp')
                tmp.write_text(json.dumps({'episode': status['completed'], 'segment': segment}))
                tmp.replace(self.episode_stop_file)

    def finish(self, discard=False, segment=None):
        with self.lock:
            if not self.active() or self.mode != 'record':
                raise ValueError('目前沒有進行中的收集工作階段。')
            status = self.status()
            if (self.parameters.get('continuous') and not discard
                    and status['phase'] not in ('review', 'waiting')):
                raise ValueError('請先標記全部段尾再儲存。')
            if discard:
                if (status["phase"] not in ("review", "recording") or status.get("segment") != segment
                        or any(path.exists() for path in (self.finish_file, self.discard_file, self.episode_stop_file))):
                    raise ValueError("段次或狀態已變更，請重新確認。")
                self.finish_file.with_suffix(".discard").touch()
            else:
                if self.discard_file.exists() or self.finish_file.with_suffix(".discard").exists():
                    raise ValueError("正在捨棄。")
                self.finish_file.touch()

    def stop(self, emergency=False):
        with self.lock:
            if not self.active(): return
            status = self.status()
            if self.mode == 'record' and self.parameters.get('continuous') and not emergency:
                raise ValueError('請在面板手動標記段尾並儲存、捨棄，或在待命時結束工作階段。')
            if self.mode == 'record' and not emergency and status['phase'] in ('recording', 'resetting', 'saving'):
                self.stop_file.touch()
            else:
                os.killpg(self.process.pid, signal.SIGINT)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', type=int, default=8766)
    args = parser.parse_args()
    if ROOT != Path('/workspace') and 'DATASET_DIR' not in os.environ:
        launcher = ROOT / 'scripts/recording/camera_entry.sh'
        os.execvp('bash', ['bash', str(launcher), 'dashboard', '--port', str(args.port)])
    if 'DATASET_DIR' not in os.environ:
        config = ROOT / 'configs/recording.env'
        if not config.exists():
            config = config.with_suffix('.env.example')
        values = subprocess.check_output(['bash', '-c', 'set -a; source "$1" && env -0', 'bash', str(config)])
        os.environ.update(dict(pair.decode().split('=', 1) for pair in values.split(b'\0') if pair))
        runtime = ROOT / '.runtime/dual-camera'
        os.environ['PYTHONPATH'] = os.pathsep.join(map(str, (runtime, runtime / 'rerun_sdk')))
        sys.path[:0] = os.environ['PYTHONPATH'].split(os.pathsep)
        os.environ['PATH'] = str(runtime / 'bin') + os.pathsep + os.environ['PATH']
    session = Session()
    token = secrets.token_urlsafe(32)
    page_path = ROOT / 'web/recording.html'

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_): pass

        def reply(self, code, value, content_type='application/json'):
            body = value.encode() if isinstance(value, str) else json.dumps(value, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header('Content-Type', content_type + '; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path == '/': self.reply(200, page_path.read_text().replace('__CSRF_TOKEN__', token), 'text/html')
            elif self.path == '/camera':
                self.send_response(302)
                self.send_header('Location', '/#camera')
                self.end_headers()
            elif self.path == '/api/hardware': self.reply(200, session.hardware())
            elif self.path == '/api/datasets': self.reply(200, session.datasets())
            elif self.path == '/api/status': self.reply(200, session.status())
            else: self.reply(404, {'error': 'Not found'})

        def do_POST(self):
            if not secrets.compare_digest(self.headers.get('X-Session-Token', ''), token):
                self.reply(403, {'error': '請重新整理此本機頁面後再操作。'}); return
            try:
                size = int(self.headers.get('Content-Length', '0'))
                if not 0 <= size <= 256000: raise ValueError('Request too large')
                payload = json.loads(self.rfile.read(size) or b'{}')
                if not isinstance(payload, dict): raise ValueError('Invalid request')
                if self.path == '/api/start': session.launch('record', payload)
                elif self.path == '/api/hardware': session.select_hardware(payload)
                elif self.path == '/api/snapshot':
                    self.reply(200, session.snapshot(payload.get('device'))); return
                elif self.path == '/api/continue': session.resume_dataset(payload.get('source'), payload.get('prompts'))
                elif self.path == '/api/episode/start': session.start_episode()
                elif self.path == '/api/episode/stop': session.stop_episode(segment=payload.get('segment'))
                elif self.path == '/api/episode/discard': session.stop_episode(discard=True, segment=payload.get('segment'))
                elif self.path == '/api/finish/discard': session.finish(discard=True, segment=payload.get('segment'))
                elif self.path == '/api/finish': session.finish()
                elif self.path == '/api/preview': session.launch('preview', payload)
                elif self.path == '/api/stop': session.stop()
                elif self.path == '/api/abort': session.stop(emergency=True)
                else: self.reply(404, {'error': 'Not found'}); return
                self.reply(200, session.status())
            except (ValueError, OSError, RuntimeError) as exc:
                self.reply(400, {'error': str(exc)})

    server = ThreadingHTTPServer(('127.0.0.1', args.port), Handler)
    print(f'Recording dashboard: http://localhost:{args.port}', flush=True)
    try: server.serve_forever()
    except KeyboardInterrupt: pass
    finally:
        session.stop(emergency=True)
        if session.active(): session.process.wait()
        server.server_close()


if __name__ == '__main__': main()
