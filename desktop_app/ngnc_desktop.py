import json
import os
import sys
import threading
import datetime
import tkinter as tk
from tkinter import messagebox
import requests
import customtkinter as ctk

ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")

APP_TITLE = "NGNC Dashboard - Engineer Desktop Console"
DEFAULT_LOCAL_URL = "http://127.0.0.1:5050"
DEFAULT_LIVE_URL = "http://203.76.96.218:9000"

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


CONFIG_PATH = os.path.join(get_app_dir(), "desktop_config.json")


def load_config():
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {"server_url": DEFAULT_LOCAL_URL, "username": ""}


def save_config(cfg):
    try:
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2)
    except Exception:
        pass


class ApiClient:
    def __init__(self, base_url=DEFAULT_LOCAL_URL):
        self.base_url = base_url.rstrip("/")
        self.session = requests.Session()

    def set_base_url(self, url):
        self.base_url = url.strip().rstrip("/")

    def _url(self, path):
        return f"{self.base_url}{path}"

    def login(self, username, password):
        try:
            r = self.session.post(
                self._url("/api/auth/login"),
                json={"username": username, "password": password},
                timeout=8,
            )
        except requests.exceptions.ConnectionError:
            raise RuntimeError(
                f"Cannot reach server at {self.baseUrl_display()}.\n"
                "Please start the local server (run start-local.bat) or select Live Server."
            )
        except requests.exceptions.Timeout:
            raise RuntimeError(f"Connection timed out reaching {self.baseUrl_display()}.")
        data = r.json()
        if not r.ok or not data.get("success"):
            raise RuntimeError(data.get("message") or f"Login failed ({r.status_code})")
        return data["user"]

    def baseUrl_display(self):
        return self.base_url or DEFAULT_LOCAL_URL

    def logout(self, username):
        try:
            self.session.post(self._url("/api/auth/logout"), json={"username": username}, timeout=4)
        except Exception:
            pass

    def heartbeat(self, username):
        r = self.session.post(
            self._url("/api/heartbeat"),
            json={"username": username},
            timeout=6,
        )
        return r.json()

    def get_duty_status(self, username):
        r = self.session.get(
            self._url("/api/duty-status"),
            params={"username": username},
            timeout=8,
        )
        r.raise_for_status()
        return r.json()

    def get_tasks(self):
        r = self.session.get(self._url("/api/tasks"), timeout=8)
        r.raise_for_status()
        return r.json()

    def create_task(self, description, owner, status="In Progress", pending_reason=""):
        payload = {"description": description, "owner": owner, "status": status}
        if pending_reason:
            payload["pending_reason"] = pending_reason
        r = self.session.post(self._url("/api/tasks"), json=payload, timeout=8)
        data = r.json()
        if not r.ok:
            raise RuntimeError(data.get("message") or "Failed to create task")
        return data

    def complete_task(self, task_id):
        r = self.session.put(
            self._url(f"/api/tasks/{task_id}"),
            json={"status": "Completed"},
            timeout=8,
        )
        data = r.json()
        if not r.ok:
            raise RuntimeError(data.get("message") or "Failed to complete task")
        return data

    def quick_finish(self, username, owner_name, task_id=None):
        payload = {"username": username, "owner": owner_name}
        if task_id:
            payload["task_id"] = task_id
        r = self.session.post(self._url("/api/tasks/quick-finish"), json=payload, timeout=8)
        return r.status_code, r.json()

    def start_break(self, username, engineer_name, category):
        r = self.session.post(
            self._url("/api/breaks/start"),
            json={
                "username": username,
                "engineer_name": engineer_name,
                "category": category,
                "source": "desktop",
            },
            timeout=8,
        )
        data = r.json()
        if not r.ok or not data.get("success"):
            raise RuntimeError(data.get("message") or "Failed to start break")
        return data

    def end_break_back(self, username):
        r = self.session.post(
            self._url("/api/breaks/back"),
            json={"username": username},
            timeout=8,
        )
        data = r.json()
        if not r.ok or not data.get("success"):
            raise RuntimeError(data.get("message") or "Failed to end break")
        return data


