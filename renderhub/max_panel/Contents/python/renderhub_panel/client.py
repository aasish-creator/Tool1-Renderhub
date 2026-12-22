"""Talks to the Render Hub controller. Every message is signed with the panel's own key."""
import json
import os
import re
import secrets
import socket
import time
import urllib.error
import urllib.request

try:
    from .common import same, sign_request, sign_response          # copied here by the installer
except ImportError:
    from renderhub.common import same, sign_request, sign_response


class PanelError(Exception):
    """A message for the person at the panel."""


def home():
    return os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "RenderHub")


def config(folder=None):
    try:
        with open(os.path.join(folder or home(), "panel.json"), encoding="utf-8-sig") as f:
            c = json.load(f)
        return {"controller": c["controller"].rstrip("/"), "key": c["key"]}
    except (OSError, ValueError, KeyError, AttributeError):
        raise PanelError("This PC isn't connected to Render Hub yet. Install Render Hub on it first.")


class Client:
    def __init__(self, conf):
        self.url, self.key, self.offset = conf["controller"], conf["key"], 0         # offset: how much the controller's clock is ahead
        self.who = "panel-" + (re.sub(r"[^\w-]", "-", socket.gethostname(), flags=re.ASCII)[:50] or "pc")

    def pack(self, action, data):
        """(address, headers, body, number that the reply has to be signed with)"""
        path, body = "/api/panel/" + action, json.dumps(data).encode()
        stamp, nonce = str(int(time.time() + self.offset)), secrets.token_hex(16)
        return self.url + path, {"Content-Type": "application/json", "X-Hub-Worker": self.who, "X-Hub-Time": stamp, "X-Hub-Nonce": nonce,
                                 "X-Hub-Sign": sign_request(self.key, "POST", path + "|" + self.who, stamp, nonce, body)}, body, nonce

    def unpack(self, status, sign, body, nonce):
        if status == 200:
            if not same(sign, sign_response(self.key, nonce, body)):
                raise PanelError("The reply did not come from our Render Hub controller.")
            return json.loads(body)
        try:
            answer = json.loads(body)
            text = str(answer["error"])
        except (ValueError, KeyError, TypeError):
            raise PanelError("Render Hub is not answering. Is the controller PC switched on?")
        if answer.get("now") and same(sign, sign_response(self.key, nonce, body)):
            self.offset = answer["now"] - time.time()
            raise PanelError("This PC's clock was wrong. Render Hub makes up for it now. Try again.")
        raise PanelError(text)

    def send(self, action, data, ok, bad):
        """Waits for the answer. The panel uses Qt instead, which doesn't make 3ds Max wait (see view.py)."""
        url, headers, body, nonce = self.pack(action, data)
        try:
            try:
                with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
                        urllib.request.Request(url, body, headers), timeout=10) as r:
                    answer = self.unpack(r.status, r.headers.get("X-Hub-Sign"), r.read(), nonce)
            except urllib.error.HTTPError as e:
                answer = self.unpack(e.code, e.headers.get("X-Hub-Sign"), e.read(), nonce)
            except OSError:
                raise PanelError("Render Hub is not answering. Is the controller PC switched on?")
        except PanelError as e:
            return bad(str(e))
        ok(answer)
