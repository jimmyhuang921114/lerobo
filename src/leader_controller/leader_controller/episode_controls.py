"""Local dashboard, shared commands and shortcut handling."""

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from queue import SimpleQueue
from threading import Lock, Thread

# This page stays local to the machine and uses the live ROS image previews.
PAGE = """<!doctype html>
<html lang="zh-Hant">
<head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>SO-101 右臂示範</title>
<style>
:root{color-scheme:dark;font-family:system-ui,sans-serif;background:#11161b;color:#edf2f4}
*{box-sizing:border-box} body{max-width:1240px;margin:auto;padding:clamp(16px,3vw,40px)}
header,.controls{display:flex;align-items:center;gap:12px;flex-wrap:wrap}
header{justify-content:space-between;margin-bottom:20px} h1{font-size:clamp(26px,4vw,40px);margin:0}
#state{border:1px solid #567480;background:#213743;padding:7px 12px;border-radius:6px}
#state[data-mode=recording]{background:#6e2030;border-color:#df6576}
.feeds{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:16px}
figure{margin:0;background:#1b242c;border:1px solid #354753;border-radius:10px;overflow:hidden}
figcaption{padding:10px 14px;font-weight:650}
img{width:100%;aspect-ratio:4/3;object-fit:contain;background:#0a0f13;display:block;color:#a8bbc7}
.controls{margin:20px 0} button{background:#273742;color:inherit;border:1px solid #496574;border-radius:7px;padding:10px 13px;font-size:1rem;cursor:pointer}
button.stop{background:#863940;border-color:#ad555f}
button.primary{background:#126b68;border-color:#46a8a2} button:disabled{opacity:.42;cursor:default}
button:focus-visible{outline:2px solid #9df1e8;outline-offset:3px}
kbd{margin-left:8px;font:12px monospace;color:#b9d6df}
#message{min-height:1.5em;color:#ebd39a} #counts{color:#b3c8d1}
.shortcut-fields{display:flex;gap:12px;flex-wrap:wrap;margin-top:12px}
.shortcut-fields input{width:4em;margin-left:8px;text-transform:uppercase;font:inherit}
summary{cursor:pointer}
@media(max-width:680px){.feeds{grid-template-columns:minmax(0,1fr)}}
</style>
</head>
<body>
<header><h1>SO-101 右臂示範</h1><span id="state">連線中</span></header>
<nav class="controls" aria-label="錄製控制">
<button id="start" class="primary" disabled>開始錄製</button>
<button id="stop" class="stop" disabled>停止錄製</button>
<button id="save" disabled>保留<kbd>Y</kbd></button><button id="discard" disabled>丟棄<kbd>N</kbd></button>
<button id="reset" disabled>重置場景<kbd>R</kbd></button>
<button id="random_reset" disabled>隨機重置<kbd>T</kbd></button>
<button id="quit" disabled>結束<kbd>Q</kbd></button>
</nav>
<p id="counts"></p><p id="message" role="status" aria-live="polite"></p>
<section class="feeds" aria-label="即時相機影像">
<figure><figcaption>右腕相機</figcaption><img id="wrist" alt="等待右腕影像"></figure>
<figure><figcaption>桌面相機</figcaption><img id="table" alt="等待桌面影像"></figure>
</section>
<details class="controls">
<summary>設定開始與停止快捷鍵（預設 Space）</summary>
<div class="shortcut-fields">
<label>開始錄製<input id="start-key" maxlength="1" autocomplete="off"></label>
<label>停止錄製<input id="stop-key" maxlength="1" autocomplete="off"></label>
</div>
<p id="shortcut-note" role="status">填英文字母或數字。留空時使用 Space。</p>
</details>
<script>
const labels={idle:"待命",recording:"錄製中",review:"等待確認",saving:"儲存中",resetting:"重置中",error:"錯誤",closed:"已結束"};
const buttons=["start","stop","save","discard","reset","random_reset","quit"];
const keys={y:"save",n:"discard",r:"reset",t:"random_reset",q:"quit"};
const last={};
let sending=false;
const shortcutStorage="vla.sim.recording-shortcuts";
const shortcutFields=["start-key","stop-key"].map(id=>document.getElementById(id));
const shortcutNote=document.getElementById("shortcut-note");
const validShortcuts=values=>Array.isArray(values)&&values.length===2&&
  values.every(key=>typeof key==="string"&&/^[a-z0-9]?$/.test(key)&&!Object.hasOwn(keys,key))&&
  (!values[0]||values[0]!==values[1]);
let shortcuts=["",""];
try{
  const saved=JSON.parse(localStorage.getItem(shortcutStorage));
  if(validShortcuts(saved))shortcuts=saved;
}catch{}
shortcutFields.forEach((field,index)=>{
  field.value=shortcuts[index];
  field.addEventListener("change",()=>{
    const next=shortcutFields.map(input=>input.value.toLowerCase());
    if(!validShortcuts(next)){
      shortcutNote.textContent="請用不同的英文字母或數字，避免使用 Y、N、R、T、Q。";
      shortcutFields.forEach((input,i)=>input.value=shortcuts[i]);
      return;
    }
    shortcuts=next;
    shortcutNote.textContent="已套用快捷鍵。留空的動作使用 Space。";
    try{localStorage.setItem(shortcutStorage,JSON.stringify(shortcuts));}
    catch{shortcutNote.textContent="已套用至目前頁面。";}
  });
});
function lock(){buttons.forEach(id=>document.getElementById(id).disabled=true);}
async function action(id){
  const button=document.getElementById(id);
  if(sending||button.disabled)return;
  sending=true;lock();
  try{
    const response=await fetch("/command",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({action:id})});
    if(!response.ok)throw Error(await response.text());
  }catch(e){document.getElementById("message").textContent=e.message;}
  finally{sending=false;}
}
buttons.forEach(id=>document.getElementById(id).onclick=()=>action(id));
document.addEventListener("keydown",e=>{
  if(e.defaultPrevented||e.repeat||e.isComposing||e.ctrlKey||e.metaKey||e.altKey||
      e.target.closest("input, textarea, select, [contenteditable]"))return;
  const key=e.key.toLowerCase();
  if(key===" "&&e.target.closest("button, summary"))return;
  const index=document.getElementById("state").dataset.mode==="recording"?1:0;
  const actionId=key===(shortcuts[index]||" ")?buttons[index]:keys[key];
  if(actionId){e.preventDefault();action(actionId);}
});
async function refresh(){
  try{
    const response=await fetch("/status",{cache:"no-store"});
    const s=await response.json();
    document.getElementById("state").textContent=labels[s.mode]||s.mode;
    document.getElementById("state").dataset.mode=s.mode;
    document.getElementById("message").textContent=s.message;
    document.getElementById("counts").textContent=`本段 ${s.frames} 幀 · 已保留 ${s.saved} 段`;
    buttons.forEach(id=>{
      const mode={start:"idle",stop:"recording"}[id];
      const allowed=mode?s.mode===mode&&s.allowed.includes(id):s.allowed.includes(id);
      document.getElementById(id).disabled=sending||!allowed;
    });
    for(const [key,version] of Object.entries(s.previews)){
      if(last[key]!==version){last[key]=version;document.getElementById(key).src=`/preview/${key}?v=${version}`;}
    }
  }catch{
    lock();document.getElementById("state").textContent="離線";
  }
  setTimeout(refresh, 160);
}
refresh();
</script>
</body></html>"""

