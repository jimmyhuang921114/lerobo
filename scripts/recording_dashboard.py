"""Local recording dashboard. Runs in the existing LeRobot container."""
import argparse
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

from dual_camera import ROOT, check_arms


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
        self.log_file.parent.mkdir(exist_ok=True)
        self.state_file.parent.mkdir(exist_ok=True)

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
            camera_ok = Path(os.environ['USB_CAMERA']).exists()
            return dict(active=active, mode=self.mode, phase=phase, name=self.name,
                        started=self.started, completed=state.get('completed', 0),
                        frames=state.get('frames', 0), total=self.parameters.get('episodes', 0),
                        phase_started=state.get('phase_started'), parameters=self.parameters,
                        error=state.get('error', ''), readiness=errors,
                        stop_requested=self.stop_file.exists() and active,
                        usb_present=camera_ok, preview_ready=preview_ready,
                        preview_port=int(os.environ['PREVIEW_PORT']), grpc_port=int(os.environ['RERUN_PORT']),
                        output=f"~/lerobo/datasets/{self.name}" if self.name else '', log=log)

    def launch(self, mode, payload):
        with self.lock:
            if self.active() and self.mode == 'record':
                raise ValueError('已有錄製正在執行，請先停止並等待儲存完成。')
            args = []
            if mode == 'record':
                name, task = str(payload.get('name', '')).strip(), str(payload.get('task', '')).strip()
                if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,79}', name) or name.startswith('eval_'):
                    raise ValueError('資料集名稱請使用英文、數字、底線或連字號，且不能以 eval_ 開頭。')
                if not task or len(task) > 500:
                    raise ValueError('請填入任務描述（1–500 字）。')
                settings = {}
                for key, limit in [('episodes', 1000), ('episode_seconds', 3600), ('reset_seconds', 3600)]:
                    value = payload.get(key)
                    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= limit:
                        raise ValueError(f'{key} 必須是 1–{limit} 的整數。')
                    settings[key] = value
                if (Path(os.environ['DATASET_DIR']) / name).exists():
                    raise ValueError('資料集已存在，請改用新名稱。')
                errors = check_arms()
                if errors: raise ValueError('\n'.join(errors))
                args = ['--name', name, '--task', task, '--episodes', str(settings['episodes']),
                        '--episode-seconds', str(settings['episode_seconds']), '--reset-seconds', str(settings['reset_seconds'])]
            if self.active():
                os.killpg(self.process.pid, signal.SIGINT)
                try: self.process.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    raise ValueError('預覽尚未關閉，請等待後重試。')
            self.state_file.unlink(missing_ok=True)
            self.stop_file.unlink(missing_ok=True)
            env = os.environ.copy()
            if mode == 'record':
                env.update(LEROBOT_STOP_FILE=str(self.stop_file), LEROBOT_STATUS_FILE=str(self.state_file))
                self.name, self.parameters = name, settings
            else:
                self.name, self.parameters = '', {}
            with self.log_file.open('w') as log:
                self.process = subprocess.Popen([sys.executable, '-u', str(ROOT / 'scripts/dual_camera.py'), mode, *args],
                    stdout=log, stderr=subprocess.STDOUT, env=env, start_new_session=True)
            self.mode, self.started = mode, time.time()

    def stop(self, emergency=False):
        with self.lock:
            if not self.active(): return
            status = self.status()
            if self.mode == 'record' and not emergency and status['phase'] in ('recording', 'resetting', 'saving'):
                self.stop_file.touch()
            else:
                os.killpg(self.process.pid, signal.SIGINT)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', type=int, default=8766)
    args = parser.parse_args()
    session = Session()
    token = secrets.token_urlsafe(32)
    page = (ROOT / 'web/recording.html').read_text().replace('__CSRF_TOKEN__', token)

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
            if self.path == '/': self.reply(200, page, 'text/html')
            elif self.path == '/api/status': self.reply(200, session.status())
            else: self.reply(404, {'error': 'Not found'})

        def do_POST(self):
            if not secrets.compare_digest(self.headers.get('X-Session-Token', ''), token):
                self.reply(403, {'error': '請重新整理此本機頁面後再操作。'}); return
            try:
                size = int(self.headers.get('Content-Length', '0'))
                if not 0 <= size <= 4096: raise ValueError('Request too large')
                payload = json.loads(self.rfile.read(size) or b'{}')
                if not isinstance(payload, dict): raise ValueError('Invalid request')
                if self.path == '/api/start': session.launch('record', payload)
                elif self.path == '/api/preview': session.launch('preview', payload)
                elif self.path == '/api/stop': session.stop()
                elif self.path == '/api/abort': session.stop(emergency=True)
                else: self.reply(404, {'error': 'Not found'}); return
                self.reply(200, session.status())
            except (ValueError, OSError) as exc:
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
