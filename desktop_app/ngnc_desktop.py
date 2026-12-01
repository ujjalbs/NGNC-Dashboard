import base64
import ctypes
import ctypes.wintypes as wt
import hashlib
import json
import os
import socket
import subprocess
import sys
import threading
import time
import requests

def _load_app_version():
    candidates = []
    if getattr(sys, "_MEIPASS", None):
        candidates.append(os.path.join(sys._MEIPASS, "VERSION"))
    cur = os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else os.path.dirname(os.path.abspath(__file__))
    for _ in range(4):
        candidates.append(os.path.join(cur, "VERSION"))
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent
    for path in candidates:
        if os.path.exists(path):
            try:
                v = open(path, "r", encoding="utf-8").read().strip().lstrip("v")
                if v:
                    return v
            except Exception:
                pass
    return "1.8.0"


def _parse_semver(ver_str):
    import re as _re
    parts = [int(x) for x in _re.findall(r"\d+", str(ver_str or ""))[:3]]
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts)


APP_VERSION = _load_app_version()
APP_TITLE = f"NGNC Supervisor & Engineer Console v{APP_VERSION}"
DEFAULT_TUNNEL_URL = "https://127.0.0.1:9443"
DEFAULT_LOCAL_URL = "http://127.0.0.1:5050"
DEFAULT_LIVE_URL = "https://203.76.96.218:30443"

SSH_HOST = "203.76.96.218"
SSH_PORT = "30222"
SSH_USER = "subrata"

COMPACT_WIDTH = 460
EXPANDED_WIDTH = 1220
DEFAULT_HEIGHT = 760
MIN_OPACITY = 0.35
MAX_OPACITY = 1.00
OPACITY_PRESETS = [1.00, 0.85, 0.70, 0.55]

BREAK_CATEGORIES = [
    ("Break", "#f97316"),
    ("Lunch Break", "#ea580c"),
    ("Evening Break", "#d97706"),
    ("Dinner Break", "#c2410c"),
    ("Refreshment Break", "#0284c7"),
    ("Prayer Break", "#7c3aed"),
]

DEFAULT_TASK_PRESETS = [
    ("Ticket Follow-up", "Ticket follow-up and customer update"),
    ("Link Down Check", "Link down troubleshooting and RFO check"),
    ("OLT / ONU T-Shoot", "OLT / ONU optical & MAC troubleshooting"),
    ("BGP / Routing", "BGP peering / routing verification"),
    ("Customer Support", "Customer technical support & call handling"),
    ("CR Implementation", "CR / network configuration implementation"),
    ("Core / Peering", "Core / aggregation / peering health check"),
    ("Monitoring", "NOC real-time link & alarm monitoring"),
    ("Meeting", "Team / operational coordination meeting"),
    ("Shift Handover", "Shift handover & pending task review"),
]


def get_app_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


def find_bundled_cert():
    candidates = []
    if getattr(sys, "_MEIPASS", None):
        candidates.append(os.path.join(sys._MEIPASS, "server.crt"))
    cur = get_app_dir()
    for _ in range(4):
        candidates.append(os.path.join(cur, "server.crt"))
        candidates.append(os.path.join(cur, "ssl", "server.crt"))
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent
    for path in candidates:
        if os.path.exists(path):
            return path
    return None


def find_ssh_key():
    cur = get_app_dir()
    for _ in range(4):
        candidate = os.path.join(cur, ".tools", "ssh", "ngnc_server_ed25519")
        if os.path.exists(candidate):
            return candidate
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent
    return None


def is_tcp_open(host, port, timeout=0.6):
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def get_cert_spki_b64():
    """Return Base64-encoded SHA-256 SPKI pin for the bundled server certificate."""
    cert_path = find_bundled_cert()
    if not cert_path:
        return None
    try:
        from cryptography import x509
        from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

        with open(cert_path, "rb") as f:
            cert = x509.load_pem_x509_certificate(f.read())
        spki = cert.public_key().public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)
        return base64.b64encode(hashlib.sha256(spki).digest()).decode("ascii")
    except Exception:
        return None


def get_work_area():
    """Return (left, top, right, bottom) of primary monitor excluding taskbar."""
    try:
        rect = wt.RECT()
        ctypes.windll.user32.SystemParametersInfoW(48, 0, ctypes.byref(rect), 0)
        return rect.left, rect.top, rect.right, rect.bottom
    except Exception:
        return 0, 0, 1366, 728


def get_hwnd_rect(hwnd):
    """Return physical screen coordinates (x, y, width, height) for a Win32 HWND."""
    try:
        rect = wt.RECT()
        if ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return int(rect.left), int(rect.top), max(100, int(rect.right - rect.left)), max(100, int(rect.bottom - rect.top))
    except Exception:
        pass
    return None


def get_dwm_rect(hwnd):
    """Return visible (left, top, right, bottom) excluding invisible DWM shadow border."""
    try:
        rect = wt.RECT()
        hr = ctypes.windll.dwmapi.DwmGetWindowAttribute(hwnd, 9, ctypes.byref(rect), ctypes.sizeof(rect))
        if hr == 0:
            return int(rect.left), int(rect.top), int(rect.right), int(rect.bottom)
    except Exception:
        pass
    r = get_hwnd_rect(hwnd)
    if r:
        return r[0], r[1], r[0] + r[2], r[1] + r[3]
    return None


def get_foreground_overlap(widget_rect, own_hwnds, ignore_pids=None):
    """Return True if another non-shell foreground app overlaps widget_rect (l, t, r, b)."""
    try:
        u32 = ctypes.windll.user32
        fg = u32.GetForegroundWindow()
        if not fg or fg in own_hwnds:
            return False

        fg_pid = wt.DWORD()
        u32.GetWindowThreadProcessId(fg, ctypes.byref(fg_pid))
        pids_to_ignore = {os.getpid()}
        if ignore_pids:
            pids_to_ignore.update(p for p in ignore_pids if p)
        if fg_pid.value in pids_to_ignore:
            return False

        cls_buf = ctypes.create_unicode_buffer(64)
        u32.GetClassNameW(fg, cls_buf, 64)
        if cls_buf.value in ("Shell_TrayWnd", "Progman", "WorkerW", "NotifyIconOverflowWindow", ""):
            return False

        if u32.IsIconic(fg):
            return False

        fg_rect = wt.RECT()
        if not u32.GetWindowRect(fg, ctypes.byref(fg_rect)):
            return False

        wl, wt_y, wr, wb = widget_rect
        ox = min(wr, fg_rect.right) - max(wl, fg_rect.left)
        oy = min(wb, fg_rect.bottom) - max(wt_y, fg_rect.top)
        return ox > 40 and oy > 40
    except Exception:
        return False


def run_webview_host_process():
    """Child-process Edge WebView2 host synced over stdin/stdout JSON lines."""
    init_line = sys.stdin.readline()
    if not init_line:
        return
    cfg = json.loads(init_line)
    spki = cfg.get("spki") or get_cert_spki_b64()
    if spki:
        os.environ["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"] = f"--ignore-certificate-errors-spki-list={spki}"

    import webview

    SWP_NOZORDER = 0x0004
    SWP_NOACTIVATE = 0x0010
    SWP_SHOWWINDOW = 0x0040
    SWP_HIDEWINDOW = 0x0080
    HWND_TOPMOST = -1
    HWND_NOTOPMOST = -2

    state = {
        "hwnd": 0,
        "parent_hwnd": int(cfg.get("parent_hwnd") or 0),
        "attached": False,
        "token": cfg.get("token", ""),
        "user_json": cfg.get("user_json", "{}"),
        "topmost": bool(cfg.get("topmost", True)),
        "alpha": float(cfg.get("alpha", 1.0)),
        "rect": tuple(cfg.get("rect", (0, 0, 900, 620))),
        "visible": bool(cfg.get("visible", False)),
    }

    rx, ry, rw, rh = state["rect"]
    win = webview.create_window(
        "NGNC Web View",
        cfg.get("url", DEFAULT_LIVE_URL),
        frameless=True,
        width=rw,
        height=rh,
        x=-3200,
        y=-3200,
        on_top=False,
        background_color="#0f172a",
    )

    def attach_to_parent():
        hwnd = state["hwnd"]
        parent = state["parent_hwnd"]
        if not hwnd or not parent or state["attached"]:
            return
        u32 = ctypes.windll.user32
        GWL_STYLE = -16
        GWL_EXSTYLE = -20
        WS_CHILD = 0x40000000
        WS_POPUP = 0x80000000
        WS_EX_TOOLWINDOW = 0x00000080
        WS_EX_APPWINDOW = 0x00040000
        try:
            st = u32.GetWindowLongW(hwnd, GWL_STYLE)
            u32.SetWindowLongW(hwnd, GWL_STYLE, (st & ~WS_POPUP) | WS_CHILD)
            ex = u32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            u32.SetWindowLongW(hwnd, GWL_EXSTYLE, (ex & ~WS_EX_APPWINDOW) | WS_EX_TOOLWINDOW)
            u32.SetParent(hwnd, parent)
            state["attached"] = True
        except Exception:
            pass

    def apply_native_style(show_flag=None):
        hwnd = state["hwnd"]
        if not hwnd:
            return
        attach_to_parent()
        u32 = ctypes.windll.user32
        x, y, w, h = state["rect"]
        if state["attached"]:
            flags = SWP_NOZORDER | SWP_NOACTIVATE
            if show_flag is True or (show_flag is None and state["visible"]):
                u32.SetWindowPos(hwnd, 0, 0, 0, w, h, flags | SWP_SHOWWINDOW)
            elif show_flag is False:
                u32.SetWindowPos(hwnd, 0, 0, 0, w, h, flags | SWP_HIDEWINDOW)
            else:
                u32.SetWindowPos(hwnd, 0, 0, 0, w, h, flags)
            return

        GWL_EXSTYLE = -20
        WS_EX_TOOLWINDOW = 0x00000080
        WS_EX_LAYERED = 0x00080000
        LWA_ALPHA = 0x00000002
        try:
            ex_style = u32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            new_style = (ex_style | WS_EX_TOOLWINDOW | WS_EX_LAYERED)
            if new_style != ex_style:
                u32.SetWindowLongW(hwnd, GWL_EXSTYLE, new_style)
            alpha_byte = max(60, min(255, int(round(float(state["alpha"]) * 255))))
            u32.SetLayeredWindowAttributes(hwnd, 0, alpha_byte, LWA_ALPHA)
        except Exception:
            pass
        z_order = HWND_TOPMOST if state["topmost"] else HWND_NOTOPMOST
        if show_flag is True or (show_flag is None and state["visible"]):
            u32.SetWindowPos(hwnd, z_order, x, y, w, h, SWP_NOACTIVATE | SWP_SHOWWINDOW)
        elif show_flag is False:
            u32.SetWindowPos(hwnd, z_order, x, y, w, h, SWP_NOACTIVATE | SWP_HIDEWINDOW)

    def inject_auth():
        tok = state["token"]
        usr = state["user_json"]
        js = f"""
        (function() {{
            try {{
                if (!window.__ngncNavPatched) {{
                    window.__ngncNavPatched = true;
                    window.open = function(u) {{ if (u) window.location.href = u; return window; }};
                    document.addEventListener('click', function(e) {{
                        var a = e.target && e.target.closest ? e.target.closest('a[target="_blank"]') : null;
                        if (a && a.href) {{ e.preventDefault(); window.location.href = a.href; }}
                    }}, true);
                }}
                var tok = {json.dumps(tok)};
                var usr = {json.dumps(usr)};
                if (tok && localStorage.getItem('ngncAuthToken') !== tok) {{
                    localStorage.setItem('ngncAuthToken', tok);
                    localStorage.setItem('currentUser', usr);
                    if (!window.__ngncInjected) {{
                        window.__ngncInjected = true;
                        location.reload();
                    }}
                }}
            }} catch (e) {{}}
        }})();
        """
        try:
            win.evaluate_js(js)
        except Exception:
            pass

    def on_loaded():
        if not state["hwnd"] and win.native is not None:
            try:
                state["hwnd"] = int(str(win.native.Handle))
                attach_to_parent()
                print(json.dumps({"event": "ready", "hwnd": state["hwnd"], "pid": os.getpid()}), flush=True)
            except Exception:
                pass
        inject_auth()
        apply_native_style()

    def stdin_loop():
        while True:
            raw = sys.stdin.readline()
            if not raw:
                if state["hwnd"]:
                    try:
                        ctypes.windll.user32.PostMessageW(state["hwnd"], 0x0010, 0, 0)
                    except Exception:
                        pass
                threading.Timer(0.6, lambda: os._exit(0)).start()
                break
            raw = raw.strip()
            if not raw:
                continue
            try:
                msg = json.loads(raw)
            except Exception:
                continue
            cmd = msg.get("cmd")
            if cmd == "close":
                state["visible"] = False
                if state["hwnd"]:
                    try:
                        ctypes.windll.user32.PostMessageW(state["hwnd"], 0x0010, 0, 0)
                    except Exception:
                        pass
                threading.Timer(0.6, lambda: os._exit(0)).start()
                break
            elif cmd in ("show", "move"):
                state["rect"] = (int(msg["x"]), int(msg["y"]), max(120, int(msg["w"])), max(120, int(msg["h"])))
                if "topmost" in msg:
                    state["topmost"] = bool(msg["topmost"])
                if "alpha" in msg:
                    state["alpha"] = float(msg["alpha"])
                if cmd == "show":
                    state["visible"] = True
                apply_native_style(show_flag=True if cmd == "show" else None)
            elif cmd == "hide":
                state["visible"] = False
                apply_native_style(show_flag=False)
            elif cmd == "navigate":
                url = msg.get("url")
                if url:
                    try:
                        win.load_url(url)
                    except Exception:
                        pass
            elif cmd == "set_style":
                if "topmost" in msg:
                    state["topmost"] = bool(msg["topmost"])
                if "alpha" in msg:
                    state["alpha"] = float(msg["alpha"])
                apply_native_style()
            elif cmd == "set_auth":
                state["token"] = msg.get("token", "")
                state["user_json"] = msg.get("user_json", "{}")
                inject_auth()

    win.events.loaded += on_loaded
    threading.Thread(target=stdin_loop, daemon=True).start()
    webview.start(gui="edgechromium")