ALLOWED = {
    "idle": ("toggle", "start", "reset", "random_reset", "quit"),
    "recording": ("toggle", "stop"),
    "review": ("save", "discard"),
    "saving": (),
    "resetting": (),
    "error": ("quit",),
}


class EpisodeControls:
    def __init__(self):
        self.mode = "idle"
        self.message = "Space 開始錄製。錄製完成後請選擇保留或丟棄。"
        self.frames = 0
        self.saved = 0
        self._previews = {}
        self._pending = False
        self._lock = Lock()
        self.commands = SimpleQueue()

    def update(self, *, mode=None, message=None, frames=None, saved=None, complete=False):
        with self._lock:
            if mode is not None:
                self.mode = mode
            if message is not None:
                self.message = message
            if frames is not None:
                self.frames = frames
            if saved is not None:
                self.saved = saved
            if complete:
                self._pending = False

    def request(self, action):
        with self._lock:
            if action == "toggle":
                action = {"idle": "start", "recording": "stop"}.get(self.mode)
            if self._pending or action not in ALLOWED.get(self.mode, ()):
                return False
            self._pending = True
            self.commands.put("toggle" if action in ("start", "stop") else action)
            return True

    def preview(self, name, timestamp, jpeg):
        with self._lock:
            self._previews[name] = (timestamp, jpeg)

    def get_preview(self, name):
        with self._lock:
            return self._previews.get(name)

    def status(self):
        with self._lock:
            return {
                "mode": self.mode,
                "message": self.message,
                "frames": self.frames,
                "saved": self.saved,
                "allowed": () if self._pending else ALLOWED.get(self.mode, ()),
                "previews": {key: timestamp for key, (timestamp, _) in self._previews.items()},
            }


def start_dashboard(controls, port):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def respond(self, status, content_type, content):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            try:
                self.wfile.write(content)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def do_GET(self):
            path = self.path.split("?", 1)[0]
            if path == "/":
                self.respond(200, "text/html; charset=utf-8", PAGE.encode())
            elif path == "/status":
                self.respond(200, "application/json", json.dumps(controls.status()).encode())
            elif path.startswith("/preview/") and (preview := controls.get_preview(path.removeprefix("/preview/"))):
                self.respond(200, "image/jpeg", preview[1])
            else:
                self.respond(404, "text/plain", b"Not found")

        def do_POST(self):
            if self.path != "/command" or self.headers.get_content_type() != "application/json":
                self.respond(400, "text/plain", b"Expected a JSON command")
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length < 256:
                    raise ValueError
                action = json.loads(self.rfile.read(length))["action"]
            except (ValueError, KeyError, TypeError):
                self.respond(400, "text/plain", b"Invalid command")
                return
            if not controls.request(action):
                self.respond(409, "text/plain", b"Command unavailable in the current state")
                return
            self.respond(202, "application/json", b"{}")

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    thread = Thread(target=server.serve_forever, name="episode-dashboard", daemon=True)
    thread.start()
    return server, thread
