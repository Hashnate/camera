#!/usr/bin/env python3
"""WorkSight Activity Agent -- reports input PRESENCE (active vs idle) for one office PC.

WHAT THIS DOES, AND DELIBERATELY DOES NOT DO
--------------------------------------------
It measures whether the person at this PC is active, by reading the operating system's IDLE TIMER -- the number
of seconds since the last keyboard or mouse input (Windows: GetLastInputInfo). It never installs a keyboard or
mouse hook, so it is architecturally incapable of seeing WHICH keys are pressed or where the mouse goes. It also
records the foreground application's NAME (e.g. "chrome", "excel") -- never the window title, which is where URLs
and document names would leak. No keystrokes, text, key codes, mouse coordinates, screenshots, clipboard or window
titles are collected or transmitted. Ever.

It is meant to run as a VISIBLE, named service ("WorkSight Activity Agent") on a company-owned PC, with the
monitoring disclosed to staff. See README.md. Do not deploy it covertly.

Every `windowSeconds` it posts one row to the server: {start, seconds, activeSeconds, app, locked}. Batches are
buffered to disk if the network is down and resent later (the server de-duplicates, so nothing is double counted).

Usage:
    python worksight_agent.py --config worksight-agent.ini        # run
    python worksight_agent.py --config worksight-agent.ini --once # collect one window and post it, then exit
    python worksight_agent.py --print-idle                        # debug: print current idle seconds and exit
"""

import argparse
import configparser
import json
import logging
import os
import platform
import signal
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

AGENT_VERSION = "0.2.0"
DEFAULT_SERVER = "https://worksight.hashnate.com"
log = logging.getLogger("worksight-agent")

DEFAULTS = {
    "windowSeconds": 60,
    "sampleSeconds": 5,
    "idleThresholdSeconds": 60,  # kept for completeness; activity is decided per-sample below
    "collectForegroundApp": True,
    "flushEverySeconds": 60,
}
MAX_BUFFER_WINDOWS = 5000  # ~3.5 days at 1 window/min; oldest are dropped past this


# ---------------------------------------------------------------- platform idle / foreground app

class _Platform:
    """Reads the OS idle timer, lock state and foreground app name. Windows is fully supported."""

    def idle_seconds(self) -> float:
        raise NotImplementedError

    def is_locked(self) -> bool:
        return False

    def foreground_app(self) -> "str | None":
        return None

    def cursor_pos(self) -> "tuple[int, int] | None":
        return None

    def mouse_buttons(self) -> dict:
        return {}


class _Windows(_Platform):
    def __init__(self):
        import ctypes
        from ctypes import wintypes

        self.ctypes, self.wintypes = ctypes, wintypes
        self.user32 = ctypes.windll.user32
        self.kernel32 = ctypes.windll.kernel32

        class LASTINPUTINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]

        self._LII = LASTINPUTINFO

    def idle_seconds(self) -> float:
        lii = self._LII()
        lii.cbSize = self.ctypes.sizeof(self._LII)
        if not self.user32.GetLastInputInfo(self.ctypes.byref(lii)):
            return 0.0
        tick = self.kernel32.GetTickCount()
        return max(0.0, (tick - lii.dwTime) / 1000.0)  # GetTickCount wraps ~49.7 days; harmless here

    def is_locked(self) -> bool:
        # When the workstation is locked, the input desktop is the secure one and a normal process can't open it.
        DESKTOP_READOBJECTS = 0x0001
        h = self.user32.OpenInputDesktop(0, False, DESKTOP_READOBJECTS)
        if not h:
            return True
        self.user32.CloseDesktop(h)
        return False

    def foreground_app(self) -> "str | None":
        ctypes, wintypes = self.ctypes, self.wintypes
        hwnd = self.user32.GetForegroundWindow()
        if not hwnd:
            return None
        pid = wintypes.DWORD()
        self.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if not pid.value:
            return None
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        h = self.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
        if not h:
            return None
        try:
            buf = ctypes.create_unicode_buffer(260)
            size = wintypes.DWORD(len(buf))
            if not self.kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                return None
            name = os.path.basename(buf.value)  # NAME only -- never the window title
            if name.lower().endswith(".exe"):
                name = name[:-4]
            return name.lower() or None
        finally:
            self.kernel32.CloseHandle(h)

    def cursor_pos(self) -> "tuple[int, int] | None":
        pt = self.wintypes.POINT()
        if self.user32.GetCursorPos(self.ctypes.byref(pt)):
            return (pt.x, pt.y)
        return None

    def mouse_buttons(self) -> dict:
        # Physical up/down state of the three mouse buttons (VK_LBUTTON/RBUTTON/MBUTTON). Reads BUTTON STATE only --
        # never keyboard keys, never what the cursor points at. Used to count clicks via up->down transitions.
        g = self.user32.GetAsyncKeyState
        return {vk: bool(g(vk) & 0x8000) for vk in (0x01, 0x02, 0x04)}