if "--webview-host" in sys.argv:
    run_webview_host_process()
    sys.exit(0)

import customtkinter as ctk

ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")


CONFIG_PATH = os.path.join(get_app_dir(), "desktop_config.json")


def load_config():
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                cfg = json.load(f)
                url = cfg.get("server_url", "")
                if url in (
                    "http://203.76.96.218:9000",
                    "https://203.76.96.218:9000",
                    "https://203.76.96.218:9443",
                ):
                    cfg["server_url"] = DEFAULT_LIVE_URL
                elif url in ("http://127.0.0.1:9000", "https://127.0.0.1:9000"):
                    cfg["server_url"] = DEFAULT_TUNNEL_URL
                if "opacity" not in cfg:
                    old_idx = int(cfg.get("opacity_idx", 0))
                    cfg["opacity"] = [1.00, 0.84, 0.62][old_idx % 3]
                if cfg.get("server_url"):
                    return cfg
        except Exception:
            pass
    if is_tcp_open("203.76.96.218", 30443):
        default_url = DEFAULT_LIVE_URL
    elif is_tcp_open("127.0.0.1", 9443) or find_ssh_key():
        default_url = DEFAULT_TUNNEL_URL
    elif is_tcp_open("127.0.0.1", 5050):
        default_url = DEFAULT_LOCAL_URL
    else:
        default_url = DEFAULT_LIVE_URL
    return {
        "server_url": default_url,
        "username": "",
        "opacity": 1.00,
        "auto_hide": True,
        "always_on_top": True,
    }


def save_config(cfg):
    try:
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2)
    except Exception:
        pass


class UnauthorizedError(RuntimeError):
    pass


class ApiClient:
    def __init__(self, base_url=DEFAULT_LIVE_URL):
        self.base_url = (base_url or DEFAULT_LIVE_URL).rstrip("/")
        self.session = requests.Session()
        self.token = None
        self.pinned_cert = find_bundled_cert()

    def set_base_url(self, url):
        self.base_url = (url or DEFAULT_LIVE_URL).strip().rstrip("/")

    def _url(self, path):
        return f"{self.base_url}{path}"

    def _safe_json(self, resp):
        try:
            return resp.json()
        except Exception:
            return {"message": f"Server returned HTTP {resp.status_code}"}

    def _request(self, method, path, **kwargs):
        kwargs.setdefault("timeout", 8)
        headers = dict(kwargs.pop("headers", {}) or {})
        if self.token and "Authorization" not in headers:
            headers["Authorization"] = f"Bearer {self.token}"

        verify_arg = True
        if self.base_url.startswith("https://") and self.pinned_cert:
            if any(h in self.base_url for h in ("203.76.96.218", "127.0.0.1", "10.42.0.11", "10.0.2.2", "localhost")):
                verify_arg = self.pinned_cert

        try:
            resp = self.session.request(method, self._url(path), headers=headers, verify=verify_arg, **kwargs)
        except requests.exceptions.SSLError as ssl_err:
            if verify_arg is True and self.pinned_cert:
                try:
                    resp = self.session.request(
                        method, self._url(path), headers=headers, verify=self.pinned_cert, **kwargs
                    )
                except requests.exceptions.SSLError as inner_err:
                    raise RuntimeError(f"SSL certificate verification failed: {inner_err}")
            else:
                raise RuntimeError(f"SSL certificate verification failed: {ssl_err}")
        except requests.exceptions.ConnectionError:
            raise RuntimeError(
                f"Cannot reach server at {self.base_url}.\n"
                "Verify the Server URL and network/VPN connection."
            )
        except requests.exceptions.Timeout:
            raise RuntimeError(f"Connection timed out reaching {self.base_url}.")
        if resp.status_code == 401 and path not in ("/api/auth/login", "/api/auth/logout"):
            self.token = None
            raise UnauthorizedError("Session expired. Please sign in again.")
        return resp

    def login(self, username, password):
        r = self._request("POST", "/api/auth/login", json={"username": username, "password": password})
        data = self._safe_json(r)
        if not r.ok or not data.get("success"):
            raise RuntimeError(data.get("message") or f"Login failed ({r.status_code})")
        self.token = data.get("token")
        return data["user"]

    def logout(self, username):
        try:
            headers = {"Authorization": f"Bearer {self.token}"} if self.token else {}
            self.session.post(self._url("/api/auth/logout"), json={"username": username}, headers=headers, timeout=3)
        except Exception:
            pass
        finally:
            self.token = None

    def heartbeat(self, username):
        r = self._request("POST", "/api/heartbeat", json={"username": username}, timeout=6)
        return self._safe_json(r)

    def get_duty_status(self, username):
        r = self._request("GET", "/api/duty-status", params={"username": username})
        if not r.ok:
            raise RuntimeError(f"Duty status error ({r.status_code})")
        return self._safe_json(r)

    def get_tasks(self):
        r = self._request("GET", "/api/tasks")
        if not r.ok:
            raise RuntimeError(f"Tasks error ({r.status_code})")
        return self._safe_json(r)

    def create_task(self, description, owner, status="In Progress", pending_reason=""):
        payload = {"description": description, "owner": owner, "status": status}
        if pending_reason:
            payload["pending_reason"] = pending_reason
        r = self._request("POST", "/api/tasks", json=payload)
        data = self._safe_json(r)
        if not r.ok:
            raise RuntimeError(data.get("message") or "Failed to create task")
        return data

    def complete_task(self, task_id):
        r = self._request("PUT", f"/api/tasks/{task_id}", json={"status": "Completed"})
        data = self._safe_json(r)
        if not r.ok:
            raise RuntimeError(data.get("message") or "Failed to complete task")
        return data

    def quick_finish(self, username, owner_name, task_id=None):
        payload = {"username": username, "owner": owner_name}
        if task_id:
            payload["task_id"] = task_id
        r = self._request("POST", "/api/tasks/quick-finish", json=payload)
        return r.status_code, self._safe_json(r)

    def start_break(self, username, engineer_name, category):
        r = self._request(
            "POST",
            "/api/breaks/start",
            json={
                "username": username,
                "engineer_name": engineer_name,
                "category": category,
                "source": "desktop",
            },
        )
        data = self._safe_json(r)
        if not r.ok or not data.get("success"):
            raise RuntimeError(data.get("message") or "Failed to start break")
        return data

    def end_break_back(self, username):
        r = self._request("POST", "/api/breaks/back", json={"username": username})
        data = self._safe_json(r)
        if not r.ok or not data.get("success"):
            raise RuntimeError(data.get("message") or "Failed to end break")
        return data

    def get_whatsapp_status(self):
        r = self._request("GET", "/api/whatsapp/status")
        if not r.ok:
            raise RuntimeError(f"WhatsApp status error ({r.status_code})")
        return self._safe_json(r)

    def get_whatsapp_messages(self, domain="relevant", search="", hours=72, only_unlinked=False, tagged_only=True, limit=60):
        params = {
            "domain": domain,
            "hours": str(hours),
            "unlinked": "1" if only_unlinked else "0",
            "tagged_only": "1" if tagged_only else "0",
            "limit": str(limit),
        }
        if search:
            params["q"] = search
        r = self._request("GET", "/api/whatsapp/messages", params=params)
        if not r.ok:
            raise RuntimeError(f"WhatsApp messages error ({r.status_code})")
        return self._safe_json(r)

    def create_task_from_whatsapp(self, msg_id, owner_name, status="In Progress"):
        r = self._request(
            "POST",
            f"/api/whatsapp/messages/{int(msg_id)}/create-task",
            json={"owner": owner_name, "status": status},
        )
        data = self._safe_json(r)
        if not r.ok or not data.get("ok"):
            raise RuntimeError(data.get("message") or "Failed to create task from WhatsApp")
        return data

    def get_app_version(self):
        r = self._request("GET", "/api/app/version", timeout=6)
        data = self._safe_json(r)
        if not r.ok or not data.get("ok"):
            raise RuntimeError(data.get("message") or f"Version check failed ({r.status_code})")
        return data

    def download_file(self, path, dest_path, progress_cb=None):
        verify_arg = True
        if self.base_url.startswith("https://") and self.pinned_cert:
            if any(h in self.base_url for h in ("203.76.96.218", "127.0.0.1", "10.42.0.11", "10.0.2.2", "localhost")):
                verify_arg = self.pinned_cert
        headers = {"Authorization": f"Bearer {self.token}"} if self.token else {}
        tmp_path = f"{dest_path}.part"
        with self.session.get(self._url(path), headers=headers, stream=True, verify=verify_arg, timeout=60) as r:
            if not r.ok:
                raise RuntimeError(f"Download failed (HTTP {r.status_code})")
            total = int(r.headers.get("Content-Length") or 0)
            done = 0
            with open(tmp_path, "wb") as fp:
                for chunk in r.iter_content(chunk_size=65536):
                    if not chunk:
                        continue
                    fp.write(chunk)
                    done += len(chunk)
                    if progress_cb:
                        progress_cb(done, total)
        os.replace(tmp_path, dest_path)
        return dest_path


