"""The controller: keeps the queue, serves the dashboard and hands work to the PCs."""
import argparse
import base64
import hashlib
import hmac
import io
import json
import os
import re
import secrets
import shutil
import socket
import sqlite3
import sys
import threading
import time
import traceback
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from . import VERSION, orders
from .common import MAX_CLOCK_DIFF, NonceCache, open_log, same, sign_request, sign_response
from .store import Store, UserError

HERE = os.path.dirname(os.path.abspath(__file__))
WEB = os.path.join(HERE, "web")
# Written out, because Windows takes them from its registry, where some programs register .js as plain text and browsers then refuse to run it.
PAGE_TYPES = {"html": "text/html; charset=utf-8", "js": "text/javascript; charset=utf-8", "css": "text/css; charset=utf-8", "jpg": "image/jpeg", "ttf": "font/ttf"}
SESSION_DAYS = 30
MAX_BODY = 4 * 1024 * 1024
MAX_PREVIEW = 80 * 1024 * 1024
LOG_DAYS = 30
PREVIEW_TYPES = (".png", ".jpg", ".jpeg")
MAX_THUMB = 2 * 1024 * 1024
FROM_PANEL_ONLY = ("names", "scenes", "copy", "folder", "who", "stem")


def hash_password(password, salt=None):
    salt = salt or secrets.token_hex(16)
    return salt + ":" + hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 400000).hex()


def check_password(password, stored):
    return hmac.compare_digest(hash_password(password, stored.split(":")[0]), stored)


