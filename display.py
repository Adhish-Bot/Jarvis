"""
display.py - runs the little local web server that feeds the two windows
(avatar orb + output panel), and opens those windows for you.

Only listens on 127.0.0.1, which means ONLY this computer can connect.
"""

import json
import os
import queue
import shutil
import subprocess
import threading
import time
import webbrowser
import datetime
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import urlparse, parse_qs

from dotenv import load_dotenv

BASE_DIR = Path(__file__).parent
load_dotenv(BASE_DIR / ".env")

WEB_DIR = BASE_DIR / "web"
HOST = "127.0.0.1"
PORT = int(os.getenv("JARVIS_PORT", "8765"))
PAGES = {"/avatar.html", "/panel.html"}   # the only files the server will hand out

_lock = threading.RLock()
_subscribers = []    # (view_name, queue) for each open window
_backlog = []        # recent messages, replayed to a window when it (re)connects
_state = "offline"
_server = None


# ---------- sending messages to the windows ----------

def _now():
    return datetime.datetime.now().strftime("%I:%M %p").lstrip("0")


def _broadcast(event, remember=False):
    data = json.dumps(event, ensure_ascii=False)
    with _lock:
        if remember:
            _backlog.append(data)
            del _backlog[:-60]          # keep the last 60 items
        for _, q in _subscribers:
            q.put(data)


def set_state(state):
    """state: idle, listening, thinking, speaking or offline"""
    global _state
    _state = state
    _broadcast({"type": "state", "state": state})


def show_user(text):
    _broadcast({"type": "user", "text": text, "time": _now()}, remember=True)


def show_jarvis(speech, screen=""):
    _broadcast({"type": "jarvis", "text": speech, "screen": screen, "time": _now()},
               remember=True)


def show_card(kind, **data):
    """kind: 'weather', 'info' (title + body), or 'table' (title, columns, rows)"""
    _broadcast({"type": "card", "kind": kind, "data": data, "time": _now()}, remember=True)


def clear():
    with _lock:
        _backlog.clear()
    _broadcast({"type": "clear"})


# ---------- the web server ----------

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):    # keep the terminal quiet
        pass

    def do_GET(self):
        url = urlparse(self.path)
        if url.path == "/events":
            view = parse_qs(url.query).get("view", ["?"])[0]
            return self._events(view)

        name = "/panel.html" if url.path == "/" else url.path
        if name in PAGES:
            file = WEB_DIR / name.lstrip("/")
            if file.exists():
                body = file.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
        self.send_error(404)

    def _send(self, data):
        self.wfile.write(f"data: {data}\n\n".encode("utf-8"))
        self.wfile.flush()

    def _events(self, view):
        """A live stream of updates to one window (Server-Sent Events)."""
        q = queue.Queue()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        with _lock:
            _subscribers.append((view, q))
            replay = list(_backlog)
            state = _state
        try:
            self._send(json.dumps({"type": "state", "state": state}))
            for item in replay:
                self._send(item)
            while True:
                try:
                    self._send(q.get(timeout=15))
                except queue.Empty:
                    self.wfile.write(b": ping\n\n")   # keeps the connection alive
                    self.wfile.flush()
        except OSError:
            pass    # the window was closed
        finally:
            with _lock:
                _subscribers.remove((view, q))


def start():
    """Start the server in the background. Returns True if it worked."""
    global _server
    try:
        _server = ThreadingHTTPServer((HOST, PORT), Handler)
    except OSError as error:
        print(f"  [note] Could not start the display server on port {PORT} ({error}).")
        print("  [note] Is another Jarvis already running? Or set JARVIS_PORT in .env.")
        return False
    threading.Thread(target=_server.serve_forever, daemon=True).start()
    return True


# ---------- opening the windows ----------

def _connected(view):
    with _lock:
        return any(v == view for v, _ in _subscribers)


def _browser_path():
    candidates = [
        os.getenv("JARVIS_BROWSER"),
        shutil.which("msedge"),
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ]
    for path in candidates:
        if path and Path(path).exists():
            return path
    return None


def _open_window(page, size, position):
    url = f"http://{HOST}:{PORT}/{page}"
    exe = _browser_path()
    if exe:
        subprocess.Popen([exe, f"--app={url}", f"--window-size={size}",
                          f"--window-position={position}"])
    else:
        webbrowser.open(url)    # last resort: a normal browser tab


def ensure_windows():
    """Open the avatar and output windows (skips any that are already open)."""
    if os.getenv("JARVIS_OPEN_WINDOWS", "1") == "0":
        print(f"  Open these yourself:  http://{HOST}:{PORT}/avatar.html  and  /panel.html")
        return
    time.sleep(3.5)    # give windows left open from last time a moment to reconnect
    if not _connected("avatar"):
        _open_window("avatar.html", "420,480", "40,40")
    if not _connected("panel"):
        _open_window("panel.html", "780,840", "500,40")