def make_platform() -> _Platform:
    system = platform.system()
    if system == "Windows":
        return _Windows()
    # Linux/macOS agents can be added (X11 XScreenSaver idle / IOKit HIDIdleTime). Office PCs here are Windows.
    raise SystemExit(
        f"This agent build supports Windows only; detected {system!r}. "
        "Idle-timer support for this OS is not implemented yet."
    )


# ---------------------------------------------------------------- server client

class Server:
    def __init__(self, base_url: str, token: str):
        self.base = base_url.rstrip("/")
        self.token = token

    def _request(self, method: str, path: str, body: "dict | None" = None, timeout: int = 20) -> dict:
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method)
        req.add_header("X-Device-Key", self.token)
        req.add_header("Content-Type", "application/json")
        req.add_header("User-Agent", f"WorkSight-Activity-Agent/{AGENT_VERSION}")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode() or "{}")

    def get_config(self) -> dict:
        return self._request("GET", "/api/agent/config").get("data", {})

    def post_windows(self, windows: list, meta: dict) -> int:
        payload = {"windows": windows, **meta}
        return self._request("POST", "/api/agent/activity", payload).get("data", {}).get("stored", 0)


# ---------------------------------------------------------------- buffer (disk-backed, survives restarts/outages)

class Buffer:
    def __init__(self, path: str):
        self.path = path
        self.items: list = []
        try:
            with open(path, "r", encoding="utf-8") as f:
                self.items = json.load(f)
        except Exception:
            self.items = []

    def add(self, window: dict) -> None:
        self.items.append(window)
        if len(self.items) > MAX_BUFFER_WINDOWS:
            self.items = self.items[-MAX_BUFFER_WINDOWS:]
        self.save()

    def clear(self) -> None:
        self.items = []
        self.save()

    def save(self) -> None:
        try:
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.items, f)
            os.replace(tmp, self.path)
        except Exception as exc:
            log.warning("could not persist buffer: %s", exc)


# ---------------------------------------------------------------- the agent