def lan_address():
    """This machine's address on the office network. No data is sent."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("192.0.2.1", 9))
        return s.getsockname()[0]
    except OSError:
        return socket.gethostname()
    finally:
        s.close()


PC_PACKAGE = ("run_agent.py", "run_check.py", "Install on this PC.bat", "Remove from this PC.bat", "Check this PC.bat", "install.ps1")


def picture_type(data):
    return "image/png" if data[:4] == b"\x89PNG" else "image/jpeg" if data[:3] == b"\xff\xd8\xff" else None


def read_json(body):
    """The data of a request, without the values that upset a database or a browser: infinity, endless numbers, half characters."""
    def clean(v):
        if isinstance(v, str):
            return v.encode("utf-8", "replace").decode()
        if isinstance(v, dict):
            return {clean(k): clean(x) for k, x in v.items()}
        if isinstance(v, list):
            return [clean(x) for x in v]
        return None if isinstance(v, (int, float)) and not abs(v) < 2 ** 53 else v          # "not a number" is not smaller than anything
    try:
        d = clean(json.loads(body or b"{}"))
    except (ValueError, RecursionError):
        d = None
    if not isinstance(d, dict):
        raise UserError("The request could not be read.")
    return d


def open_store(data):
    """Opens the database. If a power cut damaged it, the copy from the last hour takes its place, or else an empty one."""
    path, spare = os.path.join(data, "farm.db"), os.path.join(data, "farm-copy.db")
    try:
        return Store(path)
    except sqlite3.DatabaseError as e:
        if type(e) is not sqlite3.DatabaseError:            # in use, no room, no permission: the file itself is fine
            raise
    stamp = time.strftime("%Y%m%d-%H%M%S")
    for source in (spare, None):
        for end in ("", "-wal", "-shm"):
            if os.path.isfile(path + end):
                os.replace(path + end, os.path.join(data, "farm-damaged-%s%s.db%s" % (stamp, "" if source else "-copy", end)))
        if source and not os.path.isfile(source):
            continue
        if source:
            shutil.copyfile(source, path)
        try:
            store = Store(path)
        except sqlite3.DatabaseError:
            if not source:
                raise
            continue
        print("The database was damaged. It is now %s." % ("the copy from " + time.ctime(os.path.getmtime(source)) if source else "empty"))
        store.event("The list of renders was damaged, so %s." % ("a copy from %s is in use" % time.strftime("%H:%M", time.localtime(os.path.getmtime(source))) if source
                                                                 else "Render Hub started with an empty one. Every PC needs a new PC package"), "error")
        return store


class Hub:
    def __init__(self, data):
        os.makedirs(os.path.join(data, "logs"), exist_ok=True)
        self.data = data
        self.store = open_store(data)
        self.key = self.store.setting("farm_key")
        if not self.key:
            self.key = secrets.token_hex(32)
            self.store.set_setting("farm_key", self.key)
        self.panel_key = self.store.setting("panel_key")        # may only add, watch and stop renders
        if not self.panel_key:
            self.panel_key = secrets.token_hex(32)
            self.store.set_setting("panel_key", self.panel_key)
        self.nonces = NonceCache()
        self.lock = threading.Lock()
        self.bad_logins = []
        self.alone = False      # True when only this PC may connect

    def log_path(self, tid):
        if not re.fullmatch(r"[0-9a-f]{32}", tid):
            raise UserError("There is no such log.")
        return os.path.join(self.data, "logs", tid + ".log")

    def works_alone(self):
        self.alone = True
        self.store.local_copies = os.path.join(self.data, "scene copies")

    def thumb_path(self, jid, idx):
        return os.path.join(self.data, "thumbs", str(int(jid)), "%d.pic" % int(idx))

    def keep_thumb(self, wid, d):
        """A small preview made by the PC that rendered the picture."""
        try:
            jid, idx, data = int(d["job"]), int(d["idx"]), base64.b64decode(d["data"])
        except (KeyError, TypeError, ValueError):
            return
        if picture_type(data) and len(data) <= MAX_THUMB and self.store.may_add_thumb(wid, jid, idx):
            path = self.thumb_path(jid, idx)
            try:
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path + ".new", "wb") as f:
                    f.write(data)
                os.replace(path + ".new", path)
            except OSError as e:                # no room on the drive, for example. The render itself goes on
                return print("A preview could not be saved: %s" % e)
            for i in self.store.add_thumb(jid, idx):
                try:
                    os.remove(self.thumb_path(jid, i))
                except OSError:
                    pass

    def keep_log(self, tid, text):
        try:
            with open(self.log_path(tid), "w", encoding="utf-8", errors="replace") as f:
                f.write(text)
        except OSError as e:
            print("A log could not be saved: %s" % e)

    def tidy(self):
        """Once an hour: a spare copy of the database, and away with what nobody can open any more."""
        while True:
            for step in (lambda: self.store.copy_to(os.path.join(self.data, "farm-copy.db")), self.store.forget_old, lambda: orders.tidy_copies(self.store), self.tidy_files):
                try:
                    step()
                except Exception:
                    traceback.print_exc()
            time.sleep(3600)

    def tidy_files(self):
        """Previews and logs of renders that are no longer on the list, and logs older than a month."""
        thumbs, logs = os.path.join(self.data, "thumbs"), os.path.join(self.data, "logs")
        found = os.listdir(thumbs) if os.path.isdir(thumbs) else [], os.listdir(logs)            # first the files, then what is known: new ones arrive all the time
        jobs, tasks = ({str(r["id"]) for r in self.store.q("SELECT id FROM %s" % table)} for table in ("jobs", "tasks"))
        for name in found[0]:
            if name.isdigit() and name not in jobs:
                shutil.rmtree(os.path.join(thumbs, name), ignore_errors=True)
        for name in found[1]:
            path = os.path.join(logs, name)
            try:
                if name.endswith(".log") and (name[:-4] not in tasks or time.time() - os.path.getmtime(path) > LOG_DAYS * 86400):
                    os.remove(path)
            except OSError:
                pass

    def pc_files(self, address):
        """The two files that point a PC at this controller: one for its agent, one for the panel in 3ds Max."""
        return {"worker.json": json.dumps({"controller": address, "key": self.key}, indent=2),
                "panel.json": json.dumps({"controller": address, "key": self.panel_key}, indent=2)}

    def new_session(self):
        token = secrets.token_urlsafe(32)
        with self.lock:
            now = time.time()
            sessions = {k: v for k, v in (self.store.setting("sessions") or {}).items() if v > now}
            sessions[hashlib.sha256(token.encode()).hexdigest()] = now + SESSION_DAYS * 86400
            self.store.set_setting("sessions", sessions)
        return token

    def valid_session(self, token):
        if not token:
            return False
        return (self.store.setting("sessions") or {}).get(hashlib.sha256(token.encode()).hexdigest(), 0) > time.time()

    def login(self, password, address=""):
        with self.lock:
            now = time.time()
            self.bad_logins = [t for t in self.bad_logins if now - t[0] < 300]
            if len([t for t in self.bad_logins if t[1] == address]) >= 10:
                raise UserError("Too many wrong passwords. Wait five minutes and try again.")
            this = (now, address, secrets.token_hex(8))
            self.bad_logins.append(this)                # counts as wrong until it proves right, so many at once don't slip through
        if not check_password(password, self.store.setting("password")):
            raise UserError("That password is not right.")
        with self.lock:
            self.bad_logins = [t for t in self.bad_logins if t is not this]
        return self.new_session()

    def end_session(self, token):
        with self.lock:
            sessions = self.store.setting("sessions") or {}
            sessions.pop(hashlib.sha256(token.encode()).hexdigest(), None)
            self.store.set_setting("sessions", sessions)

    def worker_package(self, address):
        """A zip with everything one PC needs, already pointed at this controller."""
        root, buf = os.path.dirname(HERE), io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for folder, dirs, files in os.walk(HERE):
                dirs[:] = [d for d in dirs if d not in ("__pycache__", "web")]
                for f in files:
                    if f.endswith((".py", ".ms", ".mcr", ".xml", ".png", ".ttf", ".txt")) and f not in ("controller.py", "store.py", "orders.py"):
                        full = os.path.join(folder, f)
                        z.write(full, "RenderHub/" + os.path.relpath(full, root).replace(os.sep, "/"))
            for f in PC_PACKAGE:
                z.write(os.path.join(root, f), "RenderHub/" + f)
            for f, text in self.pc_files(address).items():
                z.writestr("RenderHub/" + f, text)
        return buf.getvalue()


class Handler(BaseHTTPRequestHandler):
    server_version = "RenderHub"
    sys_version = ""
    protocol_version = "HTTP/1.1"
    timeout = 60
    hub = None

    def log_message(self, *a):
        pass

    # -- replies ----------------------------------------------------------
    def reply(self, code, body=b"", ctype="application/json", headers=(), size=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body) if size is None else size))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; img-src 'self' blob: data:; style-src 'self' 'unsafe-inline'")
        sent = {k.lower() for k, _ in headers}
        if "cache-control" not in sent:
            self.send_header("Cache-Control", "no-store")
        for k, v in headers:
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def picture(self, path, headers=()):
        """Sends a picture piece by piece, so that many large ones at once don't fill the memory. False when it is not there."""
        try:
            f = open(path, "rb")
        except (OSError, ValueError):
            return False
        with f:
            try:
                size, part = os.fstat(f.fileno()).st_size, f.read(1 << 18)
            except OSError:
                return False
            if not picture_type(part) or size > MAX_PREVIEW:
                return False
            self.reply(200, b"", picture_type(part), headers, size)
            left = size
            while left > 0 and part:
                self.wfile.write(part[:left])
                left -= len(part)
                try:
                    part = f.read(1 << 18)
                except OSError:                 # the NAS went away in the middle of it
                    part = b""
            if left > 0:
                self.close_connection = True
        return True

    def json(self, data, code=200, headers=()):
        self.reply(code, json.dumps(data).encode(), headers=headers)

    def error(self, text, code=400):
        self.json({"error": text}, code)

    def body(self):
        size = self.headers.get("Content-Length") or "0"
        if not re.fullmatch(r"[0-9]{1,15}", size) or self.headers.get("Transfer-Encoding"):
            self.close_connection = True
            raise UserError("The request could not be read.")
        size = left = int(size)
        if size > MAX_BODY:
            while left and size < 16 * MAX_BODY:            # the sender only listens once it is through
                part = self.rfile.read(min(left, 1 << 20))
                left -= len(part) or left
            self.close_connection = True
            raise UserError("That request is too large.")
        return self.rfile.read(size) if size else b""

    def token(self):
        m = re.search(r"(?:^|;\s*)hub=([\w-]+)", self.headers.get("Cookie") or "")
        return m.group(1) if m else None

    def is_local(self):
        return self.client_address[0] in ("127.0.0.1", "::1")

    def cookie(self, token):
        return [("Set-Cookie", "hub=%s; Path=/; HttpOnly; SameSite=Strict; Max-Age=%d" % (token, SESSION_DAYS * 86400))]

    # -- routes -----------------------------------------------------------
    def do_GET(self):
        self.guard(self.get)

    def do_POST(self):
        self.guard(self.post)

    def guard(self, fn):
        try:
            fn()
        except UserError as e:
            self.error(str(e))
        except (ConnectionError, socket.timeout):
            self.close_connection = True
        except Exception as e:
            traceback.print_exc()
            self.close_connection = True
            full = isinstance(e, sqlite3.OperationalError) and "full" in str(e)
            try:
                self.error("The drive of the controller PC is full. Free some space there." if full else
                           "Something went wrong in the controller. Its log has the details.", 500)
            except OSError:
                pass

    def get(self):
        url = urlsplit(self.path)
        path, query, store = url.path, parse_qs(url.query), self.hub.store
        m = re.fullmatch(r"/(|index\.html|app\.js|water\.js|style\.css|look/[\w-]+\.(?:jpg|ttf))", path)
        if m:
            name = m.group(1) or "index.html"
            with open(os.path.join(WEB, *name.split("/")), "rb") as f:
                return self.reply(200, f.read(), PAGE_TYPES[name.rsplit(".", 1)[1]],
                                  [("Cache-Control", "max-age=604800" if name.startswith("look/") else "no-cache")])
        if path == "/api/session":
            return self.json({"set_up": bool(store.setting("password")), "signed_in": self.hub.valid_session(self.token()),
                              "local": self.is_local()})
        if not self.hub.valid_session(self.token()):
            return self.error("Sign in first.", 401)
        if path == "/api/state":
            return self.json(dict(store.state(), version=VERSION, alone=self.hub.alone, host=socket.gethostname()))
        m = re.fullmatch(r"/api/jobs/([0-9]{1,15})", path)
        if m:
            return self.json(store.job_detail(int(m.group(1))))
        m = re.fullmatch(r"/api/jobs/([0-9]{1,15})/preview", path)
        if m:
            unit = query.get("unit", [""])[0]
            unit = int(unit) if re.fullmatch(r"[0-9]{1,15}", unit) else None
            small = unit is not None and self.hub.thumb_path(m.group(1), unit)
            # The address contains the time of the picture, so the browser may keep it.
            if small and query.get("full") != ["1"] and self.picture(small, [("Cache-Control", "private, max-age=86400")]):
                return
            file = store.unit_file(int(m.group(1)), unit) or ""
            if os.path.splitext(file)[1].lower() in PREVIEW_TYPES and self.picture(file) or small and self.picture(small):
                return
            return self.error("There is no preview for this picture.", 404)
        m = re.fullmatch(r"/api/tasks/([0-9a-f]{32})/log", path)
        if m:
            try:
                with open(self.hub.log_path(m.group(1)), "rb") as f:
                    return self.reply(200, f.read(), "text/plain; charset=utf-8")
            except FileNotFoundError:
                return self.error("There is no log for this part.", 404)
        if path == "/api/worker-package":
            host = self.headers.get("Host") or ""
            name, _, port = host.partition(":")
            if name in ("localhost", "127.0.0.1", "[", ""):
                name = lan_address()
            address = "http://%s:%d" % (name, self.server.server_address[1])
            return self.reply(200, self.hub.worker_package(address), "application/zip",
                              [("Content-Disposition", 'attachment; filename="RenderHub-PC.zip"')])
        self.error("Not found.", 404)

    def post(self):
        path, body, store = urlsplit(self.path).path, self.body(), self.hub.store
        if path.startswith("/api/agent/"):
            return self.agent(path, body)
        if path.startswith("/api/panel/"):
            return self.panel(path, body)
        # Browsers cannot send this header from another site without permission, which we never give.
        if self.headers.get("X-Hub") != "1":
            return self.error("Refused.", 403)
        d = read_json(body)
        if path == "/api/setup":
            if store.setting("password"):
                raise UserError("A password is already set.")
            if not self.is_local():
                raise UserError("Open the dashboard on the controller PC itself to choose the first password.")
            if len(str(d.get("password") or "")) < 8:
                raise UserError("Use at least 8 characters.")
            password = hash_password(str(d["password"]))
            with store.lock:
                if store.setting("password"):               # somebody else was faster by a blink
                    raise UserError("A password is already set.")
                store.set_setting("password", password)
            return self.json({"ok": True}, headers=self.cookie(self.hub.new_session()))
        if path == "/api/login":
            if not store.setting("password"):
                raise UserError("Choose a password on the controller PC first.")
            return self.json({"ok": True}, headers=self.cookie(self.hub.login(str(d.get("password") or ""), self.client_address[0])))
        if not self.hub.valid_session(self.token()):
            return self.error("Sign in first.", 401)
        if path == "/api/logout":
            self.hub.end_session(self.token())
            return self.json({"ok": True})
        if path == "/api/jobs":
            return self.json({"id": store.create_job({k: v for k, v in d.items() if k not in FROM_PANEL_ONLY})})
        if path == "/api/options":
            return self.json(store.set_options(d))
        m = re.fullmatch(r"/api/jobs/([0-9]{1,15})", path)
        if m:
            store.job_action(int(m.group(1)), str(d.get("action")), d.get("value"))
            return self.json({"ok": True})
        m = re.fullmatch(r"/api/workers/([\w-]{1,64})", path)
        if m:
            store.worker_action(m.group(1), d)
            return self.json({"ok": True})
        self.error("Not found.", 404)

    def signed(self, key, path, body):
        """Checks a request from a PC or a panel. Returns who sent it and the number to sign the reply with, or None."""
        hub, h = self.hub, self.headers
        stamp, nonce, who = h.get("X-Hub-Time") or "", h.get("X-Hub-Nonce") or "", h.get("X-Hub-Worker") or ""
        good = same(h.get("X-Hub-Sign"), sign_request(key, "POST", path + "|" + who, stamp, nonce, body))
        if not good or not re.fullmatch(r"[\w-]{8,64}", who):
            self.error("This PC's farm key is not right. Download the PC package again.", 403)
        elif not re.fullmatch(r"[0-9]{1,15}", stamp) or abs(time.time() - int(stamp)) > MAX_CLOCK_DIFF:
            # The sender learns the right time and makes up for its own clock from then on.
            self.signed_reply(key, nonce, {"error": "This PC's clock differs too much from the controller's.", "now": time.time()}, 403)
        else:
            with hub.lock:
                fresh = hub.nonces.fresh(nonce)
            if fresh:
                return who, nonce
            self.error("Repeated request.", 403)
        return None

    def agent(self, path, body):
        """Requests from the PCs carry a signature made with the farm key; replies are signed too."""
        hub, sender = self.hub, self.signed(self.hub.key, path, body)
        if not sender:
            return
        wid, nonce = sender
        d = read_json(body)
        log, thumb, task = d.pop("log", None), d.pop("thumb", None), d.get("task")
        tid = str(d.get("id") or (task.get("id") if isinstance(task, dict) else "") or "")
        if log and re.fullmatch(r"[0-9a-f]{32}", tid):
            hub.keep_log(tid, str(log))
        if path == "/api/agent/sync":
            out = hub.store.sync(wid, d)
            if thumb:
                hub.keep_thumb(wid, thumb)
        elif path == "/api/agent/finish":
            hub.store.finish(wid, d)
            out = {"ok": True}
        else:
            return self.error("Not found.", 404)
        self.signed_reply(hub.key, nonce, out)

    def panel(self, path, body):
        """Requests from the panel in 3ds Max. Its key can add, watch and stop renders, and nothing else."""
        hub, sender = self.hub, self.signed(self.hub.panel_key, path, body)
        if not sender:
            return
        d, store = read_json(body), self.hub.store
        if path == "/api/panel/status":
            ids = d.get("jobs") if isinstance(d.get("jobs"), list) else []
            out = {"farm": orders.farm(store), "jobs": orders.progress(store, [i for i in ids if isinstance(i, int)])}
        elif path == "/api/panel/render":
            out = {"jobs": orders.place(store, d)}
        elif path == "/api/panel/stop":
            with store.lock:
                jid = d.get("job") if isinstance(d.get("job"), int) else 0
                j = store.one("SELECT params FROM jobs WHERE id=?", jid)
                if not j or not json.loads(j["params"]).get("folder"):
                    raise UserError("That render was not sent from 3ds Max.")
                store.job_action(jid, "cancel")
            out = {"ok": True}
        else:
            return self.error("Not found.", 404)
        self.signed_reply(hub.panel_key, sender[1], out)

    def signed_reply(self, key, nonce, out, code=200):
        data = json.dumps(out).encode()
        self.reply(code, data, headers=[("X-Hub-Sign", sign_response(key, nonce, data))])


class Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 256
    allow_reuse_address = os.name != "nt"   # on Windows this would let two controllers share a port

    def handle_error(self, request, client_address):
        if not isinstance(sys.exc_info()[1], (ConnectionError, socket.timeout)):       # a browser that was closed is no error
            super().handle_error(request, client_address)


def make_server(data, host="0.0.0.0", port=8750, hub=None):
    hub = hub or Hub(data)
    handler = type("BoundHandler", (Handler,), {"hub": hub})
    server = Server((host, port), handler)
    server.hub = hub
    return server


def main():
    ap = argparse.ArgumentParser(description="Render Hub controller")
    ap.add_argument("--data", default=os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "RenderHub", "controller-data"))
    ap.add_argument("--host", help="address to listen on (normally chosen by the installer)")
    ap.add_argument("--only-this-pc", choices=("yes", "no"), help="remember whether other PCs may connect, then stop")
    ap.add_argument("--write-pc-files", metavar="FOLDER", help="write the files that connect this same PC, then stop")
    ap.add_argument("--port", type=int, default=8750)
    ap.add_argument("--reset-password", action="store_true", help="forget the password and sign everyone out")
    a = ap.parse_args()
    os.makedirs(a.data, exist_ok=True)
    if a.reset_password:
        store = Hub(a.data).store
        store.set_setting("password", None)
        store.set_setting("sessions", {})
        print("Open http://localhost:%d on this PC to choose a new password." % a.port)
        return
    if a.only_this_pc or a.write_pc_files:
        hub = Hub(a.data)
        if a.only_this_pc:
            hub.store.set_setting("only_this_pc", a.only_this_pc == "yes")
        for name, text in hub.pc_files("http://127.0.0.1:%d" % a.port).items() if a.write_pc_files else ():
            with open(os.path.join(a.write_pc_files, name), "w", encoding="utf-8") as f:
                f.write(text)
        return
    if sys.stdout is None:   # started without a window
        sys.stdout = sys.stderr = open_log(os.path.join(a.data, "controller.log"))
    hub = Hub(a.data)
    alone = bool(hub.store.setting("only_this_pc"))
    server = make_server(a.data, a.host or ("127.0.0.1" if alone else "0.0.0.0"), a.port, hub)
    if alone and not a.host:
        server.hub.works_alone()
    threading.Thread(target=server.hub.tidy, daemon=True).start()
    print("Render Hub is running. Dashboard: http://localhost:%d  (%s)" % (
        a.port, "only this PC can connect" if server.hub.alone else "other PCs: http://%s:%d" % (lan_address(), a.port)))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
