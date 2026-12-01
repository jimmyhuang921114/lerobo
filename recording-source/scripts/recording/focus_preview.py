"""Local C922 focus test with a centered, adjustable label region."""
import glob
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import cv2
import numpy as np
from foreground_tracker import ForegroundTracker
from segment_focus import RegionFocus, set_table_focus

PAGE = """<!doctype html><html lang="zh-Hant"><meta charset="utf-8"><title>C922 中央對焦</title>
<style>body{background:#101315;color:white;font:18px system-ui;margin:1rem}img{display:block;max-width:100%;max-height:76vh;margin:.8rem 0}label{display:inline-block;margin-right:1rem}</style>
<h2>C922 背景差分對焦測試</h2><p>清空中央讀字區後建立背景，再移入藥品。左：原圖；中：差分遮罩；右：追蹤框。黃框為起始範圍，綠框為對焦目標。</p>
<label>框寬 <input id="w" type="range" min="5" max="80"><output id="wv"></output></label>
<label>框高 <input id="h" type="range" min="5" max="80"><output id="hv"></output></label>
<label>差分門檻 <input id="threshold" type="range" min="5" max="90" value="25"><output id="tv">25</output></label>
<button id="bg">建立背景</button> <button id="reset">重新鎖定</button><p id="status" role="status"></p>
<img src="/live" alt="C922 即時畫面"><script>
async function post(path,data){const r=await fetch(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});if(!r.ok)throw Error('設定失敗')}
document.getElementById('bg').onclick=()=>post('/background',{});
document.getElementById('reset').onclick=()=>post('/reset',{});
const threshold=document.getElementById('threshold');threshold.oninput=()=>document.getElementById('tv').value=threshold.value;
threshold.onchange=()=>post('/threshold',Number(threshold.value));
setInterval(async()=>{const r=await fetch('/status');const s=await r.json();document.getElementById('status').textContent=s.message+' · 鏡頭位置 '+s.position},500);
async function init(){const fields=['w','h'];const sizes=await (await fetch('/size')).json();
fields.forEach((id,i)=>{const input=document.getElementById(id),out=document.getElementById(id+'v');
input.value=sizes[i];out.value=input.value+'%';input.oninput=()=>out.value=input.value+'%';
input.onchange=()=>fetch('/size',{method:'POST',headers:{'Content-Type':'application/json'},
body:JSON.stringify(fields.map(k=>Number(document.getElementById(k).value)))})})}init()
</script></html>"""


def main():
    device, = glob.glob('/dev/v4l/by-id/*C922*index0')
    cap = cv2.VideoCapture(device, cv2.CAP_V4L2)
    lock = threading.Lock()
    size = (30, 30)
    tracker = ForegroundTracker()
    threshold = 25
    settle_until = 0
    focus = None
    position = 0

    def move(value):
        nonlocal position
        set_table_focus(device, autofocus=False, desktop_position=value)
        position = value

    width, height = 640, 480

    def render():
        nonlocal focus
        ok, frame = cap.read()
        if not ok:
            raise RuntimeError("無法讀取 C922")
        small = frame
        with lock:
            if time.monotonic() >= settle_until:
                mask, zone = tracker.update(small, size, threshold)
            else:
                mask, zone = np.zeros(small.shape[:2],np.uint8), None
            overlay=small.copy()
            for box,color in ((zone,(0,210,255)),(tracker.box,(60,230,75))):
                if box:
                    x,y,w,h=box
                    cv2.rectangle(overlay,(x,y),(x+w-1,y+h-1),color,2)
            if tracker.box:
                x,y,w,h=tracker.box
                region=((x+.15*w)/width,(y+.15*h)/height,.7*w/width,.7*h/height)
                if focus is None:
                    focus=RegionFocus(region,move,position)
                focus.region=region
                focus.update(cv2.cvtColor(frame,cv2.COLOR_BGR2RGB),time.monotonic())
            else:
                focus=None
        panels=np.hstack((small,cv2.cvtColor(mask,cv2.COLOR_GRAY2BGR),overlay))
        return cv2.imencode('.jpg',panels,[cv2.IMWRITE_JPEG_QUALITY,88])[1].tobytes()

    latest=None
    serial=0
    ready=threading.Condition()
    def capture():
        nonlocal latest,serial
        while True:
            data=render()
            with ready:
                latest=data
                serial+=1
                ready.notify_all()
            time.sleep(.04)

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            nonlocal size, threshold, focus, settle_until
            if self.path not in ('/size','/background','/reset','/threshold') or self.headers.get_content_type() != 'application/json':
                return self.send_error(400)
            try:
                n = int(self.headers['Content-Length'])
                if not 0 < n <= 64:
                    raise ValueError()
                value=json.loads(self.rfile.read(n))
                with lock:
                    if self.path in ('/background','/reset'):
                        move(0)
                        focus=None
                        settle_until=time.monotonic()+0.5
                        if self.path=='/background':
                            tracker.capture_background()
                        else:
                            tracker.reset_target()
                            tracker.status="等待重新鎖定"
                    elif self.path=='/threshold':
                        if type(value) is not int or not 5<=value<=90:raise ValueError()
                        threshold=value
                    else:
                        w,h=value
                        if any(type(v) is not int or not 5<=v<=80 for v in (w,h)):raise ValueError()
                        size=(w,h)
            except (ValueError, TypeError):
                return self.send_error(400)
            self.send_response(204)
            self.end_headers()

        def do_GET(self):

            if self.path in ('/', '/size','/status'):
                data = PAGE.encode() if self.path == '/' else json.dumps(size if self.path=='/size' else dict(message=tracker.status,position=position)).encode()
                self.send_response(200)
                self.send_header('Content-Type', 'text/html; charset=utf-8' if self.path == '/' else 'application/json')
                self.send_header('Cache-Control', 'no-store')
                self.end_headers()
                self.wfile.write(data)
                return
            if self.path != '/live':
                return self.send_error(404)
            self.send_response(200)
            self.send_header('Content-Type', 'multipart/x-mixed-replace; boundary=frame')
            self.end_headers()
            try:
                seen=0
                while True:
                    with ready:
                        if not ready.wait_for(lambda: serial!=seen,timeout=5):
                            return
                        seen,data=serial,latest
                    self.wfile.write(b'--frame\r\nContent-Type: image/jpeg\r\n\r\n'+data+b'\r\n')
            except (BrokenPipeError, ConnectionResetError):
                pass

    try:
        cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*'MJPG'))
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, width)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
        cap.set(cv2.CAP_PROP_FPS, 30)
        ok, frame = cap.read()
        if not ok or frame.shape[:2] != (height, width):
            raise RuntimeError('無法取得 640×480 的 C922 畫面')
        move(0)
        threading.Thread(target=capture,daemon=True).start()
        ThreadingHTTPServer(('127.0.0.1',8875),Handler).serve_forever()
    finally:
        cap.release()


if __name__ == '__main__':
    main()