class NGNCDesktopApp(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title(APP_TITLE)
        self.cfg = load_config()

        self.is_expanded = False
        self.opacity_level = max(MIN_OPACITY, min(MAX_OPACITY, float(self.cfg.get("opacity", 1.00))))
        self.auto_hide_enabled = bool(self.cfg.get("auto_hide", True))
        self.always_on_top = bool(self.cfg.get("always_on_top", True))
        self._is_hovered = False
        self._is_hidden_to_edge = False
        self._edge_pill = None
        self._suppress_autohide_until = 0.0

        self.api = ApiClient(self.cfg.get("server_url", DEFAULT_LIVE_URL))
        self.current_user = None
        self.duty_status = None
        self.all_tasks = []
        self.wa_status_data = None
        self.wa_messages = []
        self._wa_domain_filter = "relevant"
        self._wa_tagged_only = True
        self.active_break = None
        self._break_extra_sec = 0
        self._selected_supervisor_eng = None
        self._supervisor_filter = "all"
        self._poll_job = None
        self._timer_job = None
        self._autohide_job = None
        self._wv_sync_job = None
        self._tunnel_proc = None
        self.available_update = None
        self._notified_update_ver = None
        self._last_update_check_ts = 0.0
        self._update_modal = None
        self.btn_update_pill = None
        self.login_update_banner = None

        self._wv_proc = None
        self._wv_hwnd = 0
        self._wv_pid = 0
        self._wv_visible = False
        self._wv_current_url = ""

        self.minsize(420, 560)
        self._dock_to_right_edge(width=COMPACT_WIDTH)
        self.attributes("-topmost", self.always_on_top)
        self._apply_opacity()

        self.bind("<Enter>", self._on_mouse_enter)
        self.bind("<Leave>", self._on_mouse_leave)
        self.bind("<Configure>", self._on_window_configure)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        self._build_login_ui()

    # ------------------------------------------------------------------
    # Window Docking, Transparency, WebView & Auto-Hide Engine
    # ------------------------------------------------------------------
    def _get_window_scaling(self):
        try:
            return max(1.0, float(ctk.ScalingTracker.get_window_scaling(self)))
        except Exception:
            return 1.0

    def _get_expanded_width(self):
        wl, _, wr, _ = get_work_area()
        scale = self._get_window_scaling()
        max_log_w = int(((wr - wl) - 44) / scale)
        return max(780, min(EXPANDED_WIDTH, max_log_w))

    def _dock_to_right_edge(self, width=None):
        wl, wt_y, wr, wb = get_work_area()
        scale = self._get_window_scaling()
        frame_w = round(18 * scale)
        frame_h = round(48 * scale)

        target_log_w = width or (self._get_expanded_width() if self.is_expanded else COMPACT_WIDTH)
        max_log_w = max(380, int(((wr - wl) - 16) / scale))
        log_w = min(target_log_w, max_log_w)

        avail_phys_h = max(460, (wb - wt_y) - 8)
        max_log_h = max(420, int((avail_phys_h - frame_h) / scale))
        target_log_h = max_log_h if self.is_expanded else min(DEFAULT_HEIGHT, max_log_h)
        log_h = min(target_log_h, max_log_h)

        est_outer_w = round(log_w * scale) + frame_w
        est_outer_h = round(log_h * scale) + frame_h
        x = max(wl, wr - est_outer_w)
        y = max(wt_y, wb - est_outer_h)
        self.geometry(f"{log_w}x{log_h}+{x}+{y}")

        self.update_idletasks()
        outer_hwnd = ctypes.windll.user32.GetParent(self.winfo_id()) or self.winfo_id()
        w_rect = get_hwnd_rect(outer_hwnd)
        dwm = get_dwm_rect(outer_hwnd)
        if w_rect and dwm:
            w_l, w_t, _, _ = w_rect
            d_l, d_t, d_r, d_b = dwm
            vis_h = d_b - d_t
            if vis_h > (wb - wt_y) - 4:
                measured_chrome_h = max(20, vis_h - max(100, self.winfo_height()))
                log_h = max(400, int(((wb - wt_y) - 4 - measured_chrome_h) / scale))
                self.geometry(f"{log_w}x{log_h}+{w_l}+{w_t}")
                self.update_idletasks()
                w_rect = get_hwnd_rect(outer_hwnd) or w_rect
                dwm = get_dwm_rect(outer_hwnd) or dwm
                w_l, w_t, _, _ = w_rect
                d_l, d_t, d_r, d_b = dwm
            # Shift window so visible right & bottom rest flush on top of taskbar (0px gap)
            dx = (wr - 2) - d_r
            dy = wb - d_b
            new_x = w_l + dx
            new_y = w_t + dy
            if d_t + dy < wt_y:
                new_y += wt_y - (d_t + dy)
            if d_l + dx < wl:
                new_x += wl - (d_l + dx)
            self.geometry(f"{log_w}x{log_h}+{new_x}+{new_y}")

    def _apply_opacity(self):
        alpha = max(MIN_OPACITY, min(MAX_OPACITY, float(self.opacity_level)))
        try:
            self.attributes("-alpha", alpha)
        except Exception:
            pass
        if self._wv_proc and self._wv_proc.poll() is None:
            self._send_wv_cmd({"cmd": "set_style", "topmost": self.always_on_top, "alpha": alpha})

    def _on_mouse_enter(self, _e=None):
        self._is_hovered = True

    def _on_mouse_leave(self, _e=None):
        try:
            px, py = self.winfo_pointerxy()
            x1, y1 = self.winfo_rootx(), self.winfo_rooty()
            x2, y2 = x1 + self.winfo_width(), y1 + self.winfo_height()
            if x1 <= px <= x2 and y1 <= py <= y2:
                return
        except Exception:
            pass
        self._is_hovered = False

    def _set_opacity(self, val):
        self.opacity_level = round(max(MIN_OPACITY, min(MAX_OPACITY, float(val))), 2)
        self.cfg["opacity"] = self.opacity_level
        save_config(self.cfg)
        self._apply_opacity()
        self._update_toolbar_buttons()

    def _step_opacity(self, delta):
        self._set_opacity(self.opacity_level + delta)

    def _cycle_opacity(self):
        # Cycle quick transparency presets: 100% -> 85% -> 70% -> 55% -> 100%
        for p in OPACITY_PRESETS:
            if self.opacity_level > p + 0.03:
                self._set_opacity(p)
                return
        self._set_opacity(OPACITY_PRESETS[0])

    def _toggle_auto_hide(self):
        self.auto_hide_enabled = not self.auto_hide_enabled
        self.cfg["auto_hide"] = self.auto_hide_enabled
        save_config(self.cfg)
        if not self.auto_hide_enabled and self._is_hidden_to_edge:
            self._restore_from_edge()
        self._update_toolbar_buttons()

    def _toggle_topmost(self):
        self.always_on_top = not self.always_on_top
        self.cfg["always_on_top"] = self.always_on_top
        save_config(self.cfg)
        try:
            self.attributes("-topmost", self.always_on_top)
        except Exception:
            pass
        if self._wv_proc and self._wv_proc.poll() is None:
            self._send_wv_cmd({"cmd": "set_style", "topmost": self.always_on_top, "alpha": self.opacity_level})
        self._update_toolbar_buttons()

    def _toggle_expand(self, open_web=False):
        was_zoomed = False
        try:
            was_zoomed = self.state() == "zoomed"
        except Exception:
            pass
        if open_web:
            self.is_expanded = True
        elif was_zoomed:
            try:
                self.state("normal")
            except Exception:
                pass
            self.is_expanded = False
        else:
            self.is_expanded = not self.is_expanded
        self._suppress_autohide_until = time.time() + 1.5
        self._dock_to_right_edge(self._get_expanded_width() if self.is_expanded else COMPACT_WIDTH)
        self._update_toolbar_buttons()
        if open_web and hasattr(self, "tabview"):
            self.tabview.set("Full Web")
            self.after(80, self._show_webview)
        elif hasattr(self, "tabview") and self.tabview.get() == "Full Web":
            if not self.is_expanded:
                self.tabview.set("Quick")
                self._hide_webview()
            else:
                self.after(80, self._sync_webview_geometry)

    def _reset_initial_size(self):
        """Restore from maximized/wide/custom size back to initial right-docked compact panel."""
        try:
            if self.state() == "zoomed":
                self.state("normal")
        except Exception:
            pass
        self.is_expanded = False
        self._suppress_autohide_until = time.time() + 1.5
        if hasattr(self, "tabview") and self.tabview.get() == "Full Web":
            self.tabview.set("Quick")
            self._hide_webview()
        self._dock_to_right_edge(COMPACT_WIDTH)
        self._update_toolbar_buttons()

    def _open_full_web_mode(self):
        self._toggle_expand(open_web=True)

    def _update_toolbar_buttons(self):
        pct = int(round(self.opacity_level * 100))
        try:
            is_zoomed = self.state() == "zoomed"
        except Exception:
            is_zoomed = False
        if hasattr(self, "btn_opacity") and self.btn_opacity.winfo_exists():
            label = "Solid 100%" if pct >= 99 else f"Trans {pct}%"
            self.btn_opacity.configure(
                text=label,
                fg_color="#0284c7" if pct < 99 else "#1e293b",
                text_color="#ffffff",
            )
        if hasattr(self, "alpha_pct_label") and self.alpha_pct_label.winfo_exists():
            self.alpha_pct_label.configure(text=f"{pct}%")
        if hasattr(self, "alpha_slider") and self.alpha_slider.winfo_exists():
            if abs(self.alpha_slider.get() - self.opacity_level) > 0.015:
                self.alpha_slider.set(self.opacity_level)
        if hasattr(self, "btn_autohide") and self.btn_autohide.winfo_exists():
            self.btn_autohide.configure(
                text=f"Hide:{'ON' if self.auto_hide_enabled else 'OFF'}",
                fg_color="#0f766e" if self.auto_hide_enabled else "#1e293b",
                text_color="#ffffff",
            )
        if hasattr(self, "btn_topmost") and self.btn_topmost.winfo_exists():
            self.btn_topmost.configure(
                text=f"Pin:{'ON' if self.always_on_top else 'OFF'}",
                fg_color="#1d4ed8" if self.always_on_top else "#1e293b",
                text_color="#ffffff",
            )
        if hasattr(self, "btn_expand") and self.btn_expand.winfo_exists():
            self.btn_expand.configure(text="Compact" if (self.is_expanded or is_zoomed) else "Wide", text_color="#ffffff")
        if hasattr(self, "btn_reset_size") and self.btn_reset_size.winfo_exists():
            highlighted = is_zoomed or self.is_expanded
            self.btn_reset_size.configure(
                fg_color="#0284c7" if highlighted else "#1e293b",
                text_color="#ffffff",
            )

    def _on_tab_change(self):
        if not hasattr(self, "tabview"):
            return
        cur = self.tabview.get()
        if cur == "Full Web":
            if not self.is_expanded:
                self.is_expanded = True
                self._suppress_autohide_until = time.time() + 1.5
                self._dock_to_right_edge(self._get_expanded_width())
                self._update_toolbar_buttons()
            self.after(80, self._show_webview)
        else:
            self._hide_webview()

    def _on_window_configure(self, _e=None):
        if self.current_user:
            try:
                cur_zoomed = self.state() == "zoomed"
            except Exception:
                cur_zoomed = False
            if getattr(self, "_last_zoomed", None) != cur_zoomed:
                self._last_zoomed = cur_zoomed
                self._update_toolbar_buttons()
        if self._wv_visible and not self._is_hidden_to_edge:
            if self._wv_sync_job:
                try:
                    self.after_cancel(self._wv_sync_job)
                except Exception:
                    pass
            self._wv_sync_job = self.after(20, self._sync_webview_geometry)

    def _send_wv_cmd(self, obj):
        if not self._wv_proc or self._wv_proc.poll() is not None or not self._wv_proc.stdin:
            return
        try:
            self._wv_proc.stdin.write(json.dumps(obj) + "\n")
            self._wv_proc.stdin.flush()
        except Exception:
            pass

    def _ensure_webview_started(self, initial_url=None):
        if self._wv_proc and self._wv_proc.poll() is None:
            return
        if getattr(sys, "frozen", False):
            cmd = [sys.executable, "--webview-host"]
        else:
            cmd = [sys.executable, os.path.abspath(__file__), "--webview-host"]

        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self.update_idletasks()
        parent_hwnd = int(self.web_host_frame.winfo_id()) if hasattr(self, "web_host_frame") else 0
        rect = self._calc_web_host_rect() or (0, 0, 900, 600)
        init_payload = {
            "url": initial_url or f"{self.api.base_url}/",
            "parent_hwnd": parent_hwnd,
            "token": self.api.token or "",
            "user_json": json.dumps(self.current_user or {}),
            "spki": get_cert_spki_b64(),
            "topmost": self.always_on_top,
            "alpha": self.opacity_level,
            "rect": list(rect),
            "visible": True,
        }
        try:
            self._wv_proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                creationflags=flags,
            )
            self._wv_pid = self._wv_proc.pid
            self._wv_proc.stdin.write(json.dumps(init_payload) + "\n")
            self._wv_proc.stdin.flush()
            self._wv_current_url = init_payload["url"]

            def read_events(proc):
                try:
                    for line in proc.stdout:
                        line = line.strip()
                        if not line:
                            continue
                        evt = json.loads(line)
                        if evt.get("event") == "ready":
                            self._wv_hwnd = int(evt.get("hwnd") or 0)
                            self._wv_pid = int(evt.get("pid") or proc.pid)
                            self.after(40, self._sync_webview_geometry)
                except Exception:
                    pass

            threading.Thread(target=read_events, args=(self._wv_proc,), daemon=True).start()
        except Exception as exc:
            self.set_toast(f"Embedded Web View failed: {exc}", is_error=True)

    def _calc_web_host_rect(self):
        if not hasattr(self, "web_host_frame") or not self.web_host_frame.winfo_exists():
            return None
        self.update_idletasks()
        rect = get_hwnd_rect(self.web_host_frame.winfo_id())
        if rect and rect[2] > 120 and rect[3] > 120:
            return (0, 0, rect[2], rect[3])
        return None

    def _show_webview(self, url=None):
        if not self.current_user or self._is_hidden_to_edge:
            return
        if not hasattr(self, "tabview") or self.tabview.get() != "Full Web":
            return
        target_url = url or self._wv_current_url or f"{self.api.base_url}/"
        self._ensure_webview_started(initial_url=target_url)
        self._wv_visible = True
        if url and url != self._wv_current_url:
            self._wv_current_url = url
            self._send_wv_cmd({"cmd": "navigate", "url": url})
        rect = self._calc_web_host_rect()
        if rect:
            x, y, w, h = rect
            self._send_wv_cmd(
                {"cmd": "show", "x": x, "y": y, "w": w, "h": h, "topmost": self.always_on_top, "alpha": self.opacity_level}
            )
            if hasattr(self, "web_status_lbl") and self.web_status_lbl.winfo_exists():
                self.web_status_lbl.configure(text=f"Loaded: {self._wv_current_url}")

    def _sync_webview_geometry(self):
        if not self._wv_visible or self._is_hidden_to_edge:
            return
        if not hasattr(self, "tabview") or self.tabview.get() != "Full Web":
            return
        rect = self._calc_web_host_rect()
        if rect:
            x, y, w, h = rect
            self._send_wv_cmd(
                {"cmd": "show", "x": x, "y": y, "w": w, "h": h, "topmost": self.always_on_top, "alpha": self.opacity_level}
            )

    def _hide_webview(self):
        self._wv_visible = False
        if self._wv_proc and self._wv_proc.poll() is None:
            self._send_wv_cmd({"cmd": "hide"})

    def _navigate_webview(self, path):
        if not self.current_user:
            return
        url = path if path.startswith("http") else f"{self.api.base_url}{path}"
        self._wv_current_url = url
        if hasattr(self, "tabview") and self.tabview.get() != "Full Web":
            self.tabview.set("Full Web")
            self._on_tab_change()
        if self._wv_proc and self._wv_proc.poll() is None:
            self._send_wv_cmd({"cmd": "navigate", "url": url})
            self._show_webview(url=url)
        else:
            self._show_webview(url=url)
        if hasattr(self, "web_status_lbl") and self.web_status_lbl.winfo_exists():
            self.web_status_lbl.configure(text=f"Opening: {url}")

    def _stop_webview(self):
        self._wv_visible = False
        if self._wv_proc and self._wv_proc.poll() is None:
            self._send_wv_cmd({"cmd": "close"})
            try:
                self._wv_proc.wait(timeout=1.5)
            except Exception:
                try:
                    self._wv_proc.terminate()
                except Exception:
                    pass
        self._wv_proc = None
        self._wv_hwnd = 0
        self._wv_pid = 0

    def _get_widget_rect(self):
        outer_hwnd = ctypes.windll.user32.GetParent(self.winfo_id()) or self.winfo_id()
        rect = get_hwnd_rect(outer_hwnd)
        if rect:
            x, y, w, h = rect
            return (x, y, x + w, y + h)
        x1 = self.winfo_rootx()
        y1 = self.winfo_rooty()
        return (x1, y1, x1 + self.winfo_width(), y1 + self.winfo_height())

    def _collapse_to_edge(self):
        if self._is_hidden_to_edge:
            return
        self._is_hidden_to_edge = True
        if self._wv_proc and self._wv_proc.poll() is None:
            self._send_wv_cmd({"cmd": "hide"})
        self.withdraw()
        self._show_edge_pill()

    def _restore_from_edge(self, _e=None):
        if not self._is_hidden_to_edge:
            return
        self._is_hidden_to_edge = False
        self._suppress_autohide_until = time.time() + 2.5
        self._destroy_edge_pill()
        self.deiconify()
        try:
            self.lift()
            self.focus_force()
        except Exception:
            pass
        self._apply_opacity()
        if hasattr(self, "tabview") and self.tabview.get() == "Full Web":
            self.after(60, self._show_webview)

    def _show_edge_pill(self):
        self._destroy_edge_pill()
        wl, wt_y, wr, wb = get_work_area()
        scale = self._get_window_scaling()
        pill_w, pill_h = 28, 136
        px = wr - round(pill_w * scale)
        py = wt_y + max(20, (wb - wt_y - round(pill_h * scale)) // 2)

        pill = ctk.CTkToplevel(self)
        pill.overrideredirect(True)
        pill.attributes("-topmost", True)
        try:
            pill.attributes("-alpha", 0.88)
        except Exception:
            pass
        pill.geometry(f"{pill_w}x{pill_h}+{px}+{py}")

        accent = "#fb923c" if self.active_break else "#10b981"
        frame = ctk.CTkFrame(pill, fg_color="#0f172a", border_width=2, border_color=accent, corner_radius=8)
        frame.pack(fill="both", expand=True)

        lbl = ctk.CTkLabel(
            frame,
            text="◀\nN\nG\nN\nC",
            font=ctk.CTkFont(size=10, weight="bold"),
            text_color=accent,
            justify="center",
        )
        lbl.pack(expand=True)

        for w in (pill, frame, lbl):
            w.bind("<Button-1>", self._restore_from_edge)
            w.bind("<Enter>", self._restore_from_edge)
        self._edge_pill = pill

    def _destroy_edge_pill(self):
        if self._edge_pill is not None:
            try:
                self._edge_pill.destroy()
            except Exception:
                pass
            self._edge_pill = None

    def _autohide_tick(self):
        own_hwnds = {self.winfo_id()}
        if self._wv_hwnd:
            own_hwnds.add(self._wv_hwnd)
        try:
            own_hwnds.add(ctypes.windll.user32.GetParent(self.winfo_id()))
        except Exception:
            pass
        ignore_pids = {self._wv_pid} if self._wv_pid else None

        if self.current_user and self.auto_hide_enabled and not self._is_hidden_to_edge:
            if time.time() >= self._suppress_autohide_until and not self._is_hovered:
                if get_foreground_overlap(self._get_widget_rect(), own_hwnds, ignore_pids=ignore_pids):
                    self._collapse_to_edge()
        elif self.current_user and self.auto_hide_enabled and self._is_hidden_to_edge:
            if time.time() >= self._suppress_autohide_until:
                wl, wt_y, wr, wb = get_work_area()
                scale = self._get_window_scaling()
                w = round((self._get_expanded_width() if self.is_expanded else COMPACT_WIDTH) * scale) + round(18 * scale)
                avail_h = max(460, (wb - wt_y) - 16)
                h = min(avail_h, round(DEFAULT_HEIGHT * scale) + round(48 * scale))
                x = max(wl + 8, wr - w - 8)
                y = max(wt_y + 8, wb - h - 8)
                if not get_foreground_overlap((x, y, x + w, y + h), own_hwnds, ignore_pids=ignore_pids):
                    self._restore_from_edge()

        if self.current_user:
            self._autohide_job = self.after(450, self._autohide_tick)

    # ------------------------------------------------------------------
    # Async Helper, SSH Tunnel & Toast
    # ------------------------------------------------------------------
    def run_async(self, fn, on_success=None, on_error=None):
        def worker():
            try:
                res = fn()
                if on_success:
                    self.after(0, lambda: on_success(res))
            except UnauthorizedError as exc:
                msg = str(exc)
                self.after(0, lambda: self._handle_session_expired(msg))
            except Exception as exc:
                err_msg = str(exc)
                if on_error:
                    self.after(0, lambda: on_error(err_msg))
                else:
                    self.after(0, lambda: self.set_toast(err_msg, is_error=True))

        threading.Thread(target=worker, daemon=True).start()

    def _handle_session_expired(self, msg):
        self._stop_loops()
        self._stop_webview()
        self._restore_from_edge()
        self.current_user = None
        self.active_break = None
        self._break_extra_sec = 0
        self._build_login_ui()
        if hasattr(self, "login_error_lbl") and self.login_error_lbl.winfo_exists():
            self.login_error_lbl.configure(text=msg, text_color="#f87171")

    def set_toast(self, msg, is_error=False):
        if hasattr(self, "toast_label") and self.toast_label.winfo_exists():
            color = "#f87171" if is_error else "#34d399"
            self.toast_label.configure(text=msg, text_color=color)

    def _ensure_ssh_tunnel(self):
        if is_tcp_open("127.0.0.1", 9443):
            return True, "SSH tunnel already active on 127.0.0.1:9443."
        key_path = find_ssh_key()
        if not key_path:
            return False, "Local SSH key not found (.tools\\ssh\\ngnc_server_ed25519)."
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        cmd = [
            "ssh",
            "-N",
            "-i",
            key_path,
            "-p",
            SSH_PORT,
            "-o",
            "ServerAliveInterval=30",
            "-o",
            "ServerAliveCountMax=3",
            "-o",
            "BatchMode=yes",
            "-o",
            "StrictHostKeyChecking=accept-new",
            "-o",
            "ExitOnForwardFailure=yes",
            "-L",
            "9443:127.0.0.1:9443",
            "-L",
            "9000:127.0.0.1:9000",
            "-L",
            "3000:127.0.0.1:3000",
            f"{SSH_USER}@{SSH_HOST}",
        ]
        try:
            self._tunnel_proc = subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                creationflags=flags,
            )
        except FileNotFoundError:
            return False, "OpenSSH client (ssh.exe) not found in PATH."

        for _ in range(25):
            if is_tcp_open("127.0.0.1", 9443, timeout=0.3):
                return True, "Connected SSH tunnel to server on https://127.0.0.1:9443."
            if self._tunnel_proc.poll() is not None:
                err_out = ""
                try:
                    err_out = self._tunnel_proc.stderr.read().decode("utf-8", "ignore").strip()
                except Exception:
                    pass
                return False, err_out or "SSH tunnel exited immediately."
            time.sleep(0.25)
        return False, "Timed out waiting for SSH tunnel on port 9443."

    # ------------------------------------------------------------------
    # Login Screen (Compact & Clean)
    # ------------------------------------------------------------------
    def _clear_root(self):
        for w in self.winfo_children():
            if w is self._edge_pill:
                continue
            w.destroy()

    def _build_login_ui(self):
        self._clear_root()
        outer = ctk.CTkFrame(self, fg_color="transparent")
        outer.pack(expand=True, fill="both", padx=14, pady=14)

        card = ctk.CTkFrame(outer, width=410, corner_radius=16, border_width=1, border_color="#334155")
        card.place(relx=0.5, rely=0.5, anchor="center")

        ctk.CTkLabel(card, text="NGNC Console", font=ctk.CTkFont(size=20, weight="bold")).pack(padx=24, pady=(22, 2))
        ctk.CTkLabel(
            card,
            text="Supervisor & Engineer Docked Workspace",
            font=ctk.CTkFont(size=11),
            text_color="#94a3b8",
        ).pack(padx=24, pady=(0, 14))

        ctk.CTkLabel(card, text="Server URL", anchor="w", width=360, font=ctk.CTkFont(size=11, weight="bold")).pack(
            padx=24
        )
        self.server_entry = ctk.CTkEntry(card, width=360, height=34)
        self.server_entry.insert(0, self.cfg.get("server_url", DEFAULT_LIVE_URL))
        self.server_entry.pack(padx=24, pady=(4, 6))

        preset_row = ctk.CTkFrame(card, fg_color="transparent", width=360)
        preset_row.pack(padx=24, pady=(0, 12))
        has_local_key = bool(find_ssh_key())
        ctk.CTkButton(
            preset_row,
            text="Live HTTPS",
            height=28,
            font=ctk.CTkFont(size=11, weight="bold"),
            fg_color="#0f766e",
            hover_color="#0d9488",
            command=lambda: self._set_server_entry(DEFAULT_LIVE_URL),
        ).pack(side="left", expand=True, fill="x", padx=(0, 3))
        ctk.CTkButton(
            preset_row,
            text="Local (:5050)",
            height=28,
            font=ctk.CTkFont(size=11),
            fg_color="#1e293b",
            hover_color="#334155",
            command=lambda: self._set_server_entry(DEFAULT_LOCAL_URL),
        ).pack(side="left", expand=True, fill="x", padx=3)
        if has_local_key:
            self.btn_tunnel = ctk.CTkButton(
                preset_row,
                text="Tunnel (:9443)",
                height=28,
                font=ctk.CTkFont(size=11, weight="bold"),
                fg_color="#1d4ed8",
                hover_color="#2563eb",
                command=self._handle_connect_tunnel,
            )
            self.btn_tunnel.pack(side="left", expand=True, fill="x", padx=(3, 0))
        else:
            self.btn_tunnel = None

        ctk.CTkLabel(card, text="Username", anchor="w", width=360, font=ctk.CTkFont(size=11, weight="bold")).pack(
            padx=24
        )
        self.user_entry = ctk.CTkEntry(card, width=360, height=34, placeholder_text="e.g. ujjal")
        if self.cfg.get("username"):
            self.user_entry.insert(0, self.cfg["username"])
        self.user_entry.pack(padx=24, pady=(4, 8))

        ctk.CTkLabel(card, text="Password", anchor="w", width=360, font=ctk.CTkFont(size=11, weight="bold")).pack(
            padx=24
        )
        self.pass_entry = ctk.CTkEntry(card, width=360, height=34, show="*", placeholder_text="Password")
        self.pass_entry.pack(padx=24, pady=(4, 10))
        self.pass_entry.bind("<Return>", lambda _e: self._handle_login())

        self.login_error_lbl = ctk.CTkLabel(
            card,
            text="",
            text_color="#f87171",
            font=ctk.CTkFont(size=11),
            wraplength=350,
            justify="center",
        )
        self.login_error_lbl.pack(padx=24, pady=(0, 6))

        self.btn_login = ctk.CTkButton(
            card,
            text="Sign In",
            width=360,
            height=38,
            font=ctk.CTkFont(size=13, weight="bold"),
            fg_color="#10b981",
            hover_color="#059669",
            command=self._handle_login,
        )
        self.btn_login.pack(padx=24, pady=(0, 12))

        self.login_update_banner = ctk.CTkButton(
            card,
            text="",
            width=360,
            height=30,
            font=ctk.CTkFont(size=11, weight="bold"),
            fg_color="#b45309",
            hover_color="#d97706",
            text_color="#ffffff",
            command=self._show_update_dialog,
        )
        ctk.CTkLabel(
            card,
            text=f"Installed Version: v{APP_VERSION}",
            font=ctk.CTkFont(size=10),
            text_color="#64748b",
        ).pack(padx=24, pady=(0, 14))

        self.after(900, lambda: self._check_for_updates_async(show_popup=True, use_entry_url=True))

    def _set_server_entry(self, url):
        self.server_entry.delete(0, "end")
        self.server_entry.insert(0, url)

    def _handle_connect_tunnel(self):
        if not self.btn_tunnel:
            return
        self._set_server_entry(DEFAULT_TUNNEL_URL)
        self.btn_tunnel.configure(state="disabled", text="...")
        self.login_error_lbl.configure(text="Starting SSH tunnel...", text_color="#38bdf8")

        def do():
            return self._ensure_ssh_tunnel()

        def ok(res):
            success, msg = res
            if self.btn_tunnel and self.btn_tunnel.winfo_exists():
                self.btn_tunnel.configure(state="normal", text="Tunnel (:9443)")
            self.login_error_lbl.configure(
                text=msg,
                text_color="#34d399" if success else "#f87171",
            )

        self.run_async(do, ok, lambda m: ok((False, m)))

    def _handle_login(self):
        server_url = self.server_entry.get().strip() or DEFAULT_LIVE_URL
        username = self.user_entry.get().strip()
        password = self.pass_entry.get()
        if not username or not password:
            self.login_error_lbl.configure(text="Enter username and password.", text_color="#f87171")
            return
        self.api.set_base_url(server_url)
        self.btn_login.configure(state="disabled", text="Signing in...")
        self.login_error_lbl.configure(text="", text_color="#f87171")

        def do_login():
            if server_url.rstrip("/") == DEFAULT_TUNNEL_URL and not is_tcp_open("127.0.0.1", 9443):
                if find_ssh_key():
                    ok_tunnel, msg_tunnel = self._ensure_ssh_tunnel()
                    if not ok_tunnel:
                        raise RuntimeError(f"Auto SSH tunnel failed: {msg_tunnel}")
            return self.api.login(username, password)

        def ok(user):
            self.current_user = user
            self.active_break = user.get("active_break")
            self._break_extra_sec = 0
            self.cfg["server_url"] = server_url
            self.cfg["username"] = username
            save_config(self.cfg)
            self._suppress_autohide_until = time.time() + 4.0
            self._build_main_ui()
            self._refresh_all()
            self._schedule_loops()
            self.after(1200, lambda: self._check_for_updates_async(show_popup=True))

        def err(msg):
            self.btn_login.configure(state="normal", text="Sign In")
            self.login_error_lbl.configure(text=msg, text_color="#f87171")

        self.run_async(do_login, ok, err)

    # ------------------------------------------------------------------
    # Main Reorganized Docked Workspace + Supervisor Details
    # ------------------------------------------------------------------
    def _build_main_ui(self):
        self._clear_root()

        # Compact Top Header + Window Controls Toolbar
        header = ctk.CTkFrame(self, corner_radius=0, fg_color="#0f172a")
        header.pack(fill="x", side="top")

        row1 = ctk.CTkFrame(header, fg_color="transparent")
        row1.pack(fill="x", padx=10, pady=(8, 4))

        ctk.CTkLabel(
            row1,
            text=f"{self.current_user['name']}",
            font=ctk.CTkFont(size=14, weight="bold"),
        ).pack(side="left")

        self.status_badge = ctk.CTkLabel(
            row1,
            text="ONLINE",
            corner_radius=14,
            fg_color="#065f46",
            text_color="#6ee7b7",
            font=ctk.CTkFont(size=11, weight="bold"),
            padx=10,
            pady=3,
        )
        self.status_badge.pack(side="left", padx=8)

        self.btn_update_pill = ctk.CTkButton(
            row1,
            text="Update",
            width=84,
            height=24,
            font=ctk.CTkFont(size=10, weight="bold"),
            fg_color="#d97706",
            hover_color="#b45309",
            text_color="#ffffff",
            command=self._show_update_dialog,
        )
        if self.available_update:
            self._apply_update_indicator()

        ctk.CTkButton(
            row1,
            text="Out",
            width=40,
            height=24,
            font=ctk.CTkFont(size=11, weight="bold"),
            fg_color="#7f1d1d",
            hover_color="#991b1b",
            text_color="#ffffff",
            command=self._handle_logout,
        ).pack(side="right")

        ctk.CTkButton(
            row1,
            text="Sync",
            width=44,
            height=24,
            font=ctk.CTkFont(size=11, weight="bold"),
            fg_color="#1e293b",
            hover_color="#334155",
            text_color="#ffffff",
            command=self._refresh_all,
        ).pack(side="right", padx=(0, 4))

        self.btn_reset_size = ctk.CTkButton(
            row1,
            text="Init",
            width=42,
            height=24,
            font=ctk.CTkFont(size=11, weight="bold"),
            fg_color="#1e293b",
            hover_color="#0369a1",
            text_color="#ffffff",
            command=self._reset_initial_size,
        )
        self.btn_reset_size.pack(side="right", padx=(0, 4))

        # Row 2: Transparency Preset + Auto-Hide + Pin + Wide + Web + Dock
        row2 = ctk.CTkFrame(header, fg_color="transparent")
        row2.pack(fill="x", padx=10, pady=(0, 4))

        self.btn_opacity = ctk.CTkButton(
            row2,
            text="Solid 100%",
            width=82,
            height=24,
            font=ctk.CTkFont(size=10, weight="bold"),
            fg_color="#1e293b",
            hover_color="#334155",
            text_color="#ffffff",
            command=self._cycle_opacity,
        )
        self.btn_opacity.pack(side="left", padx=(0, 4))

        self.btn_autohide = ctk.CTkButton(
            row2,
            text="Hide:ON",
            width=64,
            height=24,
            font=ctk.CTkFont(size=10, weight="bold"),
            fg_color="#0f766e",
            hover_color="#0d9488",
            text_color="#ffffff",
            command=self._toggle_auto_hide,
        )
        self.btn_autohide.pack(side="left", padx=(0, 4))

        self.btn_topmost = ctk.CTkButton(
            row2,
            text="Pin:ON",
            width=58,
            height=24,
            font=ctk.CTkFont(size=10, weight="bold"),
            fg_color="#1d4ed8",
            hover_color="#2563eb",
            text_color="#ffffff",
            command=self._toggle_topmost,
        )
        self.btn_topmost.pack(side="left", padx=(0, 4))

        self.btn_expand = ctk.CTkButton(
            row2,
            text="Wide",
            width=56,
            height=24,
            font=ctk.CTkFont(size=10, weight="bold"),
            fg_color="#334155",
            hover_color="#475569",
            text_color="#ffffff",
            command=self._toggle_expand,
        )
        self.btn_expand.pack(side="left", padx=(0, 4))

        ctk.CTkButton(
            row2,
            text="Web",
            width=46,
            height=24,
            font=ctk.CTkFont(size=10, weight="bold"),
            fg_color="#0284c7",
            hover_color="#0369a1",
            text_color="#ffffff",
            command=self._open_full_web_mode,
        ).pack(side="left", padx=(0, 4))

        ctk.CTkButton(
            row2,
            text="Dock",
            width=46,
            height=24,
            font=ctk.CTkFont(size=10, weight="bold"),
            fg_color="#1e293b",
            hover_color="#334155",
            text_color="#ffffff",
            command=self._collapse_to_edge,
        ).pack(side="right")

        # Row 3: Live Transparency Level Control Bar
        row3 = ctk.CTkFrame(header, fg_color="#1e293b", corner_radius=8)
        row3.pack(fill="x", padx=10, pady=(0, 5))

        ctk.CTkLabel(
            row3,
            text="Transparency",
            font=ctk.CTkFont(size=10, weight="bold"),
            text_color="#e2e8f0",
        ).pack(side="left", padx=(8, 4), pady=4)

        ctk.CTkButton(
            row3,
            text="-",
            width=24,
            height=20,
            font=ctk.CTkFont(size=12, weight="bold"),
            fg_color="#334155",
            hover_color="#475569",
            text_color="#ffffff",
            command=lambda: self._step_opacity(-0.08),
        ).pack(side="left", padx=2, pady=3)

        self.alpha_slider = ctk.CTkSlider(
            row3,
            from_=MIN_OPACITY,
            to=MAX_OPACITY,
            number_of_steps=65,
            height=14,
            button_color="#38bdf8",
            button_hover_color="#0ea5e9",
            progress_color="#0284c7",
            command=self._set_opacity,
        )
        self.alpha_slider.set(self.opacity_level)
        self.alpha_slider.pack(side="left", fill="x", expand=True, padx=6, pady=4)

        ctk.CTkButton(
            row3,
            text="+",
            width=24,
            height=20,
            font=ctk.CTkFont(size=12, weight="bold"),
            fg_color="#334155",
            hover_color="#475569",
            text_color="#ffffff",
            command=lambda: self._step_opacity(0.08),
        ).pack(side="left", padx=2, pady=3)

        self.alpha_pct_label = ctk.CTkLabel(
            row3,
            text=f"{int(round(self.opacity_level * 100))}%",
            width=38,
            font=ctk.CTkFont(size=10, weight="bold"),
            text_color="#ffffff",
        )
        self.alpha_pct_label.pack(side="right", padx=(2, 8), pady=4)

        self.toast_label = ctk.CTkLabel(
            header,
            text=f"Connected: {self.api.base_url}",
            font=ctk.CTkFont(size=10),
            text_color="#94a3b8",
            anchor="w",
        )
        self.toast_label.pack(fill="x", padx=10, pady=(0, 5))

        self._update_toolbar_buttons()

        # Reorganized Tabbed Area (Compact + WhatsApp + Full Web View)
        self.tabview = ctk.CTkTabview(self, command=self._on_tab_change)
        self.tabview.pack(fill="both", expand=True, padx=8, pady=(2, 8))
        self.tab_quick = self.tabview.add("Quick")
        self.tab_supervisor = self.tabview.add("Supervisor")
        self.tab_breaks = self.tabview.add("Breaks")
        self.tab_wa = self.tabview.add("WhatsApp")
        self.tab_web = self.tabview.add("Full Web")

        self._build_quick_tab()
        self._build_supervisor_tab()
        self._build_breaks_tab()
        self._build_whatsapp_tab()
        self._build_web_tab()

    def _build_quick_tab(self):
        scroll = ctk.CTkScrollableFrame(self.tab_quick, fg_color="transparent")
        scroll.pack(fill="both", expand=True)

        # 1. Break Mode Buttons (Compact 3x2 + full-width BACK button)
        break_frame = ctk.CTkFrame(scroll, corner_radius=10, border_width=1, border_color="#334155")
        break_frame.pack(fill="x", pady=(2, 8))

        b_head = ctk.CTkFrame(break_frame, fg_color="transparent")
        b_head.pack(fill="x", padx=10, pady=(8, 2))
        ctk.CTkLabel(b_head, text="Break Mode", font=ctk.CTkFont(size=12, weight="bold"), text_color="#ffffff").pack(
            side="left"
        )
        self.break_timer_label = ctk.CTkLabel(
            b_head, text="Online", font=ctk.CTkFont(size=11, weight="bold"), text_color="#34d399"
        )
        self.break_timer_label.pack(side="right")

        cats_grid = ctk.CTkFrame(break_frame, fg_color="transparent")
        cats_grid.pack(fill="x", padx=8, pady=(2, 4))
        self.break_buttons = {}
        for idx, (cat, color) in enumerate(BREAK_CATEGORIES):
            r, c = divmod(idx, 3)
            short_lbl = cat.replace(" Break", "") if cat != "Break" else "Break"
            btn = ctk.CTkButton(
                cats_grid,
                text=short_lbl,
                height=32,
                font=ctk.CTkFont(size=11, weight="bold"),
                fg_color="#1e293b",
                border_width=1,
                border_color=color,
                hover_color=color,
                text_color="#ffffff",
                command=lambda c_name=cat: self._start_break(c_name),
            )
            btn.grid(row=r, column=c, padx=3, pady=3, sticky="ew")
            cats_grid.grid_columnconfigure(c, weight=1)
            self.break_buttons[cat] = btn

        self.btn_back_online = ctk.CTkButton(
            break_frame,
            text="BACK (Go Online)",
            height=34,
            font=ctk.CTkFont(size=12, weight="bold"),
            fg_color="#065f46",
            hover_color="#059669",
            text_color="#ffffff",
            text_color_disabled="#ffffff",
            state="disabled",
            command=self._end_break_back,
        )
        self.btn_back_online.pack(fill="x", padx=11, pady=(2, 9))

        # 2. Easy Task Entry (Minimum typing, 2x5 quick presets)
        task_frame = ctk.CTkFrame(scroll, corner_radius=10, border_width=1, border_color="#334155")
        task_frame.pack(fill="x", pady=(0, 8))

        t_head = ctk.CTkFrame(task_frame, fg_color="transparent")
        t_head.pack(fill="x", padx=10, pady=(8, 4))
        ctk.CTkLabel(
            t_head, text="Quick Task Entry", font=ctk.CTkFont(size=12, weight="bold"), text_color="#ffffff"
        ).pack(side="left")

        self.auto_start_var = ctk.BooleanVar(value=True)
        ctk.CTkSwitch(
            t_head,
            text="1-Tap Start",
            variable=self.auto_start_var,
            font=ctk.CTkFont(size=11, weight="bold"),
            text_color="#ffffff",
        ).pack(side="right")

        input_row = ctk.CTkFrame(task_frame, fg_color="transparent")
        input_row.pack(fill="x", padx=10, pady=(0, 6))
        self.ref_entry = ctk.CTkEntry(input_row, width=96, height=32, placeholder_text="TKI / CR#")
        self.ref_entry.pack(side="left", padx=(0, 6))
        self.task_desc_entry = ctk.CTkEntry(input_row, height=32, placeholder_text="Short note or tap preset...")
        self.task_desc_entry.pack(side="left", fill="x", expand=True)

        preset_grid = ctk.CTkFrame(task_frame, fg_color="transparent")
        preset_grid.pack(fill="x", padx=8, pady=(0, 6))
        for i, (label, desc) in enumerate(DEFAULT_TASK_PRESETS):
            r, c = divmod(i, 2)
            btn = ctk.CTkButton(
                preset_grid,
                text=label,
                height=30,
                font=ctk.CTkFont(size=11, weight="bold"),
                fg_color="#0f172a",
                border_width=1,
                border_color="#38bdf8",
                hover_color="#0369a1",
                text_color="#ffffff",
                command=lambda d=desc: self._on_preset_click(d),
            )
            btn.grid(row=r, column=c, padx=3, pady=3, sticky="ew")
            preset_grid.grid_columnconfigure(c, weight=1)

        act_row = ctk.CTkFrame(task_frame, fg_color="transparent")
        act_row.pack(fill="x", padx=10, pady=(2, 10))
        for txt, col, hov, fn in (
            ("Start", "#2563eb", "#1d4ed8", lambda: self._create_task("In Progress")),
            ("Finish", "#10b981", "#059669", self._quick_finish_active),
            ("Done", "#0891b2", "#0e7490", lambda: self._create_task("Completed")),
            ("Pending", "#ca8a04", "#a16207", lambda: self._create_task("Pending")),
        ):
            ctk.CTkButton(
                act_row,
                text=txt,
                height=32,
                fg_color=col,
                hover_color=hov,
                text_color="#ffffff",
                font=ctk.CTkFont(size=11, weight="bold"),
                command=fn,
            ).pack(side="left", expand=True, fill="x", padx=2)

        # 3. My Running Tasks
        my_frame = ctk.CTkFrame(scroll, corner_radius=10, border_width=1, border_color="#334155")
        my_frame.pack(fill="x", pady=(0, 4))
        ctk.CTkLabel(
            my_frame, text="My Active Tasks", font=ctk.CTkFont(size=12, weight="bold"), text_color="#ffffff"
        ).pack(anchor="w", padx=10, pady=(8, 4))
        self.my_tasks_container = ctk.CTkFrame(my_frame, fg_color="transparent")
        self.my_tasks_container.pack(fill="x", padx=8, pady=(0, 8))

    def _build_supervisor_tab(self):
        # 4 Compact Live KPIs
        kpi_row = ctk.CTkFrame(self.tab_supervisor, fg_color="transparent")
        kpi_row.pack(fill="x", pady=(2, 6))
        self.kpi_labels = {}
        for idx, (key, title, color) in enumerate(
            [
                ("on_duty_count", "Duty", "#38bdf8"),
                ("available_count", "Avail", "#10b981"),
                ("busy_count", "Busy", "#ef4444"),
                ("break_count", "Break", "#fb923c"),
            ]
        ):
            box = ctk.CTkFrame(kpi_row, corner_radius=8, border_width=1, border_color="#334155")
            box.grid(row=0, column=idx, padx=3, sticky="ew")
            kpi_row.grid_columnconfigure(idx, weight=1)
            ctk.CTkLabel(box, text=title, font=ctk.CTkFont(size=10, weight="bold"), text_color="#94a3b8").pack(
                pady=(6, 0)
            )
            lbl = ctk.CTkLabel(box, text="0", font=ctk.CTkFont(size=20, weight="bold"), text_color=color)
            lbl.pack(pady=(0, 6))
            self.kpi_labels[key] = lbl

        # Filter Chips + Search
        filter_row = ctk.CTkFrame(self.tab_supervisor, fg_color="transparent")
        filter_row.pack(fill="x", pady=(0, 4))
        self.sup_filter_btns = {}
        for f_key, f_lbl in [("all", "All"), ("available", "Avail"), ("busy", "Busy"), ("break", "Break"), ("offline", "Off")]:
            b = ctk.CTkButton(
                filter_row,
                text=f_lbl,
                width=52,
                height=26,
                font=ctk.CTkFont(size=10, weight="bold"),
                fg_color="#0284c7" if f_key == "all" else "#1e293b",
                hover_color="#0369a1",
                command=lambda fk=f_key: self._set_supervisor_filter(fk),
            )
            b.pack(side="left", padx=2)
            self.sup_filter_btns[f_key] = b

        self.sup_search_entry = ctk.CTkEntry(
            self.tab_supervisor, height=28, placeholder_text="Search engineer or active task..."
        )
        self.sup_search_entry.pack(fill="x", pady=(2, 6))
        self.sup_search_entry.bind("<KeyRelease>", lambda _e: self._render_duty_dashboard())

        # Engineer List + Drill-down Details Pane
        self.sup_split = ctk.CTkFrame(self.tab_supervisor, fg_color="transparent")
        self.sup_split.pack(fill="both", expand=True)

        self.duty_engineers_scroll = ctk.CTkScrollableFrame(self.sup_split, fg_color="transparent")
        self.duty_engineers_scroll.pack(fill="both", expand=True)

        self.sup_detail_frame = ctk.CTkFrame(self.sup_split, corner_radius=10, border_width=1, border_color="#38bdf8", fg_color="#0f172a")
        self.sup_detail_header = ctk.CTkFrame(self.sup_detail_frame, fg_color="transparent")
        self.sup_detail_header.pack(fill="x", padx=10, pady=(6, 2))
        self.sup_detail_title = ctk.CTkLabel(
            self.sup_detail_header, text="Engineer Details", font=ctk.CTkFont(size=12, weight="bold"), text_color="#38bdf8"
        )
        self.sup_detail_title.pack(side="left")
        ctk.CTkButton(
            self.sup_detail_header,
            text="Close",
            width=46,
            height=22,
            font=ctk.CTkFont(size=10),
            fg_color="#1e293b",
            command=self._close_supervisor_detail,
        ).pack(side="right")

        self.sup_detail_body = ctk.CTkScrollableFrame(self.sup_detail_frame, height=170, fg_color="transparent")
        self.sup_detail_body.pack(fill="x", padx=8, pady=(0, 8))

    def _build_breaks_tab(self):
        head = ctk.CTkFrame(self.tab_breaks, corner_radius=8, fg_color="#0f172a")
        head.pack(fill="x", pady=(2, 6))
        ctk.CTkLabel(head, text="Today's Break Totals", font=ctk.CTkFont(size=12, weight="bold")).pack(
            side="left", padx=10, pady=8
        )
        self.break_grand_lbl = ctk.CTkLabel(
            head, text="0 breaks · 0s", font=ctk.CTkFont(size=11, weight="bold"), text_color="#fb923c"
        )
        self.break_grand_lbl.pack(side="right", padx=10, pady=8)

        self.break_cats_scroll = ctk.CTkScrollableFrame(self.tab_breaks, fg_color="transparent")
        self.break_cats_scroll.pack(fill="both", expand=True)

    def _build_whatsapp_tab(self):
        top = ctk.CTkFrame(self.tab_wa, corner_radius=8, fg_color="#0f172a")
        top.pack(fill="x", pady=(2, 6))

        self.wa_conn_lbl = ctk.CTkLabel(
            top, text="WA: Checking...", font=ctk.CTkFont(size=11, weight="bold"), text_color="#94a3b8"
        )
        self.wa_conn_lbl.pack(side="left", padx=10, pady=7)

        ctk.CTkButton(
            top,
            text="QR / Manage",
            width=84,
            height=24,
            font=ctk.CTkFont(size=10, weight="bold"),
            fg_color="#059669",
            hover_color="#047857",
            text_color="#ffffff",
            command=lambda: self._navigate_webview("/whatsapp/"),
        ).pack(side="right", padx=(4, 8), pady=6)

        self.wa_counts_lbl = ctk.CTkLabel(
            top, text="Inst:0 | TS:0", font=ctk.CTkFont(size=10, weight="bold"), text_color="#38bdf8"
        )
        self.wa_counts_lbl.pack(side="right", padx=6, pady=7)

        frow = ctk.CTkFrame(self.tab_wa, fg_color="transparent")
        frow.pack(fill="x", pady=(0, 4))
        self.wa_filter_btns = {}
        for dkey, dlbl in [("relevant", "All"), ("installation", "Install"), ("troubleshoot", "T-Shoot"), ("sat", "SAT"), ("all", "All Msg")]:
            b = ctk.CTkButton(
                frow,
                text=dlbl,
                height=25,
                width=58,
                font=ctk.CTkFont(size=10, weight="bold"),
                fg_color="#0284c7" if dkey == "relevant" else "#1e293b",
                hover_color="#0369a1",
                text_color="#ffffff",
                command=lambda dk=dkey: self._set_wa_filter(dk),
            )
            b.pack(side="left", padx=2)
            self.wa_filter_btns[dkey] = b

        self.wa_tagged_btn = ctk.CTkButton(
            frow,
            text="NGNC Only",
            height=25,
            width=74,
            font=ctk.CTkFont(size=10, weight="bold"),
            fg_color="#059669",
            hover_color="#047857",
            text_color="#ffffff",
            command=self._toggle_wa_tagged_only,
        )
        self.wa_tagged_btn.pack(side="right", padx=2)

        self.wa_search_entry = ctk.CTkEntry(self.tab_wa, height=28, placeholder_text="Search CR#, ID, OLT, VLAN, group...")
        self.wa_search_entry.pack(fill="x", pady=(2, 6))
        self.wa_search_entry.bind("<Return>", lambda _e: self._refresh_all())
        self.wa_search_entry.bind("<KeyRelease>", lambda _e: self._render_whatsapp_tab())

        self.wa_scroll = ctk.CTkScrollableFrame(self.tab_wa, fg_color="transparent")
        self.wa_scroll.pack(fill="both", expand=True)

    def _set_wa_filter(self, domain_key):
        self._wa_domain_filter = domain_key
        for k, b in self.wa_filter_btns.items():
            b.configure(fg_color="#0284c7" if k == domain_key else "#1e293b")
        self._refresh_all()

    def _toggle_wa_tagged_only(self):
        self._wa_tagged_only = not self._wa_tagged_only
        self.wa_tagged_btn.configure(
            text="NGNC Only" if self._wa_tagged_only else "All Groups",
            fg_color="#059669" if self._wa_tagged_only else "#475569",
        )
        self._refresh_all()

    def _create_task_from_wa(self, msg_id):
        if not self.current_user:
            return
        owner = self.current_user["name"]

        def do():
            return self.api.create_task_from_whatsapp(msg_id, owner, status="In Progress")

        def ok(res):
            t = res.get("task") or {}
            tid = t.get("id") or res.get("task_id")
            self.set_toast(f"Created {tid} from WhatsApp #{msg_id}")
            self._refresh_all()

        self.run_async(do, ok)

    def _build_web_tab(self):
        nav = ctk.CTkFrame(self.tab_web, corner_radius=8, fg_color="#0f172a")
        nav.pack(fill="x", pady=(2, 6))

        for lbl, path, col in (
            ("Dashboard", "/", "#0284c7"),
            ("WhatsApp Ops", "/whatsapp/", "#059669"),
            ("Troubleshoot Only", "/whatsapp/?domain=troubleshoot", "#ea580c"),
            ("SAT Only", "/whatsapp/?domain=sat", "#7e22ce"),
            ("Customer Tracker", "/customer-tracker", "#1e293b"),
            ("OLT T-Shoot", "/olt-t-shoot", "#1e293b"),
            ("VLAN Search", "/vlan-search", "#1e293b"),
        ):
            ctk.CTkButton(
                nav,
                text=lbl,
                height=26,
                width=98,
                font=ctk.CTkFont(size=10, weight="bold"),
                fg_color=col,
                hover_color="#0369a1",
                text_color="#ffffff",
                command=lambda p=path: self._navigate_webview(p),
            ).pack(side="left", padx=3, pady=5)

        ctk.CTkButton(
            nav,
            text="Init Size",
            height=26,
            width=76,
            font=ctk.CTkFont(size=10, weight="bold"),
            fg_color="#334155",
            hover_color="#475569",
            text_color="#ffffff",
            command=self._reset_initial_size,
        ).pack(side="right", padx=(2, 6), pady=5)

        ctk.CTkButton(
            nav,
            text="Reload",
            height=26,
            width=60,
            font=ctk.CTkFont(size=10, weight="bold"),
            fg_color="#0f766e",
            hover_color="#0d9488",
            text_color="#ffffff",
            command=lambda: self._navigate_webview(self._wv_current_url or "/"),
        ).pack(side="right", padx=2, pady=5)

        self.web_status_lbl = ctk.CTkLabel(
            nav,
            text="Embedded Full Web Console (Auto-Authenticated)",
            font=ctk.CTkFont(size=10),
            text_color="#94a3b8",
        )
        self.web_status_lbl.pack(side="left", padx=8)

        self.web_host_frame = ctk.CTkFrame(
            self.tab_web,
            corner_radius=8,
            fg_color="#0f172a",
            border_width=1,
            border_color="#334155",
        )
        self.web_host_frame.pack(fill="both", expand=True)
        self.web_host_frame.bind("<Configure>", self._on_window_configure)
        ctk.CTkLabel(
            self.web_host_frame,
            text="Loading full web dashboard inside Extended mode...",
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color="#94a3b8",
        ).pack(expand=True)

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------
    def _set_supervisor_filter(self, f_key):
        self._supervisor_filter = f_key
        for k, btn in self.sup_filter_btns.items():
            btn.configure(fg_color="#0284c7" if k == f_key else "#1e293b")
        self._render_duty_dashboard()

    def _close_supervisor_detail(self):
        self._selected_supervisor_eng = None
        self.sup_detail_frame.pack_forget()

    def _select_supervisor_engineer(self, eng):
        self._selected_supervisor_eng = eng.get("username")
        self._render_supervisor_detail(eng)

    def _build_full_desc(self, desc):
        ref = self.ref_entry.get().strip()
        if ref and ref.lower() not in desc.lower():
            return f"[{ref}] {desc}"
        return desc

    def _on_preset_click(self, preset_desc):
        full_desc = self._build_full_desc(preset_desc)
        self.task_desc_entry.delete(0, "end")
        self.task_desc_entry.insert(0, full_desc)
        if self.auto_start_var.get():
            self._create_task("In Progress")

    def _create_task(self, status):
        if not self.current_user:
            return
        desc = self.task_desc_entry.get().strip()
        if not desc:
            self.set_toast("Tap a preset or enter task description first.", is_error=True)
            return
        desc = self._build_full_desc(desc)
        owner = self.current_user["name"]
        pending_reason = "Pending dependency" if status == "Pending" else ""

        def do():
            return self.api.create_task(desc, owner, status=status, pending_reason=pending_reason)

        def ok(t):
            self.task_desc_entry.delete(0, "end")
            self.ref_entry.delete(0, "end")
            self.set_toast(f"{t['id']} ({status}): {t['description']}")
            self._refresh_all()

        self.run_async(do, ok)

    def _complete_task(self, task_id):
        def do():
            return self.api.complete_task(task_id)

        def ok(t):
            self.set_toast(f"Completed {t['id']} ({t.get('duration', '-')})")
            self._refresh_all()

        self.run_async(do, ok)

    def _quick_finish_active(self):
        if not self.current_user:
            return

        def do():
            return self.api.quick_finish(self.current_user["username"], self.current_user["name"])

        def ok(res):
            code, data = res
            if code == 200 and data.get("success"):
                t = data["task"]
                self.set_toast(f"Finished {t['id']} ({t.get('duration', '-')})")
                self._refresh_all()
            elif code == 409:
                self.set_toast("Multiple active tasks — click Finish on exact task below.", is_error=True)
            else:
                self.set_toast(data.get("message") or "No active task to finish.", is_error=True)

        self.run_async(do, ok)

    def _start_break(self, category):
        if not self.current_user:
            return

        def do():
            return self.api.start_break(self.current_user["username"], self.current_user["name"], category)

        def ok(data):
            self.active_break = data.get("active_break")
            self._break_extra_sec = 0
            self.set_toast(data.get("message", f"Break Mode: {category}"))
            self._update_status_banner()
            self._refresh_all()

        self.run_async(do, ok)

    def _end_break_back(self):
        if not self.current_user:
            return

        def do():
            return self.api.end_break_back(self.current_user["username"])

        def ok(data):
            self.active_break = None
            self._break_extra_sec = 0
            self.set_toast(data.get("message", "You are now Online."))
            self._update_status_banner()
            self._refresh_all()

        self.run_async(do, ok)

    def _handle_logout(self):
        self._stop_loops()
        self._stop_webview()
        self._restore_from_edge()
        if self.current_user:
            uname = self.current_user["username"]
            threading.Thread(target=lambda: self.api.logout(uname), daemon=True).start()
        self.current_user = None
        self.active_break = None
        self._break_extra_sec = 0
        self._build_login_ui()

    def _on_close(self):
        self._stop_loops()
        self._stop_webview()
        self._destroy_edge_pill()
        if self.current_user and not self.active_break:
            self.api.logout(self.current_user["username"])
        if self._tunnel_proc and self._tunnel_proc.poll() is None:
            try:
                self._tunnel_proc.terminate()
            except Exception:
                pass
        self.destroy()

    # ------------------------------------------------------------------
    # Refresh & Live Timers
    # ------------------------------------------------------------------
    def _schedule_loops(self):
        self._stop_loops()
        self._poll_job = self.after(10000, self._poll_tick)
        self._timer_job = self.after(1000, self._timer_tick)
        self._autohide_job = self.after(600, self._autohide_tick)

    def _stop_loops(self):
        for attr in ("_poll_job", "_timer_job", "_autohide_job"):
            job = getattr(self, attr, None)
            if job:
                try:
                    self.after_cancel(job)
                except Exception:
                    pass
                setattr(self, attr, None)

    def _poll_tick(self):
        if self.current_user:
            self._refresh_all()
            if (time.monotonic() - self._last_update_check_ts) >= 300:
                self._check_for_updates_async(show_popup=True)
            self._poll_job = self.after(10000, self._poll_tick)

    def _apply_update_indicator(self):
        info = self.available_update
        if not info:
            return
        ver = info.get("desktop_version") or info.get("latest_version") or ""
        if self.btn_update_pill and self.btn_update_pill.winfo_exists():
            self.btn_update_pill.configure(text=f"Upgrade v{ver}")
            if not self.btn_update_pill.winfo_ismapped():
                self.btn_update_pill.pack(side="left", padx=(0, 4))
        if self.login_update_banner and self.login_update_banner.winfo_exists():
            self.login_update_banner.configure(text=f"New Update v{ver} Ready — Click to Upgrade")
            if not self.login_update_banner.winfo_ismapped():
                self.login_update_banner.pack(padx=24, pady=(0, 10))

    def _check_for_updates_async(self, show_popup=False, use_entry_url=False):
        self._last_update_check_ts = time.monotonic()
        if use_entry_url and hasattr(self, "server_entry") and self.server_entry.winfo_exists():
            candidate = self.server_entry.get().strip()
            if candidate:
                self.api.set_base_url(candidate)

        def do():
            return self.api.get_app_version()

        def ok(info):
            latest = str(info.get("desktop_version") or info.get("latest_version") or "").strip().lstrip("v")
            if not latest:
                return
            if _parse_semver(latest) > _parse_semver(APP_VERSION):
                self.available_update = info
                self._apply_update_indicator()
                if show_popup and self._notified_update_ver != latest:
                    self._notified_update_ver = latest
                    self._show_update_dialog()

        self.run_async(do, ok, lambda _err: None)

    def _show_update_dialog(self):
        info = self.available_update
        if not info:
            return
        if self._update_modal and self._update_modal.winfo_exists():
            self._update_modal.lift()
            self._update_modal.focus_force()
            return

        latest = str(info.get("desktop_version") or info.get("latest_version") or "").strip().lstrip("v")
        title_txt = str(info.get("release_title") or f"v{latest}")
        notes_txt = str(info.get("release_notes") or "Performance improvements and bug fixes.").strip()
        avail = bool(info.get("desktop_available"))
        fname = str(info.get("desktop_filename") or f"NGNC-Dashboard-Desktop-v{latest}.exe")
        sz_mb = (int(info.get("desktop_size") or 0) / (1024 * 1024)) if info.get("desktop_size") else 0.0

        win = ctk.CTkToplevel(self)
        self._update_modal = win
        win.title(f"Update Available — v{latest}")
        win.geometry("450x370")
        win.attributes("-topmost", True)
        win.configure(fg_color="#0f172a")
        win.grab_set()

        ctk.CTkLabel(
            win,
            text=f"New Version Ready: v{latest}",
            font=ctk.CTkFont(size=17, weight="bold"),
            text_color="#34d399",
        ).pack(anchor="w", padx=18, pady=(16, 4))

        ctk.CTkLabel(
            win,
            text=f"Installed: v{APP_VERSION}   ->   Latest: v{latest}" + (f"   ({sz_mb:.1f} MB)" if sz_mb > 0 else ""),
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color="#cbd5e1",
        ).pack(anchor="w", padx=18, pady=(0, 8))

        box = ctk.CTkTextbox(win, height=160, fg_color="#1e293b", text_color="#e2e8f0", border_width=1, border_color="#334155")
        box.pack(fill="both", expand=True, padx=18, pady=(0, 10))
        box.insert("1.0", f"{title_txt}\n\n{notes_txt}")
        box.configure(state="disabled")

        status_lbl = ctk.CTkLabel(win, text="", font=ctk.CTkFont(size=11), text_color="#38bdf8")
        status_lbl.pack(anchor="w", padx=18, pady=(0, 4))

        pbar = ctk.CTkProgressBar(win)
        pbar.set(0)

        btn_row = ctk.CTkFrame(win, fg_color="transparent")
        btn_row.pack(fill="x", padx=18, pady=(4, 14))

        def start_download():
            if not avail:
                import webbrowser
                webbrowser.open(str(info.get("github_releases_url") or self.api.base_url))
                return
            btn_dl.configure(state="disabled", text="Downloading...")
            pbar.pack(fill="x", padx=18, pady=(0, 8), before=btn_row)
            target_dir = get_app_dir() if getattr(sys, "frozen", False) else os.path.join(os.path.expanduser("~"), "Downloads")
            try:
                test_probe = os.path.join(target_dir, ".write_probe")
                open(test_probe, "wb").close()
                os.remove(test_probe)
            except Exception:
                target_dir = os.path.join(os.path.expanduser("~"), "Downloads")
            os.makedirs(target_dir, exist_ok=True)
            dest_exe = os.path.join(target_dir, fname)

            def do_dl():
                def on_prog(done, total):
                    pct = (done / total) if total > 0 else 0.25
                    self.after(0, lambda d=done, t=total, p=pct: (
                        pbar.set(min(1.0, p)),
                        status_lbl.configure(text=f"Downloading {d/(1024*1024):.1f} MB" + (f" / {t/(1024*1024):.1f} MB" if t > 0 else "")),
                    ))
                return self.api.download_file(info.get("desktop_download_url") or "/api/app/download/desktop", dest_exe, progress_cb=on_prog)

            def on_done(saved_path):
                pbar.set(1.0)
                status_lbl.configure(text=f"Saved to {saved_path}. Launching v{latest}...", text_color="#34d399")
                btn_dl.configure(state="normal", text="Launch New Version")
                self.after(600, lambda: _launch_and_exit(saved_path))

            def on_err(msg):
                status_lbl.configure(text=f"Download error: {msg}", text_color="#f87171")
                btn_dl.configure(state="normal", text="Retry Download")

            self.run_async(do_dl, on_done, on_err)

        def _launch_and_exit(exe_path):
            try:
                subprocess.Popen([exe_path], cwd=os.path.dirname(exe_path))
                self.after(400, self._on_close)
            except Exception as exc:
                status_lbl.configure(text=f"Saved at {exe_path} (open manually: {exc})", text_color="#fbbf24")

        btn_dl = ctk.CTkButton(
            btn_row,
            text="Download & Upgrade Now" if avail else "Open Releases Page",
            fg_color="#10b981",
            hover_color="#059669",
            font=ctk.CTkFont(size=12, weight="bold"),
            command=start_download,
        )
        btn_dl.pack(side="left", expand=True, fill="x", padx=(0, 6))

        ctk.CTkButton(
            btn_row,
            text="Later",
            width=84,
            fg_color="#334155",
            hover_color="#475569",
            command=win.destroy,
        ).pack(side="right")

    def _timer_tick(self):
        if self.current_user:
            if self.active_break:
                self._break_extra_sec += 1
            self._update_status_banner()
            self._timer_job = self.after(1000, self._timer_tick)

    def _refresh_all(self):
        if not self.current_user:
            return
        uname = self.current_user["username"]

        def do():
            hb = self.api.heartbeat(uname)
            duty = self.api.get_duty_status(uname)
            tasks = self.api.get_tasks()
            wa_stat = None
            wa_msgs = None
            try:
                wa_stat = self.api.get_whatsapp_status()
                wa_msgs = self.api.get_whatsapp_messages(
                    domain=self._wa_domain_filter, tagged_only=self._wa_tagged_only, limit=60
                )
            except UnauthorizedError:
                raise
            except Exception:
                pass
            return hb, duty, tasks, wa_stat, wa_msgs

        def ok(res):
            hb, duty, tasks, wa_stat, wa_msgs = res
            self.active_break = hb.get("active_break")
            self._break_extra_sec = 0
            self.duty_status = duty
            self.all_tasks = tasks
            if wa_stat is not None:
                self.wa_status_data = wa_stat
            if wa_msgs is not None:
                self.wa_messages = wa_msgs.get("messages", [])
            self._render_all()

        self.run_async(do, ok)

    def _format_break_elapsed(self):
        if not self.active_break:
            return "00:00"
        base_sec = int(self.active_break.get("elapsed_seconds") or 0)
        sec = max(0, base_sec + self._break_extra_sec)
        h, rem = divmod(sec, 3600)
        m, s = divmod(rem, 60)
        return f"{h:02d}:{m:02d}:{s:02d}" if h > 0 else f"{m:02d}:{s:02d}"

    def _update_status_banner(self):
        if not self.current_user or not hasattr(self, "status_badge"):
            return
        owner_low = self.current_user["name"].strip().lower()
        my_active = [
            t for t in self.all_tasks
            if t.get("status") == "In Progress" and str(t.get("owner", "")).strip().lower() == owner_low
        ]

        if self.active_break:
            cat = self.active_break.get("category", "Break")
            elapsed = self._format_break_elapsed()
            self.status_badge.configure(
                text=f"BREAK: {cat.replace(' Break', '')} {elapsed}",
                fg_color="#9a3412",
                text_color="#fed7aa",
            )
            self.break_timer_label.configure(
                text=f"Break Mode: {cat} ({elapsed})",
                text_color="#fb923c",
            )
            self.btn_back_online.configure(
                state="normal",
                fg_color="#10b981",
                text_color="#ffffff",
                text_color_disabled="#ffffff",
            )
            for c, btn in self.break_buttons.items():
                btn.configure(fg_color="#ea580c" if c == cat else "#1e293b")
        elif my_active:
            self.status_badge.configure(
                text=f"BUSY ({len(my_active)})",
                fg_color="#1e3a8a",
                text_color="#93c5fd",
            )
            self.break_timer_label.configure(text=f"Busy in {len(my_active)} task(s)", text_color="#60a5fa")
            self.btn_back_online.configure(
                state="disabled",
                fg_color="#065f46",
                text_color="#ffffff",
                text_color_disabled="#ffffff",
            )
            for btn in self.break_buttons.values():
                btn.configure(fg_color="#1e293b")
        else:
            self.status_badge.configure(
                text="ONLINE",
                fg_color="#065f46",
                text_color="#6ee7b7",
            )
            self.break_timer_label.configure(text="Online (Available)", text_color="#34d399")
            self.btn_back_online.configure(
                state="disabled",
                fg_color="#065f46",
                text_color="#ffffff",
                text_color_disabled="#ffffff",
            )
            for btn in self.break_buttons.values():
                btn.configure(fg_color="#1e293b")

    def _render_all(self):
        self._update_status_banner()
        self._render_my_tasks()
        self._render_duty_dashboard()
        self._render_breaks_tab()
        self._render_whatsapp_tab()

    def _render_whatsapp_tab(self):
        if not hasattr(self, "wa_scroll"):
            return
        if self.wa_status_data:
            b = self.wa_status_data.get("bridge", {})
            st = self.wa_status_data.get("stats", {})
            bst = b.get("status", "offline")
            if bst == "connected":
                self.wa_conn_lbl.configure(text=f"WA Connected ({b.get('phone') or 'OK'})", text_color="#34d399")
            elif bst == "connecting":
                self.wa_conn_lbl.configure(
                    text="WA QR Ready (Click QR)" if b.get("qrAvailable") else "WA Connecting...",
                    text_color="#38bdf8",
                )
            else:
                self.wa_conn_lbl.configure(text=f"WA: {bst}", text_color="#f87171")
            self.wa_counts_lbl.configure(
                text=f"Inst:{st.get('today_installation', 0)} | TS:{st.get('today_troubleshoot', 0)} | SAT:{st.get('today_sat', 0)}"
            )

        for w in self.wa_scroll.winfo_children():
            w.destroy()

        q = self.wa_search_entry.get().strip().lower() if hasattr(self, "wa_search_entry") else ""
        items = self.wa_messages or []
        if q:
            items = [
                m for m in items
                if q in (m.get("body") or "").lower()
                or q in (m.get("chat_title") or "").lower()
                or q in (m.get("sender_name") or "").lower()
                or q in " ".join(m.get("extracted_ids") or []).lower()
            ]
        if not items:
            ctk.CTkLabel(
                self.wa_scroll,
                text="No NGNC Installation/Troubleshoot WhatsApp messages yet.\nClick 'QR / Manage' to pair WhatsApp & tag groups.",
                font=ctk.CTkFont(size=11),
                text_color="#94a3b8",
                justify="center",
            ).pack(pady=18)
            return

        for m in items[:40]:
            dom = m.get("ngnc_domain", "general")
            border_col = "#38bdf8" if dom == "installation" else ("#f97316" if dom == "troubleshoot" else "#334155")
            card = ctk.CTkFrame(self.wa_scroll, corner_radius=8, fg_color="#0f172a", border_width=1, border_color=border_col)
            card.pack(fill="x", pady=4)

            top_r = ctk.CTkFrame(card, fg_color="transparent")
            top_r.pack(fill="x", padx=8, pady=(6, 2))
            badge_txt = "INSTALL" if dom == "installation" else ("T-SHOOT" if dom == "troubleshoot" else "GENERAL")
            ctk.CTkLabel(
                top_r,
                text=f"[{badge_txt}] {m.get('category_label', '')}",
                font=ctk.CTkFont(size=10, weight="bold"),
                text_color=border_col,
            ).pack(side="left")
            ctk.CTkLabel(
                top_r,
                text=(m.get("created_at") or "").split(" ")[-1],
                font=ctk.CTkFont(size=10),
                text_color="#94a3b8",
            ).pack(side="right")

            ids = m.get("extracted_ids") or []
            id_line = f" | IDs: {', '.join(ids[:3])}" if ids else ""
            ctk.CTkLabel(
                card,
                text=f"{m.get('chat_title', '')} · {m.get('sender_name') or m.get('sender_phone') or ''}{id_line}",
                font=ctk.CTkFont(size=10, weight="bold"),
                text_color="#cbd5e1",
                anchor="w",
            ).pack(fill="x", padx=8)

            ctk.CTkLabel(
                card,
                text=(m.get("body") or "")[:240],
                font=ctk.CTkFont(size=11),
                text_color="#f8fafc",
                wraplength=390,
                justify="left",
                anchor="w",
            ).pack(fill="x", padx=8, pady=(2, 4))

            foot = ctk.CTkFrame(card, fg_color="transparent")
            foot.pack(fill="x", padx=8, pady=(0, 6))
            linked = m.get("linked_task_id") or ""
            if linked:
                ctk.CTkLabel(
                    foot,
                    text=f"Task Linked: {linked}",
                    font=ctk.CTkFont(size=10, weight="bold"),
                    text_color="#a855f7",
                ).pack(side="left")
            else:
                ctk.CTkButton(
                    foot,
                    text="+ Start Task",
                    width=84,
                    height=24,
                    font=ctk.CTkFont(size=10, weight="bold"),
                    fg_color="#059669",
                    hover_color="#047857",
                    text_color="#ffffff",
                    command=lambda mid=m["id"]: self._create_task_from_wa(mid),
                ).pack(side="right")

    def _render_my_tasks(self):
        for w in self.my_tasks_container.winfo_children():
            w.destroy()
        owner_low = self.current_user["name"].strip().lower()
        my_active = [
            t for t in self.all_tasks
            if t.get("status") == "In Progress" and str(t.get("owner", "")).strip().lower() == owner_low
        ]
        if not my_active:
            ctk.CTkLabel(
                self.my_tasks_container,
                text="No running task. Tap a preset above to start.",
                font=ctk.CTkFont(size=11),
                text_color="#94a3b8",
            ).pack(pady=8)
            return

        for t in my_active:
            row = ctk.CTkFrame(self.my_tasks_container, corner_radius=8, fg_color="#0f172a")
            row.pack(fill="x", pady=3)
            info = ctk.CTkFrame(row, fg_color="transparent")
            info.pack(side="left", fill="x", expand=True, padx=8, pady=6)
            ctk.CTkLabel(
                info,
                text=f"{t['id']} · {t.get('start_time', '')}",
                font=ctk.CTkFont(size=10, weight="bold"),
                text_color="#38bdf8",
            ).pack(anchor="w")
            ctk.CTkLabel(
                info,
                text=t.get("description", ""),
                font=ctk.CTkFont(size=11),
                wraplength=290,
                justify="left",
            ).pack(anchor="w")
            ctk.CTkButton(
                row,
                text="Finish",
                width=64,
                height=28,
                fg_color="#10b981",
                hover_color="#059669",
                font=ctk.CTkFont(size=11, weight="bold"),
                command=lambda tid=t["id"]: self._complete_task(tid),
            ).pack(side="right", padx=8, pady=6)

    def _render_duty_dashboard(self):
        if not self.duty_status:
            return
        summary = self.duty_status.get("summary", {})
        for k, lbl in self.kpi_labels.items():
            lbl.configure(text=str(summary.get(k, 0)))

        for w in self.duty_engineers_scroll.winfo_children():
            w.destroy()

        q = self.sup_search_entry.get().strip().lower() if hasattr(self, "sup_search_entry") else ""
        engineers = self.duty_status.get("engineers", [])
        filtered = []
        for e in engineers:
            st = e.get("state", "offline")
            if self._supervisor_filter != "all" and st != self._supervisor_filter:
                continue
            if q:
                blob = (
                    f"{e.get('name', '')} {e.get('state_label', '')} "
                    + " ".join(f"{t.get('id', '')} {t.get('description', '')}" for t in e.get("active_tasks", []))
                ).lower()
                if q not in blob:
                    continue
            filtered.append(e)

        if not filtered:
            ctk.CTkLabel(
                self.duty_engineers_scroll,
                text="No matching engineers in this filter.",
                font=ctk.CTkFont(size=11),
                text_color="#94a3b8",
            ).pack(pady=14)
        else:
            pill_colors = {
                "available": ("#065f46", "#6ee7b7"),
                "busy": ("#7f1d1d", "#fca5a5"),
                "break": ("#9a3412", "#fed7aa"),
                "offline": ("#713f12", "#fde047"),
            }
            for e in filtered:
                is_sel = self._selected_supervisor_eng == e.get("username")
                row = ctk.CTkFrame(
                    self.duty_engineers_scroll,
                    corner_radius=8,
                    fg_color="#172554" if is_sel else "#0f172a",
                    border_width=1 if is_sel else 0,
                    border_color="#38bdf8",
                )
                row.pack(fill="x", pady=3)
                left = ctk.CTkFrame(row, fg_color="transparent")
                left.pack(side="left", fill="x", expand=True, padx=8, pady=6)

                shift_txt = f" [{e['shift_code']}]" if e.get("shift_code") else ""
                brk_txt = f" · {e.get('today_breaks_count', 0)} brk ({e.get('today_breaks_formatted', '0s')})"
                name_lbl = ctk.CTkLabel(
                    left,
                    text=f"{e['name']}{shift_txt}{brk_txt}",
                    font=ctk.CTkFont(size=12, weight="bold"),
                )
                name_lbl.pack(anchor="w")

                state = e.get("state", "offline")
                if state == "break" and e.get("active_break"):
                    ab = e["active_break"]
                    detail = f"Break: {ab.get('category')} ({ab.get('elapsed_formatted', '0s')})"
                elif state == "busy" and e.get("active_tasks"):
                    detail = " | ".join(f"{t['id']}: {t['description']}" for t in e["active_tasks"])
                elif state == "available":
                    detail = "Available — ready to engage task"
                else:
                    detail = f"Offline ({e.get('shift_start', '')}-{e.get('shift_end', '')})" if e.get("shift_start") else "Offline"

                det_lbl = ctk.CTkLabel(
                    left,
                    text=detail,
                    font=ctk.CTkFont(size=11),
                    text_color="#cbd5e1",
                    wraplength=265,
                    justify="left",
                )
                det_lbl.pack(anchor="w")

                bg, fg = pill_colors.get(state, ("#334155", "#e2e8f0"))
                pill_lbl = ctk.CTkLabel(
                    row,
                    text=state.upper(),
                    corner_radius=10,
                    fg_color=bg,
                    text_color=fg,
                    font=ctk.CTkFont(size=10, weight="bold"),
                    padx=8,
                    pady=3,
                )
                pill_lbl.pack(side="right", padx=8)

                for w in (row, left, name_lbl, det_lbl, pill_lbl):
                    w.bind("<Button-1>", lambda _ev, eng=e: self._select_supervisor_engineer(eng))

        if self._selected_supervisor_eng:
            matched = next(
                (x for x in self.duty_status.get("all_engineers", []) if x.get("username") == self._selected_supervisor_eng),
                None,
            )
            if matched:
                self._render_supervisor_detail(matched)

    def _render_supervisor_detail(self, eng):
        if not self.sup_detail_frame.winfo_ismapped():
            self.sup_detail_frame.pack(fill="x", pady=(6, 0))
        self.sup_detail_title.configure(
            text=f"{eng['name']} — {eng.get('state_label', '')} ({eng.get('shift_name') or 'No Shift'})"
        )
        for w in self.sup_detail_body.winfo_children():
            w.destroy()

        eng_name_low = eng["name"].strip().lower()
        eng_user_low = eng["username"].strip().lower()
        eng_tasks = [
            t for t in self.all_tasks
            if str(t.get("owner", "")).strip().lower() in (eng_name_low, eng_user_low)
        ]
        active_t = [t for t in eng_tasks if t.get("status") == "In Progress"]
        done_t = [t for t in eng_tasks if t.get("status") == "Completed"]
        pend_t = [t for t in eng_tasks if t.get("status") == "Pending"]

        ctk.CTkLabel(
            self.sup_detail_body,
            text=f"Tasks Today -> Active: {len(active_t)} | Completed: {len(done_t)} | Pending: {len(pend_t)}",
            font=ctk.CTkFont(size=11, weight="bold"),
            text_color="#e2e8f0",
        ).pack(anchor="w", pady=(2, 4))

        for t in (active_t + pend_t + done_t[:6]):
            ctk.CTkLabel(
                self.sup_detail_body,
                text=f"[{t['status']}] {t['id']}: {t.get('description', '')} ({t.get('duration') or t.get('start_time', '')})",
                font=ctk.CTkFont(size=10),
                text_color="#cbd5e1",
                wraplength=390,
                justify="left",
            ).pack(anchor="w", pady=1)

        recent_b = [
            b for b in self.duty_status.get("recent_breaks_today", [])
            if b.get("username", "").lower() == eng_user_low
        ]
        ctk.CTkLabel(
            self.sup_detail_body,
            text=f"Breaks Today ({len(recent_b)} · {eng.get('today_breaks_formatted', '0s')}):",
            font=ctk.CTkFont(size=11, weight="bold"),
            text_color="#fb923c",
        ).pack(anchor="w", pady=(6, 2))
        if not recent_b:
            ctk.CTkLabel(self.sup_detail_body, text="No breaks logged today.", font=ctk.CTkFont(size=10), text_color="#94a3b8").pack(anchor="w")
        else:
            for b in recent_b[:8]:
                end_s = b.get("end_time") or "Active now"
                ctk.CTkLabel(
                    self.sup_detail_body,
                    text=f"• {b['category']}: {b['start_time']} -> {end_s} ({b.get('elapsed_formatted', '0s')})",
                    font=ctk.CTkFont(size=10),
                    text_color="#fed7aa",
                ).pack(anchor="w")

    def _render_breaks_tab(self):
        if not self.duty_status:
            return
        totals = self.duty_status.get("break_totals_today", {})
        self.break_grand_lbl.configure(
            text=f"{totals.get('total_count', 0)} breaks · {totals.get('total_minutes', 0)}m ({totals.get('total_hours', 0)}h)"
        )

        for w in self.break_cats_scroll.winfo_children():
            w.destroy()

        for c in self.duty_status.get("break_categories_today", []):
            box = ctk.CTkFrame(self.break_cats_scroll, corner_radius=8, fg_color="#0f172a")
            box.pack(fill="x", pady=3)
            ctk.CTkLabel(box, text=c["category"], font=ctk.CTkFont(size=12, weight="bold")).pack(
                side="left", padx=10, pady=8
            )
            act_txt = f" [{c['active_now_count']} now]" if c.get("active_now_count") else ""
            ctk.CTkLabel(
                box,
                text=f"{c['count']}x · {c['formatted']} ({c['total_minutes']}m / {c['total_hours']}h){act_txt}",
                font=ctk.CTkFont(size=11, weight="bold"),
                text_color="#fb923c" if c["count"] > 0 else "#64748b",
            ).pack(side="right", padx=10, pady=8)

        by_eng = self.duty_status.get("break_by_engineer_today", [])
        if by_eng:
            ctk.CTkLabel(
                self.break_cats_scroll,
                text="Engineer-Wise Break Totals Today",
                font=ctk.CTkFont(size=11, weight="bold"),
                text_color="#94a3b8",
            ).pack(anchor="w", padx=4, pady=(10, 4))
            for eb in by_eng:
                erow = ctk.CTkFrame(self.break_cats_scroll, corner_radius=8, fg_color="#0f172a")
                erow.pack(fill="x", pady=2)
                ctk.CTkLabel(erow, text=eb["engineer_name"], font=ctk.CTkFont(size=11, weight="bold")).pack(
                    side="left", padx=10, pady=6
                )
                ctk.CTkLabel(
                    erow,
                    text=f"{eb['total_count']}x · {eb['formatted']} ({eb['total_minutes']}m)",
                    font=ctk.CTkFont(size=11),
                    text_color="#cbd5e1",
                ).pack(side="right", padx=10, pady=6)

        recent = self.duty_status.get("recent_breaks_today", [])
        if recent:
            ctk.CTkLabel(
                self.break_cats_scroll,
                text="Recent Break Log (Today)",
                font=ctk.CTkFont(size=11, weight="bold"),
                text_color="#94a3b8",
            ).pack(anchor="w", padx=4, pady=(10, 4))
            for b in recent[:20]:
                lrow = ctk.CTkFrame(self.break_cats_scroll, corner_radius=6, fg_color="#0f172a")
                lrow.pack(fill="x", pady=2)
                st_str = b.get("start_time", "").split(" ")[-1]
                en_str = b.get("end_time", "").split(" ")[-1] if b.get("end_time") else "Active"
                ctk.CTkLabel(
                    lrow,
                    text=f"{b.get('engineer_name')} · {b.get('category')} ({st_str} -> {en_str}) · {b.get('elapsed_formatted')}",
                    font=ctk.CTkFont(size=10),
                    text_color="#fb923c" if b.get("status") == "Active" else "#cbd5e1",
                ).pack(anchor="w", padx=10, pady=5)


if __name__ == "__main__":
    app = NGNCDesktopApp()
    app.mainloop()