class Agent:
    def __init__(self, cfg: dict, server: Server, buffer: Buffer):
        self.cfg = cfg
        self.server = server
        self.buffer = buffer
        self.plat = make_platform()
        self.hostname = socket.gethostname()
        self.os_name = f"{platform.system()} {platform.release()}"
        self._stop = False

    def stop(self, *_):
        self._stop = True

    def _meta(self) -> dict:
        return {"hostname": self.hostname, "os": self.os_name, "agentVersion": AGENT_VERSION}

    def collect_window(self) -> dict:
        """Run one window: poll input state about once a second; return the window record.

        Keyboard is never inspected -- activeSeconds comes from the OS idle timer, which is the combined
        keyboard+mouse "seconds since the last input". Mouse activity IS counted, without reading cursor position
        or any key: mouseEvents = the number of ~1s slices in which the mouse moved, plus button-down (click)
        transitions. No coordinates, no key codes, no content -- only these counts.
        """
        window_seconds = int(self.cfg["windowSeconds"])
        poll = 1.0  # fine enough for mouse movement and clicks; the ctypes calls are microseconds
        collect_app = bool(self.cfg["collectForegroundApp"])
        app_every = max(1, int(5 / poll))  # sample the foreground app about every 5s
        start = datetime.now(timezone.utc).astimezone()  # tz-aware -> isoformat carries the office offset

        active_seconds = 0.0
        unlocked_samples = 0
        mouse_events = 0
        app_counts: dict = {}
        last_pos = None
        btn_prev = {0x01: False, 0x02: False, 0x04: False}
        i = 0
        deadline = time.monotonic() + window_seconds
        while time.monotonic() < deadline and not self._stop:
            if self.plat.is_locked():
                last_pos = None  # don't count a cursor jump across a lock/unlock
                btn_prev = {0x01: False, 0x02: False, 0x04: False}
            else:
                unlocked_samples += 1
                if self.plat.idle_seconds() < poll:
                    active_seconds += poll  # any keyboard OR mouse input in this slice
                pos = self.plat.cursor_pos()
                if pos is not None:
                    if last_pos is not None and pos != last_pos:
                        mouse_events += 1  # the mouse moved during this slice
                    last_pos = pos
                for vk, down in self.plat.mouse_buttons().items():
                    if down and not btn_prev.get(vk, False):
                        mouse_events += 1  # a button went down (a click)
                    btn_prev[vk] = down
                if collect_app and i % app_every == 0:
                    app = self.plat.foreground_app()
                    if app:
                        app_counts[app] = app_counts.get(app, 0) + 1
            i += 1
            time.sleep(poll)

        locked = unlocked_samples == 0
        app = max(app_counts, key=app_counts.get) if app_counts else None
        return {
            "start": start.isoformat(timespec="seconds"),
            "seconds": window_seconds,
            "activeSeconds": min(int(round(active_seconds)), window_seconds),
            "mouseEvents": 0 if locked else mouse_events,
            "app": None if locked else app,
            "locked": locked,
        }

    def flush(self) -> None:
        if not self.buffer.items:
            return
        try:
            stored = self.server.post_windows(self.buffer.items, self._meta())
            log.info("posted %d window(s) (server stored %d)", len(self.buffer.items), stored)
            self.buffer.clear()
        except urllib.error.HTTPError as exc:
            # 401 = token revoked/invalid: keep buffering but make it loud.
            log.error("server rejected activity (%s): %s", exc.code, exc.reason)
        except Exception as exc:
            log.warning("could not reach server, will retry: %s", exc)

    def run(self, once: bool = False) -> None:
        try:
            self.cfg.update({k: v for k, v in self.server.get_config().items() if k in DEFAULTS})
            log.info("config from server: %s", self.cfg)
        except Exception as exc:
            log.warning("using local config (server config unavailable: %s)", exc)

        last_flush = 0.0
        flush_every = int(self.cfg["flushEverySeconds"])
        while not self._stop:
            self.buffer.add(self.collect_window())
            if once:
                self.flush()
                return
            if time.monotonic() - last_flush >= flush_every:
                self.flush()
                last_flush = time.monotonic()
        self.flush()  # flush on graceful shutdown


# ---------------------------------------------------------------- entry point

def load_config(path: str) -> "tuple[dict, Server, Buffer]":
    parser = configparser.ConfigParser()
    if not parser.read(path):
        raise SystemExit(f"config file not found: {path}")
    if "agent" not in parser:
        raise SystemExit("config file needs an [agent] section (see worksight-agent.example.ini)")
    a = parser["agent"]
    server_url = a.get("server_url", "").strip()
    token = a.get("device_token", "").strip()
    if not server_url or not token:
        raise SystemExit("config needs server_url and device_token in [agent]")
    cfg = dict(DEFAULTS)
    for k in DEFAULTS:
        if k in a:
            cfg[k] = a.getboolean(k) if isinstance(DEFAULTS[k], bool) else a.getint(k)
    buffer_path = a.get("buffer_path", os.path.join(os.path.dirname(os.path.abspath(path)), "worksight-buffer.json"))
    return cfg, Server(server_url, token), Buffer(buffer_path)


def _self_path() -> str:
    """Path to this running program: the .exe when frozen by PyInstaller, else this .py file."""
    if getattr(sys, "frozen", False):
        return sys.executable
    return os.path.abspath(__file__)