class NGNCDesktopApp(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title(APP_TITLE)
        self.geometry("1120x760")
        self.minsize(920, 650)

        self.cfg = load_config()
        self.api = ApiClient(self.cfg.get("server_url", DEFAULT_LOCAL_URL))
        self.current_user = None
        self.duty_status = None
        self.all_tasks = []
        self.active_break = None
        self._poll_job = None
        self._timer_job = None

        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self._build_login_ui()

    # ------------------------------------------------------------------
    # Async Helper & Toast
    # ------------------------------------------------------------------
    def run_async(self, fn, on_success=None, on_error=None):
        def worker():
            try:
                res = fn()
                if on_success:
                    self.after(0, lambda: on_success(res))
            except Exception as exc:
                err_msg = str(exc)
                if on_error:
                    self.after(0, lambda: on_error(err_msg))
                else:
                    self.after(0, lambda: self.set_toast(err_msg, is_error=True))

        threading.Thread(target=worker, daemon=True).start()

    def set_toast(self, msg, is_error=False):
        if hasattr(self, "toast_label") and self.toast_label.winfo_exists():
            color = "#f87171" if is_error else "#34d399"
            self.toast_label.configure(text=msg, text_color=color)

    # ------------------------------------------------------------------
    # Login Screen
    # ------------------------------------------------------------------
    def _clear_root(self):
        for w in self.winfo_children():
            w.destroy()

    def _build_login_ui(self):
        self._clear_root()
        outer = ctk.CTkFrame(self, fg_color="transparent")
        outer.pack(expand=True, fill="both")

        card = ctk.CTkFrame(outer, width=440, corner_radius=16, border_width=1, border_color="#334155")
        card.place(relx=0.5, rely=0.5, anchor="center")

        ctk.CTkLabel(card, text="NGNC Engineer Console", font=ctk.CTkFont(size=22, weight="bold")).pack(
            padx=32, pady=(28, 4)
        )
        ctk.CTkLabel(
            card,
            text="Quick Task Entry, Break Mode & Live Duty Status",
            font=ctk.CTkFont(size=12),
            text_color="#94a3b8",
        ).pack(padx=32, pady=(0, 18))

        ctk.CTkLabel(card, text="Server URL", anchor="w", font=ctk.CTkFont(size=12, weight="bold")).pack(
            fill="x", padx=32
        )
        self.server_entry = ctk.CTkEntry(card, width=360, height=36)
        self.server_entry.insert(0, self.cfg.get("server_url", DEFAULT_LOCAL_URL))
        self.server_entry.pack(padx=32, pady=(4, 6))

        preset_row = ctk.CTkFrame(card, fg_color="transparent")
        preset_row.pack(fill="x", padx=32, pady=(0, 12))
        ctk.CTkButton(
            preset_row,
            text="Local (127.0.0.1:5050)",
            height=26,
            font=ctk.CTkFont(size=11),
            fg_color="#1e293b",
            hover_color="#334155",
            command=lambda: self._set_server_entry(DEFAULT_LOCAL_URL),
        ).pack(side="left", expand=True, fill="x", padx=(0, 4))
        ctk.CTkButton(
            preset_row,
            text="Live (203.76.96.218:9000)",
            height=26,
            font=ctk.CTkFont(size=11),
            fg_color="#1e293b",
            hover_color="#334155",
            command=lambda: self._set_server_entry(DEFAULT_LIVE_URL),
        ).pack(side="left", expand=True, fill="x", padx=(4, 0))

        ctk.CTkLabel(card, text="Username", anchor="w", font=ctk.CTkFont(size=12, weight="bold")).pack(
            fill="x", padx=32
        )
        self.user_entry = ctk.CTkEntry(card, width=360, height=36, placeholder_text="e.g. ujjal")
        if self.cfg.get("username"):
            self.user_entry.insert(0, self.cfg["username"])
        self.user_entry.pack(padx=32, pady=(4, 10))

        ctk.CTkLabel(card, text="Password", anchor="w", font=ctk.CTkFont(size=12, weight="bold")).pack(
            fill="x", padx=32
        )
        self.pass_entry = ctk.CTkEntry(card, width=360, height=36, show="*", placeholder_text="Password")
        self.pass_entry.pack(padx=32, pady=(4, 14))
        self.pass_entry.bind("<Return>", lambda _e: self._handle_login())

        self.login_error_lbl = ctk.CTkLabel(
            card,
            text="",
            text_color="#f87171",
            font=ctk.CTkFont(size=12),
            wraplength=360,
            justify="center",
        )
        self.login_error_lbl.pack(padx=32, pady=(0, 6))

        self.btn_login = ctk.CTkButton(
            card,
            text="Sign In",
            width=360,
            height=40,
            font=ctk.CTkFont(size=14, weight="bold"),
            fg_color="#10b981",
            hover_color="#059669",
            command=self._handle_login,
        )
        self.btn_login.pack(padx=32, pady=(0, 26))

    def _set_server_entry(self, url):
        self.server_entry.delete(0, "end")
        self.server_entry.insert(0, url)

    def _handle_login(self):
        server_url = self.server_entry.get().strip() or DEFAULT_LOCAL_URL
        username = self.user_entry.get().strip()
        password = self.pass_entry.get()
        if not username or not password:
            self.login_error_lbl.configure(text="Enter username and password.")
            return
        self.api.set_base_url(server_url)
        self.btn_login.configure(state="disabled", text="Signing in...")
        self.login_error_lbl.configure(text="")

        def do_login():
            return self.api.login(username, password)

        def ok(user):
            self.current_user = user
            self.active_break = user.get("active_break")
            self.cfg = {"server_url": server_url, "username": username}
            save_config(self.cfg)
            self._build_main_ui()
            self._refresh_all()
            self._schedule_loops()

        def err(msg):
            self.btn_login.configure(state="normal", text="Sign In")
            self.login_error_lbl.configure(text=msg)

        self.run_async(do_login, ok, err)

    # ------------------------------------------------------------------
    # Main Console UI
    # ------------------------------------------------------------------
    def _build_main_ui(self):
        self._clear_root()

        # Top Header Bar
        header = ctk.CTkFrame(self, height=64, corner_radius=0, fg_color="#0f172a")
        header.pack(fill="x", side="top")

        left_h = ctk.CTkFrame(header, fg_color="transparent")
        left_h.pack(side="left", padx=18, pady=10)
        ctk.CTkLabel(
            left_h,
            text=f"{self.current_user['name']} ({self.current_user['username']})",
            font=ctk.CTkFont(size=17, weight="bold"),
        ).pack(anchor="w")
        self.toast_label = ctk.CTkLabel(
            left_h,
            text=f"Connected: {self.api.base_url}",
            font=ctk.CTkFont(size=11),
            text_color="#94a3b8",
        )
        self.toast_label.pack(anchor="w")

        right_h = ctk.CTkFrame(header, fg_color="transparent")
        right_h.pack(side="right", padx=18, pady=10)

        self.status_badge = ctk.CTkLabel(
            right_h,
            text="ONLINE (Available)",
            corner_radius=20,
            fg_color="#065f46",
            text_color="#6ee7b7",
            font=ctk.CTkFont(size=12, weight="bold"),
            padx=14,
            pady=6,
        )
        self.status_badge.pack(side="left", padx=(0, 10))

        ctk.CTkButton(
            right_h,
            text="Refresh",
            width=84,
            height=32,
            fg_color="#1e293b",
            hover_color="#334155",
            command=self._refresh_all,
        ).pack(side="left", padx=(0, 6))

        ctk.CTkButton(
            right_h,
            text="Logout",
            width=80,
            height=32,
            fg_color="#7f1d1d",
            hover_color="#991b1b",
            command=self._handle_logout,
        ).pack(side="left")

        # Tabs
        self.tabview = ctk.CTkTabview(self)
        self.tabview.pack(fill="both", expand=True, padx=14, pady=(8, 14))
        self.tab_quick = self.tabview.add("Quick Actions & Task Entry")
        self.tab_status = self.tabview.add("Overall Status & Break Dashboard")

        self._build_quick_tab()
        self._build_status_tab()

    def _build_quick_tab(self):
        # 1. Break Mode & Back Panel
        break_frame = ctk.CTkFrame(self.tab_quick, corner_radius=12, border_width=1, border_color="#334155")
        break_frame.pack(fill="x", padx=8, pady=(6, 10))

        b_head = ctk.CTkFrame(break_frame, fg_color="transparent")
        b_head.pack(fill="x", padx=14, pady=(10, 6))
        ctk.CTkLabel(
            b_head,
            text="Break Mode Controls (1-Tap)",
            font=ctk.CTkFont(size=14, weight="bold"),
        ).pack(side="left")

        self.break_timer_label = ctk.CTkLabel(
            b_head,
            text="Status: Online",
            font=ctk.CTkFont(size=13, weight="bold"),
            text_color="#34d399",
        )
        self.break_timer_label.pack(side="right")

        b_grid = ctk.CTkFrame(break_frame, fg_color="transparent")
        b_grid.pack(fill="x", padx=12, pady=(0, 12))

        self.break_buttons = {}
        for idx, (cat, color) in enumerate(BREAK_CATEGORIES):
            btn = ctk.CTkButton(
                b_grid,
                text=cat,
                height=38,
                font=ctk.CTkFont(size=12, weight="bold"),
                fg_color="#1e293b",
                border_width=1,
                border_color=color,
                hover_color=color,
                command=lambda c=cat: self._start_break(c),
            )
            btn.grid(row=0, column=idx, padx=4, pady=4, sticky="ew")
            b_grid.grid_columnconfigure(idx, weight=1)
            self.break_buttons[cat] = btn

        self.btn_back_online = ctk.CTkButton(
            b_grid,
            text="BACK (Go Online)",
            height=38,
            font=ctk.CTkFont(size=13, weight="bold"),
            fg_color="#10b981",
            hover_color="#059669",
            state="disabled",
            command=self._end_break_back,
        )
        self.btn_back_online.grid(row=0, column=len(BREAK_CATEGORIES), padx=4, pady=4, sticky="ew")
        b_grid.grid_columnconfigure(len(BREAK_CATEGORIES), weight=1)

        # 2. Easy Task Entry Panel
        task_frame = ctk.CTkFrame(self.tab_quick, corner_radius=12, border_width=1, border_color="#334155")
        task_frame.pack(fill="x", padx=8, pady=(0, 10))

        t_head = ctk.CTkFrame(task_frame, fg_color="transparent")
        t_head.pack(fill="x", padx=14, pady=(10, 6))
        ctk.CTkLabel(
            t_head,
            text="Easy Task Entry (Tap a Preset or Type Minimal Note)",
            font=ctk.CTkFont(size=14, weight="bold"),
        ).pack(side="left")

        self.auto_start_var = ctk.BooleanVar(value=True)
        ctk.CTkSwitch(
            t_head,
            text="1-Tap Instant Start",
            variable=self.auto_start_var,
            font=ctk.CTkFont(size=12, weight="bold"),
        ).pack(side="right")

        # Quick Prefix + Description Entry
        input_row = ctk.CTkFrame(task_frame, fg_color="transparent")
        input_row.pack(fill="x", padx=14, pady=(0, 8))

        self.ref_entry = ctk.CTkEntry(input_row, width=140, height=36, placeholder_text="Ticket / CR #")
        self.ref_entry.pack(side="left", padx=(0, 8))

        self.task_desc_entry = ctk.CTkEntry(
            input_row,
            height=36,
            placeholder_text="Optional details (or tap any preset button below)...",
        )
        self.task_desc_entry.pack(side="left", fill="x", expand=True)

        # Preset Buttons Grid (2 rows x 5 cols)
        preset_grid = ctk.CTkFrame(task_frame, fg_color="transparent")
        preset_grid.pack(fill="x", padx=12, pady=(0, 8))
        for i, (label, desc) in enumerate(DEFAULT_TASK_PRESETS):
            r, c = divmod(i, 5)
            btn = ctk.CTkButton(
                preset_grid,
                text=label,
                height=34,
                font=ctk.CTkFont(size=12, weight="bold"),
                fg_color="#0f172a",
                border_width=1,
                border_color="#38bdf8",
                hover_color="#0369a1",
                command=lambda d=desc: self._on_preset_click(d),
            )
            btn.grid(row=r, column=c, padx=4, pady=4, sticky="ew")
            preset_grid.grid_columnconfigure(c, weight=1)

        # Primary Task Action Buttons
        act_row = ctk.CTkFrame(task_frame, fg_color="transparent")
        act_row.pack(fill="x", padx=14, pady=(2, 12))

        ctk.CTkButton(
            act_row,
            text="Start Task",
            height=38,
            fg_color="#2563eb",
            hover_color="#1d4ed8",
            font=ctk.CTkFont(size=13, weight="bold"),
            command=lambda: self._create_task("In Progress"),
        ).pack(side="left", expand=True, fill="x", padx=(0, 6))

        ctk.CTkButton(
            act_row,
            text="Finish Active Task",
            height=38,
            fg_color="#10b981",
            hover_color="#059669",
            font=ctk.CTkFont(size=13, weight="bold"),
            command=self._quick_finish_active,
        ).pack(side="left", expand=True, fill="x", padx=6)

        ctk.CTkButton(
            act_row,
            text="Quick Complete",
            height=38,
            fg_color="#0891b2",
            hover_color="#0e7490",
            font=ctk.CTkFont(size=13, weight="bold"),
            command=lambda: self._create_task("Completed"),
        ).pack(side="left", expand=True, fill="x", padx=6)

        ctk.CTkButton(
            act_row,
            text="Mark Pending",
            height=38,
            fg_color="#ca8a04",
            hover_color="#a16207",
            font=ctk.CTkFont(size=13, weight="bold"),
            command=lambda: self._create_task("Pending"),
        ).pack(side="left", expand=True, fill="x", padx=(6, 0))

        # 3. My Active Tasks List
        my_frame = ctk.CTkFrame(self.tab_quick, corner_radius=12, border_width=1, border_color="#334155")
        my_frame.pack(fill="both", expand=True, padx=8, pady=(0, 4))

        ctk.CTkLabel(
            my_frame,
            text="My Active Tasks (In Progress)",
            font=ctk.CTkFont(size=14, weight="bold"),
        ).pack(anchor="w", padx=14, pady=(10, 4))

        self.my_tasks_scroll = ctk.CTkScrollableFrame(my_frame, fg_color="transparent")
        self.my_tasks_scroll.pack(fill="both", expand=True, padx=10, pady=(0, 10))

    def _build_status_tab(self):
        # KPI Cards Strip
        kpi_row = ctk.CTkFrame(self.tab_status, fg_color="transparent")
        kpi_row.pack(fill="x", padx=8, pady=(6, 10))

        self.kpi_labels = {}
        kpis = [
            ("on_duty_count", "On Duty Now", "#38bdf8"),
            ("available_count", "Available (Ready)", "#10b981"),
            ("busy_count", "Busy (In Task)", "#ef4444"),
            ("break_count", "Break Mode", "#fb923c"),
        ]
        for idx, (key, title, color) in enumerate(kpis):
            box = ctk.CTkFrame(kpi_row, corner_radius=10, border_width=1, border_color="#334155")
            box.grid(row=0, column=idx, padx=5, sticky="ew")
            kpi_row.grid_columnconfigure(idx, weight=1)
            ctk.CTkLabel(box, text=title, font=ctk.CTkFont(size=12, weight="bold"), text_color="#94a3b8").pack(
                anchor="w", padx=14, pady=(10, 2)
            )
            val_lbl = ctk.CTkLabel(box, text="0", font=ctk.CTkFont(size=26, weight="bold"), text_color=color)
            val_lbl.pack(anchor="w", padx=14, pady=(0, 10))
            self.kpi_labels[key] = val_lbl

        # Middle 2-Column Area: Engineers Status (Left) + Daily Break Categories (Right)
        mid = ctk.CTkFrame(self.tab_status, fg_color="transparent")
        mid.pack(fill="both", expand=True, padx=8, pady=(0, 6))
        mid.grid_columnconfigure(0, weight=3)
        mid.grid_columnconfigure(1, weight=2)
        mid.grid_rowconfigure(0, weight=1)

        left_panel = ctk.CTkFrame(mid, corner_radius=12, border_width=1, border_color="#334155")
        left_panel.grid(row=0, column=0, padx=(0, 6), sticky="nsew")
        self.eng_header_lbl = ctk.CTkLabel(
            left_panel,
            text="Engineers On Duty — Busy / Available / Break",
            font=ctk.CTkFont(size=14, weight="bold"),
        )
        self.eng_header_lbl.pack(anchor="w", padx=14, pady=(10, 6))
        self.duty_engineers_scroll = ctk.CTkScrollableFrame(left_panel, fg_color="transparent")
        self.duty_engineers_scroll.pack(fill="both", expand=True, padx=10, pady=(0, 10))

        right_panel = ctk.CTkFrame(mid, corner_radius=12, border_width=1, border_color="#334155")
        right_panel.grid(row=0, column=1, padx=(6, 0), sticky="nsew")

        r_head = ctk.CTkFrame(right_panel, fg_color="transparent")
        r_head.pack(fill="x", padx=14, pady=(10, 6))
        ctk.CTkLabel(
            r_head,
            text="Today's Break Totals (Category-Wise)",
            font=ctk.CTkFont(size=14, weight="bold"),
        ).pack(side="left")
        self.break_grand_lbl = ctk.CTkLabel(
            r_head,
            text="0 breaks · 0s",
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color="#fb923c",
        )
        self.break_grand_lbl.pack(side="right")

        self.break_cats_scroll = ctk.CTkScrollableFrame(right_panel, fg_color="transparent")
        self.break_cats_scroll.pack(fill="both", expand=True, padx=10, pady=(0, 10))

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------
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
            self.set_toast(f"Completed {t['id']} (Duration: {t.get('duration', '-')})")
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
                # Multiple active tasks: switch to Quick tab where user can click Finish on exact row
                self.set_toast("Multiple active tasks found — click Finish on the task row below.", is_error=True)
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
            self.set_toast(data.get("message", "You are now Online."))
            self._update_status_banner()
            self._refresh_all()

        self.run_async(do, ok)

    def _handle_logout(self):
        self._stop_loops()
        if self.current_user:
            uname = self.current_user["username"]
            threading.Thread(target=lambda: self.api.logout(uname), daemon=True).start()
        self.current_user = None
        self.active_break = None
        self._build_login_ui()

    def _on_close(self):
        self._stop_loops()
        if self.current_user and not self.active_break:
            self.api.logout(self.current_user["username"])
        self.destroy()

    # ------------------------------------------------------------------
    # Refresh & Live Timers
    # ------------------------------------------------------------------
    def _schedule_loops(self):
        self._stop_loops()
        self._poll_job = self.after(10000, self._poll_tick)
        self._timer_job = self.after(1000, self._timer_tick)

    def _stop_loops(self):
        if self._poll_job:
            try:
                self.after_cancel(self._poll_job)
            except Exception:
                pass
            self._poll_job = None
        if self._timer_job:
            try:
                self.after_cancel(self._timer_job)
            except Exception:
                pass
            self._timer_job = None

    def _poll_tick(self):
        if self.current_user:
            self._refresh_all()
            self._poll_job = self.after(10000, self._poll_tick)

    def _timer_tick(self):
        if self.current_user:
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
            return hb, duty, tasks

        def ok(res):
            hb, duty, tasks = res
            self.active_break = hb.get("active_break")
            self.duty_status = duty
            self.all_tasks = tasks
            self._render_all()

        self.run_async(do, ok)

    def _format_elapsed(self, start_str):
        if not start_str:
            return "00:00"
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
            try:
                dt = datetime.datetime.strptime(start_str, fmt)
                now = datetime.datetime.now()
                sec = max(0, int((now - dt).total_seconds()))
                h, rem = divmod(sec, 3600)
                m, s = divmod(rem, 60)
                return f"{h:02d}:{m:02d}:{s:02d}" if h > 0 else f"{m:02d}:{s:02d}"
            except ValueError:
                continue
        return "00:00"

    def _update_status_banner(self):
        if not self.current_user or not hasattr(self, "status_badge"):
            return
        owner_low = self.current_user["name"].strip().lower()
        my_active = [t for t in self.all_tasks if t.get("status") == "In Progress" and str(t.get("owner", "")).strip().lower() == owner_low]

        if self.active_break:
            cat = self.active_break.get("category", "Break")
            elapsed = self._format_elapsed(self.active_break.get("start_time"))
            self.status_badge.configure(
                text=f"BREAK MODE: {cat} ({elapsed})",
                fg_color="#9a3412",
                text_color="#fed7aa",
            )
            self.break_timer_label.configure(
                text=f"Break Mode: {cat} · {elapsed} — click BACK when finished",
                text_color="#fb923c",
            )
            self.btn_back_online.configure(state="normal")
            for c, btn in self.break_buttons.items():
                btn.configure(fg_color="#ea580c" if c == cat else "#1e293b")
        elif my_active:
            self.status_badge.configure(
                text=f"ONLINE (Busy: {len(my_active)} task)",
                fg_color="#1e3a8a",
                text_color="#93c5fd",
            )
            self.break_timer_label.configure(text="Status: Online (Busy in Task)", text_color="#60a5fa")
            self.btn_back_online.configure(state="disabled")
            for btn in self.break_buttons.values():
                btn.configure(fg_color="#1e293b")
        else:
            self.status_badge.configure(
                text="ONLINE (Available)",
                fg_color="#065f46",
                text_color="#6ee7b7",
            )
            self.break_timer_label.configure(text="Status: Online (Available)", text_color="#34d399")
            self.btn_back_online.configure(state="disabled")
            for btn in self.break_buttons.values():
                btn.configure(fg_color="#1e293b")

    def _render_all(self):
        self._update_status_banner()
        self._render_my_tasks()
        self._render_duty_dashboard()

    def _render_my_tasks(self):
        for w in self.my_tasks_scroll.winfo_children():
            w.destroy()
        owner_low = self.current_user["name"].strip().lower()
        my_active = [
            t for t in self.all_tasks
            if t.get("status") == "In Progress" and str(t.get("owner", "")).strip().lower() == owner_low
        ]
        if not my_active:
            ctk.CTkLabel(
                self.my_tasks_scroll,
                text="No running task. Tap any preset above to start immediately.",
                text_color="#94a3b8",
            ).pack(pady=14)
            return

        for t in my_active:
            row = ctk.CTkFrame(self.my_tasks_scroll, corner_radius=8, fg_color="#0f172a")
            row.pack(fill="x", pady=4)
            info = ctk.CTkFrame(row, fg_color="transparent")
            info.pack(side="left", fill="x", expand=True, padx=10, pady=8)
            ctk.CTkLabel(
                info,
                text=f"{t['id']}  ·  Started: {t.get('start_time', '')}",
                font=ctk.CTkFont(size=11, weight="bold"),
                text_color="#38bdf8",
            ).pack(anchor="w")
            ctk.CTkLabel(
                info,
                text=t.get("description", ""),
                font=ctk.CTkFont(size=12),
                wraplength=680,
                justify="left",
            ).pack(anchor="w")
            ctk.CTkButton(
                row,
                text="Finish",
                width=90,
                height=32,
                fg_color="#10b981",
                hover_color="#059669",
                font=ctk.CTkFont(size=12, weight="bold"),
                command=lambda tid=t["id"]: self._complete_task(tid),
            ).pack(side="right", padx=10, pady=8)

    def _render_duty_dashboard(self):
        if not self.duty_status:
            return
        summary = self.duty_status.get("summary", {})
        for k, lbl in self.kpi_labels.items():
            lbl.configure(text=str(summary.get(k, 0)))

        has_roster = self.duty_status.get("has_roster_today", False)
        date_str = self.duty_status.get("date", "")
        self.eng_header_lbl.configure(
            text=f"Engineers On Duty ({date_str}) — {'Roster Active' if has_roster else 'Active Online View'}"
        )

        for w in self.duty_engineers_scroll.winfo_children():
            w.destroy()
        engineers = self.duty_status.get("engineers", [])
        if not engineers:
            ctk.CTkLabel(self.duty_engineers_scroll, text="No engineers currently on duty.", text_color="#94a3b8").pack(
                pady=14
            )
        else:
            pill_colors = {
                "available": ("#065f46", "#6ee7b7"),
                "busy": ("#7f1d1d", "#fca5a5"),
                "break": ("#9a3412", "#fed7aa"),
                "offline": ("#713f12", "#fde047"),
            }
            for e in engineers:
                row = ctk.CTkFrame(self.duty_engineers_scroll, corner_radius=8, fg_color="#0f172a")
                row.pack(fill="x", pady=4)
                left = ctk.CTkFrame(row, fg_color="transparent")
                left.pack(side="left", fill="x", expand=True, padx=10, pady=8)

                shift_txt = f"  [{e['shift_code']} {e['shift_start']}-{e['shift_end']}]" if e.get("shift_code") else ""
                ctk.CTkLabel(
                    left,
                    text=f"{e['name']}{shift_txt}",
                    font=ctk.CTkFont(size=13, weight="bold"),
                ).pack(anchor="w")

                state = e.get("state", "offline")
                if state == "break" and e.get("active_break"):
                    ab = e["active_break"]
                    detail = f"Break Mode: {ab.get('category')} · {ab.get('elapsed_formatted', '0s')}"
                elif state == "busy" and e.get("active_tasks"):
                    detail = " | ".join(f"{t['id']}: {t['description']}" for t in e["active_tasks"])
                elif state == "available":
                    detail = "Online & available to engage any task"
                else:
                    detail = "Scheduled on shift (currently offline)"

                ctk.CTkLabel(
                    left,
                    text=detail,
                    font=ctk.CTkFont(size=11),
                    text_color="#cbd5e1",
                    wraplength=420,
                    justify="left",
                ).pack(anchor="w")

                bg, fg = pill_colors.get(state, ("#334155", "#e2e8f0"))
                ctk.CTkLabel(
                    row,
                    text=e.get("state_label", state.title()),
                    corner_radius=12,
                    fg_color=bg,
                    text_color=fg,
                    font=ctk.CTkFont(size=11, weight="bold"),
                    padx=10,
                    pady=4,
                ).pack(side="right", padx=10)

        # Category-Wise Break Totals
        totals = self.duty_status.get("break_totals_today", {})
        self.break_grand_lbl.configure(
            text=f"{totals.get('total_count', 0)} breaks · {totals.get('total_minutes', 0)}m ({totals.get('total_hours', 0)}h)"
        )

        for w in self.break_cats_scroll.winfo_children():
            w.destroy()

        for c in self.duty_status.get("break_categories_today", []):
            box = ctk.CTkFrame(self.break_cats_scroll, corner_radius=8, fg_color="#0f172a")
            box.pack(fill="x", pady=4)
            ctk.CTkLabel(
                box,
                text=c["category"],
                font=ctk.CTkFont(size=13, weight="bold"),
            ).pack(side="left", padx=12, pady=10)
            ctk.CTkLabel(
                box,
                text=f"{c['count']}x  ·  {c['formatted']} ({c['total_minutes']}m / {c['total_hours']}h)",
                font=ctk.CTkFont(size=12, weight="bold"),
                text_color="#fb923c" if c["count"] > 0 else "#64748b",
            ).pack(side="right", padx=12, pady=10)

        by_eng = self.duty_status.get("break_by_engineer_today", [])
        if by_eng:
            ctk.CTkLabel(
                self.break_cats_scroll,
                text="Engineer-Wise Today",
                font=ctk.CTkFont(size=12, weight="bold"),
                text_color="#94a3b8",
            ).pack(anchor="w", padx=4, pady=(10, 4))
            for eb in by_eng:
                erow = ctk.CTkFrame(self.break_cats_scroll, corner_radius=8, fg_color="#0f172a")
                erow.pack(fill="x", pady=3)
                ctk.CTkLabel(erow, text=eb["engineer_name"], font=ctk.CTkFont(size=12, weight="bold")).pack(
                    side="left", padx=12, pady=7
                )
                ctk.CTkLabel(
                    erow,
                    text=f"{eb['total_count']} breaks · {eb['formatted']} ({eb['total_minutes']}m)",
                    font=ctk.CTkFont(size=11),
                    text_color="#cbd5e1",
                ).pack(side="right", padx=12, pady=7)


if __name__ == "__main__":
    app = NGNCDesktopApp()
    app.mainloop()