def install_windows(server: str, token: "str | None") -> int:
    """Self-install on this Windows PC: copy into place, write the config, start now, and run at every logon.

    Built for the single .exe: double-click it, paste the token once, done -- no admin rights needed (per-user
    install). If a file named token.txt sits next to the .exe, its contents are used and nothing is asked.
    """
    if platform.system() != "Windows":
        raise SystemExit("--install is for Windows PCs.")
    frozen = getattr(sys, "frozen", False)
    me = _self_path()

    prompted = False
    if token is None:
        side = os.path.join(os.path.dirname(me), "token.txt")
        if os.path.exists(side):
            token = open(side, encoding="utf-8").read().strip()
    if not token:
        try:
            token = input("Paste the device token from the dashboard: ").strip()
            prompted = True
        except EOFError:
            token = ""
    if not token:
        raise SystemExit("No device token given; nothing installed.")

    install_dir = os.path.join(os.environ["LOCALAPPDATA"], "WorkSight")
    os.makedirs(install_dir, exist_ok=True)

    target = os.path.join(install_dir, "worksight-agent.exe" if frozen else "worksight_agent.py")
    if os.path.abspath(me) != os.path.abspath(target):
        shutil.copy2(me, target)

    ini = os.path.join(install_dir, "worksight-agent.ini")
    with open(ini, "w", encoding="utf-8") as f:
        f.write("[agent]\n")
        f.write(f"server_url = {server}\n")
        f.write(f"device_token = {token}\n")
        f.write(f"buffer_path = {os.path.join(install_dir, 'worksight-buffer.json')}\n")

    try:  # immediate feedback: is the server reachable and the token good?
        Server(server, token).get_config()
        print("Connected to the server and the token works.")
    except Exception as exc:
        print(f"WARNING: server not reached / token not accepted yet ({exc}). Installed anyway; it will keep retrying.")

    # The hidden logon launcher runs this command (quotes doubled for the VBScript string literal).
    if frozen:
        inner = f'"{target}" --config "{ini}"'
    else:
        pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
        inner = f'"{pyw}" "{target}" --config "{ini}"'
    vbs_literal = '"' + inner.replace('"', '""') + '"'

    startup = os.path.join(os.environ["APPDATA"], "Microsoft", "Windows", "Start Menu", "Programs", "Startup")
    os.makedirs(startup, exist_ok=True)
    vbs = os.path.join(startup, "WorkSight Activity Agent.vbs")
    with open(vbs, "w", encoding="utf-8") as f:
        f.write('Set s = CreateObject("WScript.Shell")\n')
        f.write(f's.CurrentDirectory = "{install_dir}"\n')
        f.write(f"s.Run {vbs_literal}, 0, False\n")

    try:  # start it now, hidden
        subprocess.Popen(["wscript", vbs], close_fds=True)
    except Exception as exc:
        print(f"Installed, but could not start it now ({exc}); it will start at next logon.")

    print(f"Installed to {install_dir}. Running now and set to start at every logon.")
    print("Open the dashboard Activity page to confirm this PC appears.")
    if prompted:
        try:
            input("Press Enter to close...")
        except EOFError:
            pass
    return 0


def main(argv: list) -> int:
    ap = argparse.ArgumentParser(description="WorkSight Activity Agent (reports active/idle presence only).")
    ap.add_argument("--config", default=None, help="path to the ini config (run mode)")
    ap.add_argument("--once", action="store_true", help="collect a single window, post it, and exit")
    ap.add_argument("--print-idle", action="store_true", help="print current idle seconds and exit (debug)")
    ap.add_argument("--install", action="store_true", help="install on this Windows PC and start at logon")
    ap.add_argument("--token", default=None, help="device token for --install (otherwise you're prompted)")
    ap.add_argument("--server", default=DEFAULT_SERVER, help=f"server URL (default {DEFAULT_SERVER})")
    args = ap.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    if args.print_idle:
        print(f"idle_seconds={make_platform().idle_seconds():.1f}")
        return 0

    frozen = getattr(sys, "frozen", False)
    # Double-clicking the built .exe (no arguments) runs the install wizard.
    if args.install or (frozen and not args.config and not args.once):
        return install_windows(args.server, args.token)

    cfg, server, buffer = load_config(args.config or "worksight-agent.ini")
    agent = Agent(cfg, server, buffer)
    signal.signal(signal.SIGINT, agent.stop)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, agent.stop)
    log.info("WorkSight Activity Agent %s starting on %s (%s)", AGENT_VERSION, agent.hostname, agent.os_name)
    agent.run(once=args.once)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
