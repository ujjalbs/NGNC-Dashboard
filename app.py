import os
import sys
import json
import base64
import hmac
import hashlib
import secrets
import datetime

def get_local_now():
    # Bangladesh timezone is UTC+6
    tz_bd = datetime.timezone(datetime.timedelta(hours=6))
    return datetime.datetime.now(tz_bd)
import io
from flask import Flask, request, jsonify, send_from_directory, send_file, redirect, g

# Try importing CORS defensively
try:
    from flask_cors import CORS
    has_cors = True
except ImportError:
    has_cors = False

# Try importing openpyxl and handle automatic installation if missing
try:
    import openpyxl
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    from openpyxl.utils import get_column_letter
except ImportError:
    print("Installing openpyxl dependency...")
    import subprocess
    subprocess.check_call([sys.executable, "-m", "pip", "install", "openpyxl"])
    import openpyxl
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    from openpyxl.utils import get_column_letter

# Apply process-safe retry wrappers to openpyxl to support concurrent Gunicorn workers
try:
    import requests
except ImportError:
    print("Installing requests dependency...")
    import subprocess
    subprocess.check_call([sys.executable, "-m", "pip", "install", "requests"])
    import requests
import threading
import time
import zipfile
original_load_workbook = openpyxl.load_workbook
def load_workbook_with_retry(*args, **kwargs):
    for i in range(15): # retry up to 15 times (1.5 seconds total)
        try:
            return original_load_workbook(*args, **kwargs)
        except (PermissionError, zipfile.BadZipFile, KeyError, OSError):
            if i == 14:
                raise
            time.sleep(0.1)
openpyxl.load_workbook = load_workbook_with_retry

original_save_workbook = openpyxl.Workbook.save
def save_workbook_with_retry(self, *args, **kwargs):
    for i in range(15): # retry up to 15 times (1.5 seconds total)
        try:
            return original_save_workbook(self, *args, **kwargs)
        except (PermissionError, OSError):
            if i == 14:
                raise
            time.sleep(0.1)
openpyxl.Workbook.save = save_workbook_with_retry

app = Flask(__name__, static_folder="static", static_url_path="")
if has_cors:
    CORS(app)

# Register OLT Troubleshooting blueprint
try:
    from olt_backend.server import olt_bp
    app.register_blueprint(olt_bp, url_prefix='/api/olt')
    print("OLT Troubleshooting blueprint registered successfully.")
except Exception as e:
    print(f"Error registering OLT blueprint: {e}")

import database
import whatsapp_classifier
database.init_db()
database.migrate_excel_to_sqlite()

EXCEL_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tasks.xlsx")
MASTER_ADMIN_USER = "admin"
MASTER_ADMIN_PASS = os.environ.get("NGNC_ADMIN_PASS", "admin123")
ONLINE_USERS = {} # username (lower) -> last active datetime
ONLINE_TIMEOUT_SECONDS = 120 # User remains online as long as heartbeat received within 2 minutes
AUTH_TOKEN_TTL_SECONDS = 7 * 24 * 3600
_SECRET_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".ngnc_secret")
_CACHED_SECRET_KEY = None


def _get_secret_key():
    global _CACHED_SECRET_KEY
    if _CACHED_SECRET_KEY:
        return _CACHED_SECRET_KEY
    env_key = os.environ.get("NGNC_SECRET_KEY", "").strip()
    if env_key:
        _CACHED_SECRET_KEY = env_key.encode("utf-8")
        return _CACHED_SECRET_KEY
    if os.path.exists(_SECRET_FILE):
        try:
            with open(_SECRET_FILE, "r", encoding="utf-8") as f:
                val = f.read().strip()
                if val:
                    _CACHED_SECRET_KEY = val.encode("utf-8")
                    return _CACHED_SECRET_KEY
        except Exception:
            pass
    new_key = secrets.token_hex(32)
    try:
        with open(_SECRET_FILE, "w", encoding="utf-8") as f:
            f.write(new_key)
    except Exception:
        pass
    _CACHED_SECRET_KEY = new_key.encode("utf-8")
    return _CACHED_SECRET_KEY


# Ensure .ngnc_secret exists at import time so whatsapp-bridge shares the same key
_get_secret_key()


def _get_wa_bridge_secret():
    env_sec = os.environ.get("NGNC_WA_SECRET", "").strip()
    if env_sec:
        return env_sec
    return hashlib.sha256(_get_secret_key() + b":wa-bridge").hexdigest()[:32]


def _wa_bridge_base_url():
    return os.environ.get("NGNC_WA_BRIDGE_URL", "http://127.0.0.1:3050").rstrip("/")


def _wa_bridge_request(method, path, payload=None, params=None, timeout=8):
    url = f"{_wa_bridge_base_url()}{path}"
    headers = {"X-WA-Bridge-Secret": _get_wa_bridge_secret()}
    resp = requests.request(method, url, json=payload, params=params, headers=headers, timeout=timeout)
    return resp.status_code, resp.json()


def issue_auth_token(username, name, role):
    payload = {
        "u": str(username).strip().lower(),
        "name": str(name).strip(),
        "role": str(role).strip().lower(),
        "exp": int(time.time()) + AUTH_TOKEN_TTL_SECONDS,
    }
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    b64 = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    sig = hmac.new(_get_secret_key(), b64.encode("ascii"), hashlib.sha256).digest()
    sig_b64 = base64.urlsafe_b64encode(sig).decode("ascii").rstrip("=")
    return f"{b64}.{sig_b64}"


def verify_auth_token(token):
    if not token or "." not in token:
        return None
    try:
        b64, sig_b64 = token.strip().split(".", 1)
        expected_sig = hmac.new(_get_secret_key(), b64.encode("ascii"), hashlib.sha256).digest()
        expected_b64 = base64.urlsafe_b64encode(expected_sig).decode("ascii").rstrip("=")
        if not hmac.compare_digest(sig_b64, expected_b64):
            return None
        padded = b64 + "=" * (-len(b64) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
        if int(payload.get("exp", 0)) < int(time.time()):
            return None
        return payload
    except Exception:
        return None


def _extract_bearer_token():
    auth_hdr = request.headers.get("Authorization", "")
    if auth_hdr.lower().startswith("bearer "):
        return auth_hdr[7:].strip()
    if request.method == "GET":
        return (request.args.get("token") or "").strip()
    return ""


@app.before_request
def _api_auth_guard():
    if not request.path.startswith("/api/"):
        return None
    if request.method == "OPTIONS":
        return None
    if request.path in ("/api/auth/login", "/api/auth/logout", "/api/task-presets", "/api/app/version") or request.path.startswith("/api/app/download/"):
        return None
    if request.path.startswith("/api/whatsapp/internal/"):
        hdr = request.headers.get("X-WA-Bridge-Secret", "")
        if hdr and hmac.compare_digest(hdr, _get_wa_bridge_secret()):
            return None
        return jsonify({"error": "unauthorized", "message": "Invalid WhatsApp bridge secret."}), 401

    token = _extract_bearer_token()
    claims = verify_auth_token(token)
    if not claims:
        return jsonify({"error": "unauthorized", "message": "Authentication required. Please sign in."}), 401

    g.auth_user = claims
    is_admin = claims.get("role") == "admin" or claims.get("u") == MASTER_ADMIN_USER

    admin_only = (
        request.path.startswith("/api/admin/")
        or request.path == "/api/whatsapp/logout"
        or request.path == "/api/users/import"
        or request.path == "/api/tasks/import"
        or (request.path == "/api/users" and request.method == "POST")
        or (request.path.startswith("/api/users/") and request.method == "DELETE")
        or (request.path == "/api/tasks" and request.method == "DELETE")
        or request.path == "/api/roster/batch-update"
        or (request.path == "/api/shifts" and request.method == "POST")
        or (request.path == "/api/quicklinks" and request.method == "POST")
    )
    if admin_only and not is_admin:
        return jsonify({"error": "forbidden", "message": "Admin privileges required."}), 403
    return None

SHIFT_HOURS = {
    "M": {"start": "09:30", "end": "18:30", "name": "Morning Shift"},
    "EE": {"start": "11:00", "end": "20:00", "name": "Early Evening Shift"},
    "E": {"start": "14:00", "end": "22:00", "name": "Evening Shift"},
}

def format_datetime(dt_str):
    """Normalize datetime strings from browser inputs (YYYY-MM-DDTHH:MM) to YYYY-MM-DD HH:MM"""
    if not dt_str:
        return ""
    return dt_str.replace("T", " ")

def calculate_duration(start_str, end_str):
    if not start_str or not end_str:
        return ""
    try:
        start_str = format_datetime(start_str)
        end_str = format_datetime(end_str)
        
        formats = ["%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M", "%Y-%m-%d"]
        start_dt = None
        end_dt = None
        
        for fmt in formats:
            try:
                if not start_dt:
                    start_dt = datetime.datetime.strptime(start_str, fmt)
            except ValueError:
                pass
            try:
                if not end_dt:
                    end_dt = datetime.datetime.strptime(end_str, fmt)
            except ValueError:
                pass
                
        if start_dt and end_dt:
            diff = end_dt - start_dt
            total_seconds = int(diff.total_seconds())
            if total_seconds < 0:
                return "Invalid Range"
            
            days = diff.days
            hours, remainder = divmod(diff.seconds, 3600)
            minutes, _ = divmod(remainder, 60)
            
            parts = []
            if days > 0:
                parts.append(f"{days}d")
            if hours > 0:
                parts.append(f"{hours}h")
            if minutes > 0 or not parts:
                parts.append(f"{minutes}m")
            return " ".join(parts)
    except Exception as e:
        print(f"Error calculating duration: {e}")
    return ""

def init_excel():
    """Initializes Excel file with Tasks, Owners, Users, and Roster sheets if they do not exist"""
    headers_tasks = ["Task ID", "Description", "Owner", "Start Time", "End Time", "Duration", "Status", "Last Updated", "Pending Reason", "Escalation History", "Config Status", "MIS Status", "Assigned Time", "Assignment History"]
    headers_users = ["User ID", "Full Name", "Password", "Created At", "Reports Access"]
    headers_roster = ["Operator Name", "Date", "Shift Code", "Start Time", "End Time", "Shift Name"]
    headers_shifts = ["Shift Code", "Shift Name", "Start Time", "End Time"]
    headers_links = ["Portal Name", "URL"]
    
    # Common styles
    header_fill = PatternFill(start_color="107C41", end_color="107C41", fill_type="solid") # Excel green
    header_font = Font(name="Segoe UI", size=11, bold=True, color="FFFFFF")
    center_align = Alignment(horizontal="center", vertical="center")
    
    if not os.path.exists(EXCEL_FILE):
        wb = openpyxl.Workbook()
        
        # Sheet 1: Tasks
        ws_tasks = wb.active
        ws_tasks.title = "Tasks"
        ws_tasks.append(headers_tasks)
        for col_idx in range(1, len(headers_tasks) + 1):
            cell = ws_tasks.cell(row=1, column=col_idx)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = center_align
        
        # Sheet 2: Owners
        ws_owners = wb.create_sheet(title="Owners")
        ws_owners.append(["Owner Name"])
        ws_owners.cell(row=1, column=1).fill = header_fill
        ws_owners.cell(row=1, column=1).font = header_font
        ws_owners.cell(row=1, column=1).alignment = center_align
        ws_owners.column_dimensions['A'].width = 25
        
        # Add default owners
        default_owners = ["Minhaj Uddin", "System Administrator", "Operator A", "Operator B"]
        for owner in default_owners:
            ws_owners.append([owner])
            
        # Sheet 3: Users (Credentials)
        ws_users = wb.create_sheet(title="Users")
        ws_users.append(headers_users)
        for col_idx in range(1, len(headers_users) + 1):
            cell = ws_users.cell(row=1, column=col_idx)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = center_align
            
        # Add master admin default row
        now_str = get_local_now().strftime("%Y-%m-%d %H:%M")
        ws_users.append([MASTER_ADMIN_USER, "System Administrator", MASTER_ADMIN_PASS, now_str, "true"])
        
        # Autofit column widths for Users
        for col in ws_users.columns:
            max_len = max(len(str(cell.value or '')) for cell in col)
            col_letter = get_column_letter(col[0].column)
            ws_users.column_dimensions[col_letter].width = max(max_len + 3, 15)
        # Sheet 4: Roster
        ws_roster = wb.create_sheet(title="Roster")
        ws_roster.append(headers_roster)
        for col_idx in range(1, len(headers_roster) + 1):
            cell = ws_roster.cell(row=1, column=col_idx)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = center_align
        ws_roster.column_dimensions['A'].width = 25
        ws_roster.column_dimensions['B'].width = 15
        ws_roster.column_dimensions['C'].width = 12
        ws_roster.column_dimensions['D'].width = 12
        ws_roster.column_dimensions['E'].width = 12
        ws_roster.column_dimensions['F'].width = 20

        # Sheet 5: Shifts
        ws_shifts = wb.create_sheet(title="Shifts")
        ws_shifts.append(headers_shifts)
        for col_idx in range(1, len(headers_shifts) + 1):
            cell = ws_shifts.cell(row=1, column=col_idx)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = center_align
        ws_shifts.column_dimensions['A'].width = 12
        ws_shifts.column_dimensions['B'].width = 25
        ws_shifts.column_dimensions['C'].width = 15
        ws_shifts.column_dimensions['D'].width = 15
        
        # Default shift schedules
        default_shifts = [
            ["M", "Morning Shift", "09:30", "18:30"],
            ["EE", "Early Evening Shift", "11:00", "20:00"],
            ["E", "Evening Shift", "14:00", "22:00"],
            ["LE", "Late Evening Shift", "16:00", "00:00"]
        ]
        for ds in default_shifts:
            ws_shifts.append(ds)

        # Sheet 6: QuickLinks
        ws_links = wb.create_sheet(title="QuickLinks")
        ws_links.append(headers_links)
        for col_idx in range(1, len(headers_links) + 1):
            cell = ws_links.cell(row=1, column=col_idx)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = center_align
        ws_links.column_dimensions['A'].width = 25
        ws_links.column_dimensions['B'].width = 50
        ws_links.append(["IPAM", "http://phpipam.link3.net/index.php?page=login"])

        wb.save(EXCEL_FILE)
    else:
        # If excel exists, verify all sheets are present
        try:
            wb = openpyxl.load_workbook(EXCEL_FILE)
            dirty = False
            
            if "Owners" not in wb.sheetnames:
                ws_owners = wb.create_sheet(title="Owners")
                ws_owners.append(["Owner Name"])
                ws_owners.cell(row=1, column=1).fill = header_fill
                ws_owners.cell(row=1, column=1).font = header_font
                ws_owners.cell(row=1, column=1).alignment = center_align
                ws_owners.column_dimensions['A'].width = 25
                for owner in ["Minhaj Uddin", "System Administrator"]:
                    ws_owners.append([owner])
                dirty = True
                
            if "Users" not in wb.sheetnames:
                ws_users = wb.create_sheet(title="Users")
                ws_users.append(headers_users)
                for col_idx in range(1, len(headers_users) + 1):
                    cell = ws_users.cell(row=1, column=col_idx)
                    cell.fill = header_fill
                    cell.font = header_font
                    cell.alignment = center_align
                now_str = get_local_now().strftime("%Y-%m-%d %H:%M")
                ws_users.append([MASTER_ADMIN_USER, "System Administrator", MASTER_ADMIN_PASS, now_str])
                dirty = True
            if "Roster" not in wb.sheetnames:
                ws_roster = wb.create_sheet(title="Roster")
                ws_roster.append(headers_roster)
                for col_idx in range(1, len(headers_roster) + 1):
                    cell = ws_roster.cell(row=1, column=col_idx)
                    cell.fill = header_fill
                    cell.font = header_font
                    cell.alignment = center_align
                ws_roster.column_dimensions['A'].width = 25
                ws_roster.column_dimensions['B'].width = 15
                ws_roster.column_dimensions['C'].width = 12
                ws_roster.column_dimensions['D'].width = 12
                ws_roster.column_dimensions['E'].width = 12
                ws_roster.column_dimensions['F'].width = 20
                dirty = True

            if "Shifts" not in wb.sheetnames:
                ws_shifts = wb.create_sheet(title="Shifts")
                ws_shifts.append(headers_shifts)
                for col_idx in range(1, len(headers_shifts) + 1):
                    cell = ws_shifts.cell(row=1, column=col_idx)
                    cell.fill = header_fill
                    cell.font = header_font
                    cell.alignment = center_align
                ws_shifts.column_dimensions['A'].width = 12
                ws_shifts.column_dimensions['B'].width = 25
                ws_shifts.column_dimensions['C'].width = 15
                ws_shifts.column_dimensions['D'].width = 15
                default_shifts = [
                    ["M", "Morning Shift", "09:30", "18:30"],
                    ["EE", "Early Evening Shift", "11:00", "20:00"],
                    ["E", "Evening Shift", "14:00", "22:00"],
                    ["LE", "Late Evening Shift", "16:00", "00:00"]
                ]
                for ds in default_shifts:
                    ws_shifts.append(ds)
                dirty = True

            if "QuickLinks" not in wb.sheetnames:
                ws_links = wb.create_sheet(title="QuickLinks")
                ws_links.append(headers_links)
                for col_idx in range(1, len(headers_links) + 1):
                    cell = ws_links.cell(row=1, column=col_idx)
                    cell.fill = header_fill
                    cell.font = header_font
                    cell.alignment = center_align
                ws_links.column_dimensions['A'].width = 25
                ws_links.column_dimensions['B'].width = 50
                ws_links.append(["IPAM", "http://phpipam.link3.net/index.php?page=login"])
                dirty = True

            # Migration check for Reports Access column
            if "Users" in wb.sheetnames:
                ws_users = wb["Users"]
                headers = [str(cell.value or '').strip() for cell in ws_users[1]]
                if "Reports Access" not in headers:
                    ws_users.cell(row=1, column=5).value = "Reports Access"
                    ws_users.cell(row=1, column=5).fill = header_fill
                    ws_users.cell(row=1, column=5).font = header_font
                    ws_users.cell(row=1, column=5).alignment = center_align
                    for r in range(2, ws_users.max_row + 1):
                        username_val = str(ws_users.cell(row=r, column=1).value or '').strip().lower()
                        if username_val == MASTER_ADMIN_USER:
                            ws_users.cell(row=r, column=5).value = "true"
                        else:
                            ws_users.cell(row=r, column=5).value = "false"
                    dirty = True

            if dirty:
                wb.save(EXCEL_FILE)
            wb.close()
        except PermissionError as pe:
            raise pe
        except Exception as e:
            print(f"Error checking/adding subsheets: {e}")

# --- Automated Outlook/OneDrive Cloud Backup Scheduler Helpers ---
BACKUP_SETTINGS_FILE = "backup_settings.json"

def init_backup_settings():
    import json
    if not os.path.exists(BACKUP_SETTINGS_FILE):
        default = {
            "enabled": False,
            "interval_hours": 24,
            "type": "webhook",
            "target_url": "",
            "last_run": "",
            "last_status": "Never Run",
            "last_error": "",
            "github_enabled": False,
            "github_interval_hours": 1.0,
            "github_token": "",
            "github_last_tag": "db-v1.0.0",
            "github_last_run": "",
            "github_last_status": "Never Run",
            "github_last_error": ""
        }
        try:
            with open(BACKUP_SETTINGS_FILE, 'w') as f:
                json.dump(default, f, indent=4)
        except Exception as e:
            print("Error initializing backup settings file:", e)

def load_backup_settings():
    import json
    init_backup_settings()
    try:
        if os.path.exists(BACKUP_SETTINGS_FILE):
            with open(BACKUP_SETTINGS_FILE, 'r') as f:
                data = json.load(f)
                
                # Dynamic self-migration for new schema fields
                updated = False
                defaults = {
                    "github_enabled": False,
                    "github_interval_hours": 1.0,
                    "github_token": "",
                    "github_last_tag": "db-v1.0.0",
                    "github_last_run": "",
                    "github_last_status": "Never Run",
                    "github_last_error": ""
                }
                for k, v in defaults.items():
                    if k not in data:
                        data[k] = v
                        updated = True
                if updated:
                    save_backup_settings(data)
                return data
    except Exception as e:
        print("Error loading backup settings:", e)
    return {
        "enabled": False,
        "interval_hours": 24,
        "type": "webhook",
        "target_url": "",
        "last_run": "",
        "last_status": "Never Run",
        "last_error": "Read Error",
        "github_enabled": False,
        "github_interval_hours": 1.0,
        "github_token": "",
        "github_last_tag": "db-v1.0.0",
        "github_last_run": "",
        "github_last_status": "Never Run",
        "github_last_error": ""
    }

def save_backup_settings(settings):
    import json
    try:
        with open(BACKUP_SETTINGS_FILE, 'w') as f:
            json.dump(settings, f, indent=4)
        return True
    except Exception as e:
        print("Error saving backup settings:", e)
        return False

def trigger_backup_execution(settings=None):
    if not settings:
        settings = load_backup_settings()
        
    if not settings.get("enabled"):
        return False, "Backup is disabled."
        
    target_url = settings.get("target_url", "").strip()
    if not target_url:
        return False, "Cloud Sync destination URL is not configured."
        
    try:
        if not os.path.exists(EXCEL_FILE):
            return False, "Database tasks.xlsx file not found."
            
        with open(EXCEL_FILE, 'rb') as f:
            file_data = f.read()
            
        timestamp_str = get_local_now().strftime('%Y%m%d_%H%M%S')
        headers = {
            "Content-Type": "application/octet-stream",
            "Content-Disposition": f"attachment; filename=\"tasks_backup_{timestamp_str}.xlsx\""
        }
        
        res = requests.post(target_url, data=file_data, headers=headers, timeout=30)
        
        if res.status_code in [200, 201, 202]:
            settings["last_run"] = get_local_now().strftime("%Y-%m-%d %H:%M:%S")
            settings["last_status"] = "Success"
            settings["last_error"] = ""
            save_backup_settings(settings)
            return True, "Database backup uploaded successfully."
        else:
            err_msg = f"HTTP Error {res.status_code}: {res.text[:100]}"
            settings["last_status"] = "Failed"
            settings["last_error"] = err_msg
            save_backup_settings(settings)
            return False, err_msg
            
    except Exception as e:
        err_msg = str(e)
        settings["last_status"] = "Failed"
        settings["last_error"] = err_msg
        save_backup_settings(settings)
        return False, err_msg

def run_github_sync(settings=None):
    if not settings:
        settings = load_backup_settings()
        
    token = settings.get("github_token", "").strip()
    if not token:
        return False, "GitHub Personal Access Token is not configured."
        
    try:
        import subprocess
        # Determine target directory
        repo_dir = "/home/subrata/task-manager"
        if not os.path.exists(repo_dir):
            repo_dir = os.path.dirname(os.path.abspath(__file__))
            
        # Clean config lock file to prevent blockages
        lock_file = os.path.join(repo_dir, ".git", "config.lock")
        if os.path.exists(lock_file):
            try:
                os.remove(lock_file)
            except Exception:
                pass
            
        # 1. Initialize git if not present
        if not os.path.exists(os.path.join(repo_dir, ".git")):
            subprocess.run(["git", "init"], cwd=repo_dir, check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Task Manager Auto-Sync"], cwd=repo_dir, check=True)
            subprocess.run(["git", "config", "user.email", "backup@taskmanager.local"], cwd=repo_dir, check=True)
            
        # 2. Add database file
        subprocess.run(["git", "add", "tasks.xlsx"], cwd=repo_dir, check=True, capture_output=True)
        
        # Check if there are changes before committing
        status_res = subprocess.run(["git", "status", "--porcelain", "tasks.xlsx"], cwd=repo_dir, check=True, capture_output=True, text=True)
        if not status_res.stdout.strip():
            settings["github_last_run"] = get_local_now().strftime("%Y-%m-%d %H:%M:%S")
            settings["github_last_status"] = "Success"
            settings["github_last_error"] = ""
            save_backup_settings(settings)
            return True, "No database changes found. Git workspace is clean."
            
        # 3. Commit changes
        timestamp = get_local_now().strftime("%Y-%m-%d %H:%M:%S")
        subprocess.run(["git", "commit", "-m", f"Auto-backup database: {timestamp}"], cwd=repo_dir, check=True, capture_output=True)
        
        # 4. Parse existing version tags to determine next sequential database version tag
        tag_res = subprocess.run(["git", "tag", "-l", "db-v*"], cwd=repo_dir, check=True, capture_output=True, text=True)
        tags = [t.strip() for t in tag_res.stdout.split("\n") if t.strip()]
        
        next_tag = "db-v1.0.0"
        if tags:
            import re
            highest_patch = -1
            highest_minor = 0
            highest_major = 1
            for t in tags:
                m = re.match(r"db-v(\d+)\.(\d+)\.(\d+)", t)
                if m:
                    major, minor, patch = int(m.group(1)), int(m.group(2)), int(m.group(3))
                    if (major, minor, patch) > (highest_major, highest_minor, highest_patch):
                        highest_major = major
                        highest_minor = minor
                        highest_patch = patch
            if highest_patch != -1:
                next_tag = f"db-v{highest_major}.{highest_minor}.{highest_patch + 1}"
            else:
                next_tag = "db-v1.0.1"
        else:
            # Try fetching remote tags to be sure
            remote_url = f"https://{token}@github.com/minhajuddin89/NGNC-Dashboard.git"
            subprocess.run(["git", "fetch", remote_url, "--tags"], cwd=repo_dir, capture_output=True)
            tag_res = subprocess.run(["git", "tag", "-l", "db-v*"], cwd=repo_dir, check=True, capture_output=True, text=True)
            tags = [t.strip() for t in tag_res.stdout.split("\n") if t.strip()]
            if tags:
                import re
                highest_patch = -1
                highest_minor = 0
                highest_major = 1
                for t in tags:
                    m = re.match(r"db-v(\d+)\.(\d+)\.(\d+)", t)
                    if m:
                        major, minor, patch = int(m.group(1)), int(m.group(2)), int(m.group(3))
                        if (major, minor, patch) > (highest_major, highest_minor, highest_patch):
                            highest_major = major
                            highest_minor = minor
                            highest_patch = patch
                if highest_patch != -1:
                    next_tag = f"db-v{highest_major}.{highest_minor}.{highest_patch + 1}"
            
        # 5. Apply Git Tag
        subprocess.run(["git", "tag", next_tag], cwd=repo_dir, check=True, capture_output=True)
        
        # 6. Push branch & tag using authenticated HTTPS URL directly (avoids modifying config file origin)
        remote_url = f"https://{token}@github.com/minhajuddin89/NGNC-Dashboard.git"
        subprocess.run(["git", "push", "-f", remote_url, "HEAD:database-backups"], cwd=repo_dir, check=True, capture_output=True)
        subprocess.run(["git", "push", remote_url, next_tag], cwd=repo_dir, check=True, capture_output=True)
        
        # Reload fresh settings before saving status
        settings = load_backup_settings()
        settings["github_last_tag"] = next_tag
        settings["github_last_run"] = get_local_now().strftime("%Y-%m-%d %H:%M:%S")
        settings["github_last_status"] = "Success"
        settings["github_last_error"] = ""
        save_backup_settings(settings)
        
        return True, f"Successfully committed, tagged as {next_tag}, and pushed database to GitHub backups branch."
        
    except subprocess.CalledProcessError as cpe:
        err_msg = f"Git operation failed: {cpe.stderr.decode().strip() if cpe.stderr else str(cpe)}"
        settings = load_backup_settings()
        settings["github_last_status"] = "Failed"
        settings["github_last_error"] = err_msg
        save_backup_settings(settings)
        return False, err_msg
    except Exception as e:
        err_msg = str(e)
        settings = load_backup_settings()
        settings["github_last_status"] = "Failed"
        settings["github_last_error"] = err_msg
        save_backup_settings(settings)
        return False, err_msg


def backup_scheduler_loop():
    time.sleep(10)
    while True:
        try:
            settings = load_backup_settings()
            
            # 1. OneDrive/Outlook Webhook Sync Check
            if settings.get("enabled") and settings.get("target_url"):
                interval_hours = float(settings.get("interval_hours", 24))
                last_run_str = settings.get("last_run", "")
                
                should_run = False
                if not last_run_str:
                    should_run = True
                else:
                    try:
                        last_run_dt = datetime.datetime.strptime(last_run_str, "%Y-%m-%d %H:%M:%S")
                        elapsed_seconds = (get_local_now().replace(tzinfo=None) - last_run_dt).total_seconds()
                        if elapsed_seconds >= (interval_hours * 3600) - 10:
                            should_run = True
                    except Exception:
                        should_run = True
                        
                if should_run:
                    settings["last_run"] = get_local_now().strftime("%Y-%m-%d %H:%M:%S")
                    settings["last_status"] = "Running..."
                    save_backup_settings(settings)
                    trigger_backup_execution(settings)
            
            # 2. GitHub Version Sync Check
            settings = load_backup_settings()
            if settings.get("github_enabled") and settings.get("github_token"):
                git_interval_hours = float(settings.get("github_interval_hours", 1.0))
                last_git_run_str = settings.get("github_last_run", "")
                
                should_run_git = False
                if not last_git_run_str:
                    should_run_git = True
                else:
                    try:
                        last_git_dt = datetime.datetime.strptime(last_git_run_str, "%Y-%m-%d %H:%M:%S")
                        elapsed_git_seconds = (get_local_now().replace(tzinfo=None) - last_git_dt).total_seconds()
                        if elapsed_git_seconds >= (git_interval_hours * 3600) - 10:
                            should_run_git = True
                    except Exception:
                        should_run_git = True
                        
                if should_run_git:
                    settings["github_last_run"] = get_local_now().strftime("%Y-%m-%d %H:%M:%S")
                    settings["github_last_status"] = "Running..."
                    save_backup_settings(settings)
                    run_github_sync(settings)
            
            time.sleep(60)
        except Exception as e:
            print("Error in backup scheduler loop:", e)
            time.sleep(60)

# Start background scheduler thread
try:
    init_backup_settings()
    scheduler_thread = threading.Thread(target=backup_scheduler_loop, daemon=True)
    scheduler_thread.start()
    print("OneDrive Cloud Backup scheduler background thread started.")
except Exception as e:
    print("Error starting backup scheduler thread:", e)

# In-memory database cache delegate to high-speed SQLite database
DB_CACHE = {
    "mtime": 0,
    "tasks": [],
    "users": [],
    "roster": [],
    "shifts": {}
}

def load_all_data_cached():
    return (database.db_get_all_tasks(), database.db_get_users(),
            database.db_get_roster(), database.db_get_shifts())

def load_tasks_from_excel():
    return database.db_get_all_tasks()

def load_shifts_from_excel():
    return database.db_get_shifts()

def load_quick_links_from_excel():
    return database.db_get_quicklinks()

def save_tasks_to_excel(tasks):
    conn = database.get_db()
    with conn:
        for t in tasks:
            database.db_update_task(t)
    conn.close()
    database.schedule_excel_sync()

def load_owners_from_excel():
    return database.db_get_owners()

def add_owner_to_excel(name):
    return database.db_add_owner(name)

def load_users_from_excel():
    return database.db_get_users()

def load_roster_from_excel():
    return database.db_get_roster()

def add_user_to_excel(username, name, password):
    return database.db_add_user(username, name, password)

def delete_user_from_excel(username):
    return database.db_delete_user(username)

def update_user_password_in_excel(username, current_password, new_password, is_admin_override=False):
    return database.db_update_user_password(username, current_password, new_password, is_admin_override)

# --- Flask Routes ---

@app.route("/")
def serve_index():
    return send_from_directory("static", "index.html")

@app.route("/t-shoot")
@app.route("/troubleshoot")
@app.route("/tshoot-tools")
def serve_tshoot_hub():
    return send_from_directory("static/t-shoot", "index.html")

@app.route("/script-gen")
@app.route("/script-generator")
def serve_script_gen():
    return send_from_directory("static/script-gen", "index.html")

@app.route("/bgp")
@app.route("/bgp-generator")
def serve_bgp():
    return send_from_directory("static/bgp-peering", "index.html")

@app.route("/cisco-vpn")
@app.route("/vpn-generator")
def serve_cisco_vpn():
    return send_from_directory("static/cisco-vpn", "index.html")

@app.route("/eoip")
@app.route("/eoip-generator")
def serve_eoip():
    return send_from_directory("static/eoip-generator", "index.html")


@app.route("/customer-tracker")
@app.route("/customer-issue-tracker")
@app.route("/customer-timeline")
def redirect_customer_tracker():
    return redirect("/customer-tracker/")

@app.route("/customer-tracker/")
def serve_customer_tracker_index():
    return send_from_directory("static/customer-tracker", "index.html")

@app.route("/customer-tracker/<path:path>")
def serve_customer_tracker_assets(path):
    return send_from_directory("static/customer-tracker", path)

# --- Centralized Customer Tracker Shared Database ---
CUSTOMER_TRACKER_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "customer_tracker_data.json")
customer_tracker_lock = threading.Lock()

def read_customer_tracker_data():
    """Thread-safe read of shared customer tracker profiles and timelines"""
    if not os.path.exists(CUSTOMER_TRACKER_FILE):
        return []
    try:
        with customer_tracker_lock:
            with open(CUSTOMER_TRACKER_FILE, "r", encoding="utf-8") as f:
                content = f.read().strip()
                if not content:
                    return []
                return json.loads(content)
    except Exception as e:
        print(f"Error reading customer tracker data: {e}")
        return []

def write_customer_tracker_data(customers):
    """Thread-safe atomic write to avoid data corruption"""
    try:
        with customer_tracker_lock:
            tmp_file = CUSTOMER_TRACKER_FILE + ".tmp"
            with open(tmp_file, "w", encoding="utf-8") as f:
                json.dump(customers, f, ensure_ascii=False, indent=2)
            os.replace(tmp_file, CUSTOMER_TRACKER_FILE)
        return True
    except Exception as e:
        print(f"Error writing customer tracker data: {e}")
        return False

@app.route("/api/customer-tracker/data", methods=["GET"])
def get_customer_tracker_data():
    """Returns all shared customer profiles and timelines for any logged-in user"""
    customers = read_customer_tracker_data()
    return jsonify({
        "success": True,
        "customers": customers,
        "count": len(customers)
    })

@app.route("/api/customer-tracker/save", methods=["POST"])
def save_customer_tracker_data():
    """Persists updated customer profiles and timelines to central server storage"""
    try:
        payload = request.get_json(force=True, silent=True) or {}
        customers = payload.get("customers", [])
        if not isinstance(customers, list):
            return jsonify({"success": False, "error": "customers must be an array"}), 400
        
        success = write_customer_tracker_data(customers)
        if success:
            return jsonify({"success": True, "count": len(customers)})
        else:
            return jsonify({"success": False, "error": "Failed to write data"}), 500
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500

@app.route("/api/customer-tracker/sync", methods=["POST"])
def sync_customer_tracker_data():
    """
    Intelligently merges client's localStorage customers/updates with the central server database.
    Guarantees no user data is overwritten or lost when multiple users work concurrently.
    """
    try:
        payload = request.get_json(force=True, silent=True) or {}
        client_customers = payload.get("customers", [])
        if not isinstance(client_customers, list):
            return jsonify({"success": False, "error": "customers must be an array"}), 400

        server_customers = read_customer_tracker_data()
        server_map = {c.get("id"): c for c in server_customers if isinstance(c, dict) and c.get("id")}
        
        modified = False
        for cc in client_customers:
            if not isinstance(cc, dict) or not cc.get("id"):
                continue
            cid = cc["id"]
            if cid not in server_map:
                server_customers.append(cc)
                server_map[cid] = cc
                modified = True
            else:
                existing = server_map[cid]
                # Merge updates if client has updates not present in server
                existing_updates = existing.get("updates", [])
                existing_update_ids = {u.get("id") for u in existing_updates if isinstance(u, dict) and u.get("id")}
                for cu in cc.get("updates", []):
                    if isinstance(cu, dict) and cu.get("id") and cu["id"] not in existing_update_ids:
                        existing_updates.append(cu)
                        existing_update_ids.add(cu["id"])
                        modified = True

        if modified or not os.path.exists(CUSTOMER_TRACKER_FILE):
            write_customer_tracker_data(server_customers)

        return jsonify({
            "success": True,
            "customers": server_customers,
            "count": len(server_customers)
        })
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/<path:path>")
def serve_static(path):
    return send_from_directory("static", path)

# --- Authentication Endpoint ---
def _get_client_ip():
    fwd = request.headers.get("X-Forwarded-For", "").split(",")[0].strip()
    return fwd or (request.remote_addr or "unknown")


@app.route("/api/auth/login", methods=["POST"])
def login():
    try:
        data = request.json or {}
        username = data.get("username", "").strip()
        password = data.get("password", "")
        
        if not username or not password:
            return jsonify({"error": "invalid_input", "message": "Username and password are required."}), 400

        rate_key = f"{_get_client_ip()}:{username.lower()}"
        allowed, retry_after = database.db_check_login_rate_limit(rate_key)
        if not allowed:
            return jsonify({
                "error": "rate_limited",
                "message": f"Too many failed login attempts. Try again in {retry_after}s."
            }), 429
            
        # Hardcoded master check OR sheet lookup
        if username.lower() == MASTER_ADMIN_USER and hmac.compare_digest(str(password), str(MASTER_ADMIN_PASS)):
            database.db_clear_login_failures(rate_key)
            ONLINE_USERS[MASTER_ADMIN_USER] = get_local_now()
            token = issue_auth_token(MASTER_ADMIN_USER, "System Administrator", "admin")
            return jsonify({
                "success": True,
                "token": token,
                "user": {
                    "username": MASTER_ADMIN_USER,
                    "name": "System Administrator",
                    "role": "admin",
                    "reports_access": "true"
                }
            })
            
        # Lookup in Users sheet / SQLite
        users = load_users_from_excel()
        for u in users:
            if u["username"].lower() == username.lower() and database.verify_password(password, u["password"]):
                u_lower = u["username"].lower()
                database.db_clear_login_failures(rate_key)
                if not str(u["password"]).startswith("scrypt$"):
                    database.db_upgrade_user_password_hash(u_lower, password)
                ONLINE_USERS[u_lower] = get_local_now()
                # Determine role: username "admin" is always admin, others are user
                role = "admin" if u_lower == MASTER_ADMIN_USER else "user"
                active_break = database.db_get_user_active_break(u_lower)
                token = issue_auth_token(u["username"], u["name"], role)
                return jsonify({
                    "success": True,
                    "token": token,
                    "user": {
                        "username": u["username"],
                        "name": u["name"],
                        "role": role,
                        "reports_access": u.get("reports_access", "false"),
                        "break_mode": bool(active_break),
                        "active_break": active_break
                    }
                })

        database.db_record_login_failure(rate_key)
        return jsonify({"error": "unauthorized", "message": "Invalid username or password."}), 401
        
    except Exception as e:
        return jsonify({"error": "error", "message": str(e)}), 500


@app.route("/api/auth/verify", methods=["GET"])
def verify_session_token():
    return jsonify({"success": True, "user": g.auth_user}), 200


@app.route("/api/auth/logout", methods=["POST"])
def logout():
    try:
        token = _extract_bearer_token()
        claims = verify_auth_token(token) if token else None
        data = request.get_json(silent=True) or {}
        username = (claims.get("u") if claims else "") or data.get("username", "") or request.args.get("username", "")
        username = username.strip().lower()
        if username and username in ONLINE_USERS:
            ONLINE_USERS.pop(username, None)
        return jsonify({"success": True, "status": "logged_out"})
    except Exception as e:
        return jsonify({"error": "error", "message": str(e)}), 500

@app.route("/api/heartbeat", methods=["GET", "POST"])
def user_heartbeat():
    try:
        data = request.get_json(silent=True) or {}
        username = data.get("username", "") or request.args.get("username", "")
        username = username.strip().lower()
        if username:
            ONLINE_USERS[username] = get_local_now()
            active_break = database.db_get_user_active_break(username)
            return jsonify({
                "success": True,
                "username": username,
                "status": "break" if active_break else "online",
                "break_mode": bool(active_break),
                "active_break": active_break
            })
        return jsonify({"error": "invalid_input", "message": "Username is required."}), 400
    except Exception as e:
        return jsonify({"error": "error", "message": str(e)}), 500

@app.route("/api/auth/change-password", methods=["POST"])
def change_password():
    try:
        data = request.get_json(silent=True) or {}
        username = data.get("username", "").strip()
        current_password = data.get("current_password", "").strip()
        new_password = data.get("new_password", "").strip()
        
        if not username or not current_password or not new_password:
            return jsonify({"error": "invalid_input", "message": "All password fields are required."}), 400
            
        success, msg = update_user_password_in_excel(username, current_password, new_password, is_admin_override=False)
        if success:
            return jsonify({"success": True, "message": msg}), 200
        else:
            return jsonify({"error": "failed", "message": msg}), 400
    except PermissionError:
        return jsonify({"error": "excel_locked", "message": "Excel file is currently locked. Please try again."}), 423
    except Exception as e:
        return jsonify({"error": "error", "message": str(e)}), 500

@app.route("/api/admin/reset-password", methods=["POST"])
def admin_reset_password():
    try:
        data = request.get_json(silent=True) or {}
        admin_user = data.get("admin_username", "").strip().lower()
        target_username = data.get("username", "").strip()
        new_password = data.get("new_password", "").strip()
        
        if admin_user != MASTER_ADMIN_USER:
            return jsonify({"error": "forbidden", "message": "Admin privileges required."}), 403
            
        if not target_username or not new_password:
            return jsonify({"error": "invalid_input", "message": "Target username and new password are required."}), 400
            
        success, msg = update_user_password_in_excel(target_username, None, new_password, is_admin_override=True)
        if success:
            return jsonify({"success": True, "message": msg}), 200
        else:
            return jsonify({"error": "failed", "message": msg}), 400
    except PermissionError:
        return jsonify({"error": "excel_locked", "message": "Excel file is currently locked. Please try again."}), 423
    except Exception as e:
        return jsonify({"error": "error", "message": str(e)}), 500

# --- User Management Endpoints (Admin Only) ---
@app.route("/api/users", methods=["GET"])
def get_users():
    try:
        active_username = request.args.get("username", "").strip().lower()
        if active_username:
            ONLINE_USERS[active_username] = get_local_now()
            
        users = load_users_from_excel()
        # Strip passwords for response
        safe_users = []
        now = get_local_now()
        for u in users:
            u_name = u["username"].lower()
            is_online = u_name in ONLINE_USERS and (now - ONLINE_USERS[u_name]).total_seconds() < ONLINE_TIMEOUT_SECONDS
            
            safe_users.append({
                "username": u["username"],
                "name": u["name"],
                "created_at": u["created_at"],
                "role": "admin" if u_name == MASTER_ADMIN_USER else "user",
                "reports_access": u.get("reports_access", "false"),
                "is_online": is_online
            })
        return jsonify(safe_users)
    except Exception as e:
        return jsonify({"error": "error", "message": str(e)}), 500

@app.route("/api/users", methods=["POST"])
def create_user():
    try:
        data = request.json or {}
        username = data.get("username", "").strip()
        name = data.get("name", "").strip()
        password = data.get("password", "")
        
        if not username or not name or not password:
            return jsonify({"error": "invalid_input", "message": "All fields are required."}), 400
            
        success, msg = add_user_to_excel(username, name, password)
        if success:
            return jsonify({"success": True, "message": msg}), 201
        else:
            return jsonify({"error": "failed", "message": msg}), 400
    except PermissionError:
        return jsonify({"error": "excel_locked", "message": "Excel file is currently open. Please close 'tasks.xlsx' and try again."}), 423
    except Exception as e:
        return jsonify({"error": "error", "message": str(e)}), 500

@app.route("/api/users/<username>", methods=["DELETE"])
def delete_user(username):
    try:
        success, msg = delete_user_from_excel(username)
        if success:
            return jsonify({"success": True, "message": msg})
        else:
            return jsonify({"error": "failed", "message": msg}), 400
    except PermissionError:
        return jsonify({"error": "excel_locked", "message": "Excel file is currently open. Please close 'tasks.xlsx' and try again."}), 423
    except Exception as e:
        return jsonify({"error": "error", "message": str(e)}), 500

@app.route("/api/admin/toggle-reports-access", methods=["POST"])
def toggle_reports_access():
    try:
        data = request.json or {}
        username_to_toggle = data.get("username", "").strip().lower()
        new_status = data.get("reports_access", "false").strip().lower()
        
        if not username_to_toggle:
            return jsonify({"error": "invalid_input", "message": "Username is required."}), 400
            
        if username_to_toggle == MASTER_ADMIN_USER:
            return jsonify({"error": "forbidden", "message": "Cannot toggle reports access for System Administrator."}), 403
            
        success, msg = database.db_toggle_reports_access(username_to_toggle, new_status)
        if success:
            return jsonify({"success": True, "message": msg})
        return jsonify({"error": "not_found", "message": msg}), 404
    except Exception as e:
        return jsonify({"error": "error", "message": str(e)}), 500

@app.route("/api/admin/backup-settings", methods=["GET"])
def get_backup_settings():
    settings = load_backup_settings()
    return jsonify(settings)

@app.route("/api/admin/backup-settings", methods=["POST"])
def update_backup_settings():
    try:
        data = request.json or {}
        settings = load_backup_settings()
        
        # OneDrive configurations
        settings["enabled"] = bool(data.get("enabled", False))
        settings["interval_hours"] = float(data.get("interval_hours", 24))
        settings["target_url"] = str(data.get("target_url", "")).strip()
        
        # GitHub configurations
        settings["github_enabled"] = bool(data.get("github_enabled", False))
        settings["github_interval_hours"] = float(data.get("github_interval_hours", 1.0))
        settings["github_token"] = str(data.get("github_token", "")).strip()
        
        save_backup_settings(settings)
        return jsonify({"success": True, "message": "Backup settings saved successfully."})
    except Exception as e:
        return jsonify({"error": "error", "message": str(e)}), 500

@app.route("/api/admin/backup-settings/test", methods=["POST"])
def test_backup_sync():
    settings = load_backup_settings()
    original_enabled = settings.get("enabled", False)
    
    settings["enabled"] = True
    success, msg = trigger_backup_execution(settings)
    
    settings = load_backup_settings()
    settings["enabled"] = original_enabled
    save_backup_settings(settings)
    
    if success:
        return jsonify({"success": True, "message": msg})
    else:
        return jsonify({"error": "failed", "message": msg}), 400

@app.route("/api/admin/backup-settings/test-github", methods=["POST"])
def test_github_sync():
    settings = load_backup_settings()
    original_enabled = settings.get("github_enabled", False)
    
    settings["github_enabled"] = True
    success, msg = run_github_sync(settings)
    
    settings = load_backup_settings()
    settings["github_enabled"] = original_enabled
    save_backup_settings(settings)
    
    if success:
        return jsonify({"success": True, "message": msg})
    else:
        return jsonify({"error": "failed", "message": msg}), 400

@app.route("/api/tasks/import", methods=["POST"])
def import_tasks_db():
    try:
        if 'file' not in request.files:
            return jsonify({"error": "invalid_input", "message": "No file part in the request."}), 400
            
        file = request.files['file']
        if file.filename == '':
            return jsonify({"error": "invalid_input", "message": "No selected file."}), 400
            
        # Parse spreadsheet using openpyxl in-memory
        wb_upload = openpyxl.load_workbook(file, read_only=True)
        if "Tasks" not in wb_upload.sheetnames:
            wb_upload.close()
            return jsonify({"error": "invalid_sheet", "message": "Excel file must contain a 'Tasks' sheet."}), 400
            
        # Verify columns inside the uploaded Tasks sheet
        ws_upload = wb_upload["Tasks"]
        first_row = next(ws_upload.iter_rows(values_only=True))
        if "Task ID" not in [str(c or '').strip() for c in first_row]:
            wb_upload.close()
            return jsonify({"error": "invalid_columns", "message": "'Tasks' sheet must contain a 'Task ID' column."}), 400
        wb_upload.close()
        
        # 1. Create a timestamped backup of the current database before replacing Tasks sheet
        try:
            timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
            backup_dir = os.path.join(os.path.dirname(EXCEL_FILE), 'backups')
            os.makedirs(backup_dir, exist_ok=True)
            backup_path = os.path.join(backup_dir, f"tasks_before_import_{timestamp}.xlsx")
            import shutil
            shutil.copy2(EXCEL_FILE, backup_path)
            print(f"Backup created before import: {backup_path}")
        except Exception as e:
            print(f"Warning: failed to backup database before import: {e}")
            
        # 2. Open both workbooks to copy Tasks sheet
        wb_dest = openpyxl.load_workbook(EXCEL_FILE)
        wb_src = openpyxl.load_workbook(file, data_only=True)
        
        # Delete old Tasks sheet
        if "Tasks" in wb_dest.sheetnames:
            del wb_dest["Tasks"]
            
        # Create a new Tasks sheet in destination
        ws_dest = wb_dest.create_sheet(title="Tasks", index=0)
        ws_src = wb_src["Tasks"]
        
        # Style headers
        header_fill = PatternFill(start_color="107C41", end_color="107C41", fill_type="solid")
        header_font = Font(name="Segoe UI", size=11, bold=True, color="FFFFFF")
        center_align = Alignment(horizontal="center", vertical="center")
        
        # Copy rows
        row_count = 0
        for r_idx, row in enumerate(ws_src.iter_rows(values_only=True), start=1):
            if r_idx == 1:
                # header row
                ws_dest.append(row)
                for col_idx in range(1, len(row) + 1):
                    cell = ws_dest.cell(row=1, column=col_idx)
                    cell.fill = header_fill
                    cell.font = header_font
                    cell.alignment = center_align
            else:
                if not row[0]: # stop if Task ID is empty
                    continue
                ws_dest.append(row)
            row_count += 1
            
        # Autofit column widths
        for col in ws_dest.columns:
            max_len = max(len(str(cell.value or '')) for cell in col)
            col_letter = get_column_letter(col[0].column)
            ws_dest.column_dimensions[col_letter].width = max(max_len + 3, 15)
            
        wb_dest.save(EXCEL_FILE)
        wb_dest.close()
        wb_src.close()
        
        # Clear database cache to force reload
        DB_CACHE["mtime"] = 0
        DB_CACHE["tasks"] = []
        database.reload_tasks_from_excel_file(EXCEL_FILE)
        
        return jsonify({"success": True, "message": f"Successfully imported {row_count - 1} tasks into the database."})
        
    except Exception as e:
        print(f"Error importing tasks database: {e}")
        return jsonify({"error": "error", "message": str(e)}), 500

# --- Roster Import Endpoint ---
@app.route("/api/users/import", methods=["POST"])
def import_roster():
    import re
    try:
        SHIFT_HOURS = load_shifts_from_excel()
        if 'file' not in request.files:
            return jsonify({"error": "invalid_input", "message": "No file part in the request."}), 400
            
        file = request.files['file']
        if file.filename == '':
            return jsonify({"error": "invalid_input", "message": "No selected file."}), 400
            
        # Parse the uploaded file using openpyxl in-memory
        wb = openpyxl.load_workbook(file, data_only=True)
        ws = wb.active  # Use the active sheet
        
        # --- 1. Smart Target Month & Year Detection ---
        MONTH_MAP = {
            "january": 1, "jan": 1,
            "february": 2, "feb": 2,
            "march": 3, "mar": 3,
            "april": 4, "apr": 4,
            "may": 5,
            "june": 6, "jun": 6,
            "july": 7, "jul": 7,
            "august": 8, "aug": 8,
            "september": 9, "sep": 9, "sept": 9,
            "october": 10, "oct": 10,
            "november": 11, "nov": 11,
            "december": 12, "dec": 12
        }
        
        detected_month = None
        detected_year = None
        
        # Scan filename, sheet title, and top 5 rows for month & year keywords
        search_texts = [str(file.filename or ''), str(ws.title or '')]
        for r in range(1, min(6, ws.max_row + 1)):
            for c in range(1, min(20, ws.max_column + 1)):
                v = ws.cell(row=r, column=c).value
                if v is not None:
                    if isinstance(v, (datetime.datetime, datetime.date)):
                        detected_year = v.year
                        detected_month = v.month
                    elif isinstance(v, str):
                        search_texts.append(v)
                        
        combined_text = " ".join(search_texts).lower()
        
        if not detected_month:
            for m_name in sorted(MONTH_MAP.keys(), key=len, reverse=True):
                pattern = r'\b' + re.escape(m_name) + r'\b'
                if re.search(pattern, combined_text):
                    detected_month = MONTH_MAP[m_name]
                    break
                    
        if not detected_year:
            m_year = re.search(r'\b(202[4-9]|203[0-9])\b', combined_text)
            if m_year:
                detected_year = int(m_year.group(1))
            else:
                m_short = re.search(r"['\-_/](2[4-9])\b", combined_text)
                if m_short:
                    detected_year = 2000 + int(m_short.group(1))
                    
        # If month or year still not found, apply month-end upload heuristic
        now = get_local_now()
        if not detected_month or not detected_year:
            if now.day >= 20:
                # Month-end upload: targeting upcoming month
                if now.month == 12:
                    fb_month = 1
                    fb_year = now.year + 1
                else:
                    fb_month = now.month + 1
                    fb_year = now.year
            else:
                fb_month = now.month
                fb_year = now.year
                
            if not detected_month:
                detected_month = fb_month
            if not detected_year:
                detected_year = fb_year
                
        # --- 2. Dynamic Header Row & Date Columns Scanning ---
        priority_keywords = ["full name", "operator name", "employee name", "staff name", "name", "operator", "owner", "staff", "user", "engineer"]
        header_row_idx = 1
        name_col_idx = 1
        date_columns = []
        
        for r_idx in range(1, min(6, ws.max_row + 1)):
            temp_dates = []
            temp_name_col = -1
            
            for c_idx in range(1, ws.max_column + 1):
                val = ws.cell(row=r_idx, column=c_idx).value
                if val is None:
                    continue
                v_str = str(val).strip()
                
                # Check for employee name column header
                for kw in priority_keywords:
                    if kw in v_str.lower():
                        temp_name_col = c_idx
                        break
                        
                # Check for date or day number
                parsed_d = None
                if isinstance(val, (datetime.datetime, datetime.date)):
                    parsed_d = val.date()
                elif v_str.isdigit() and 1 <= int(v_str) <= 31:
                    try:
                        parsed_d = datetime.date(detected_year, detected_month, int(v_str))
                    except ValueError:
                        pass
                else:
                    for fmt in ["%Y-%m-%d", "%d-%b-%Y", "%d-%b", "%m/%d/%Y", "%d/%m/%Y", "%b-%d", "%d/%m", "%d-%m-%Y"]:
                        try:
                            p_dt = datetime.datetime.strptime(v_str, fmt)
                            y = detected_year if "%Y" not in fmt and "%y" not in fmt else p_dt.year
                            m = detected_month if "%m" not in fmt and "%b" not in fmt and "%B" not in fmt else p_dt.month
                            parsed_d = datetime.date(y, m, p_dt.day)
                            break
                        except ValueError:
                            pass
                            
                if parsed_d:
                    temp_dates.append((c_idx, parsed_d.strftime("%Y-%m-%d")))
                    
            # If row has 5 or more date columns, it is our header row
            if len(temp_dates) >= 5:
                header_row_idx = r_idx
                date_columns = temp_dates
                if temp_name_col != -1:
                    name_col_idx = temp_name_col
                break
                
        # Fallback if less than 5 date columns found
        if not date_columns:
            for c_idx in range(1, ws.max_column + 1):
                val = ws.cell(row=1, column=c_idx).value
                if val is None or c_idx == name_col_idx:
                    continue
                v_str = str(val).strip()
                parsed_d = None
                if isinstance(val, (datetime.datetime, datetime.date)):
                    parsed_d = val.date()
                elif v_str.isdigit() and 1 <= int(v_str) <= 31:
                    try:
                        parsed_d = datetime.date(detected_year, detected_month, int(v_str))
                    except ValueError:
                        pass
                if parsed_d:
                    date_columns.append((c_idx, parsed_d.strftime("%Y-%m-%d")))
                    
        # Load existing users to check for duplicates
        existing_users = load_users_from_excel()
        existing_usernames = {u["username"].lower() for u in existing_users}
        existing_names = {u["name"].lower() for u in existing_users}
        
        imported_users = []
        skipped_count = 0
        roster_entries_to_save = []
        
        # --- 3. Process Employee Rows & All Shift Codes (Including D/O & LEAVE) ---
        for row in range(header_row_idx + 1, ws.max_row + 1):
            cell_val = ws.cell(row=row, column=name_col_idx).value
            if cell_val is None:
                continue
                
            full_name = str(cell_val).strip()
            if not full_name:
                continue
                
            # Skip summary / total / legend / holiday notice rows
            if full_name.lower() in ["total", "count", "shift summary", "morning", "evening", "off", "remarks", "note", "legend", "summary", "holiday", "govt holiday", "public holiday"]:
                continue
                
            # User registration (only for genuine engineer names not already in users)
            clean_name = full_name.lower()
            clean_name = re.sub(r'[^a-z0-9\s.-]', '', clean_name)
            username = clean_name.replace(" ", ".")
            username = re.sub(r'\.+', '.', username)
            username = username.strip(".")
            
            if username:
                if full_name.lower() not in existing_names:
                    orig_username = username
                    counter = 1
                    while username in existing_usernames:
                        username = f"{orig_username}{counter}"
                        counter += 1
                    default_pass = username
                    success, msg = add_user_to_excel(username, full_name, default_pass)
                    if success:
                        imported_users.append({"username": username, "name": full_name})
                        existing_usernames.add(username)
                        existing_names.add(full_name.lower())
                else:
                    skipped_count += 1
                        
            # Shifts parsing: capture EVERY day for EVERY engineer
            for col_idx, date_str in date_columns:
                shift_val = ws.cell(row=row, column=col_idx).value
                val_str = str(shift_val).strip() if shift_val is not None else ""
                val_upper = val_str.upper()
                
                code = "D/O"
                start_time = ""
                end_time = ""
                shift_name = "Day off"
                
                if not val_str or val_upper in ["D/O", "DO", "D / O", "OFF", "DUTY OFF", "DAY OFF", "WEEKEND", "W/O", "OFFDAY", "OFF DAY"]:
                    code = "D/O"
                    shift_name = "Day off"
                elif val_upper in ["LEAVE", "L", "CASUAL LEAVE", "SICK LEAVE", "CL", "SL", "PL", "AL", "ANNUAL LEAVE", "EL"]:
                    code = "LEAVE"
                    shift_name = "Leave"
                elif "HOLIDAY" in val_upper or val_upper in ["H", "GOVT HOLIDAY", "PUBLIC HOLIDAY", "OFFICIAL HOLIDAY"]:
                    code = "HOLIDAY"
                    shift_name = "Holiday"
                    start_time = ""
                    end_time = ""
                elif val_upper in SHIFT_HOURS:
                    code = val_upper
                    s_info = SHIFT_HOURS[val_upper]
                    shift_name = s_info.get("name", "Duty Shift")
                    start_time = s_info.get("start", "")
                    end_time = s_info.get("end", "")
                else:
                    # Case-insensitive check in SHIFT_HOURS
                    matched_sc = None
                    for sc in SHIFT_HOURS:
                        if sc.upper() == val_upper:
                            matched_sc = sc
                            break
                    if matched_sc:
                        code = matched_sc
                        s_info = SHIFT_HOURS[matched_sc]
                        shift_name = s_info.get("name", "Duty Shift")
                        start_time = s_info.get("start", "")
                        end_time = s_info.get("end", "")
                    elif "LEAVE" in val_upper:
                        code = "LEAVE"
                        shift_name = "Leave"
                    elif "HOLIDAY" in val_upper or val_upper == "H":
                        code = "HOLIDAY"
                        shift_name = "Holiday"
                        start_time = ""
                        end_time = ""
                    elif "OFF" in val_upper or "DO" in val_upper:
                        code = "D/O"
                        shift_name = "Day off"
                    else:
                        code = val_upper
                        shift_name = f"Shift ({val_upper})"
                        
                roster_entries_to_save.append([
                    full_name,
                    date_str,
                    code,
                    start_time,
                    end_time,
                    shift_name
                ])
                
        # --- 4. Write Complete Roster (Including D/O, LEAVE & HOLIDAY) to Database ---
        if roster_entries_to_save:
            database.db_replace_roster(roster_entries_to_save)
            # Invalidate in-memory cache to force immediate reload across all clients
            DB_CACHE["mtime"] = 0
            DB_CACHE["roster"] = []
            
        wb.close()
        return jsonify({
            "success": True,
            "imported_count": len(imported_users),
            "skipped_count": skipped_count,
            "imported_users": imported_users,
            "imported_shifts_count": len(roster_entries_to_save),
            "month_detected": f"{detected_year}-{str(detected_month).zfill(2)}"
        }), 200
        
    except PermissionError:
        return jsonify({"error": "excel_locked", "message": "Excel file is currently open. Please close 'tasks.xlsx' and try again."}), 423
    except Exception as e:
        print(f"Error importing roster: {e}")
        return jsonify({"error": "error", "message": str(e)}), 500

# --- Tasks Endpoints ---
@app.route("/api/tasks", methods=["GET"])
def get_tasks():
    tasks = load_tasks_from_excel()
    today_str = get_local_now().strftime("%Y-%m-%d")
    
    filtered_tasks = []
    for t in tasks:
        status = t.get("status", "")
        if status == "Completed":
            end_time = t.get("end_time", "")
            if end_time and end_time.startswith(today_str):
                filtered_tasks.append(t)
            else:
                # Fallback to last_updated if end_time is not set
                lu = t.get("last_updated", "")
                if not end_time and lu and lu.startswith(today_str):
                    filtered_tasks.append(t)
        else:
            filtered_tasks.append(t)
            
    return jsonify(filtered_tasks)

@app.route("/api/tasks/implementations", methods=["GET"])
def get_implementations():
    try:
        tasks = load_tasks_from_excel()
        
        def extract_reference(description):
            if not description:
                return ""
            import re
            match = re.search(r'\b(CR|TKI|L3)\s*[-_]?\s*\d[a-z0-9-_]*', description, re.IGNORECASE)
            if match:
                return re.sub(r'\s+', '', match.group(0).upper())
            return ""
            
        impl_tasks = []
        for t in tasks:
            desc = t.get("description", "")
            ref = extract_reference(desc)
            if ref and (ref.startswith("CR") or ref.startswith("TKI")):
                t["category"] = "IMPLEMENTATION"
                t["reference"] = ref
                impl_tasks.append(t)
                
        return jsonify(impl_tasks)
    except Exception as e:
        return jsonify({"error": "error", "message": str(e)}), 500

@app.route("/api/roster", methods=["GET"])
def get_roster():
    try:
        roster = load_roster_from_excel()
        return jsonify(roster)
    except PermissionError:
        return jsonify({"error": "excel_locked", "message": "Excel file is currently open. Please close 'tasks.xlsx' and try again."}), 423
    except Exception as e:
        return jsonify({"error": "error", "message": str(e)}), 500

@app.route("/api/roster/batch-update", methods=["POST"])
def batch_update_roster():
    try:
        data = request.json or {}
        updates = data.get("updates", [])
        if not isinstance(updates, list):
            return jsonify({"error": "invalid_input", "message": "Updates list is required."}), 400
        database.db_batch_update_roster(updates)
        return jsonify({"success": True, "message": "Roster shifts saved successfully."})
    except Exception as e:
        print(f"Error saving roster updates: {e}")
        return jsonify({"error": "error", "message": str(e)}), 500

@app.route("/api/owners", methods=["GET"])
def get_owners():
    owners = load_owners_from_excel()
    return jsonify(owners)

@app.route("/api/owners", methods=["POST"])
def create_owner():
    try:
        data = request.json or {}
        name = data.get("name", "").strip()
        if not name:
            return jsonify({"error": "invalid", "message": "Owner name cannot be empty."}), 400
            
        added = add_owner_to_excel(name)
        return jsonify({"success": True, "added": added})
    except PermissionError:
        return jsonify({"error": "excel_locked", "message": "Excel file is currently open. Please close 'tasks.xlsx' and try again."}), 423
    except Exception as e:
        return jsonify({"error": "error", "message": str(e)}), 500

@app.route("/api/tasks", methods=["POST"])
def add_task():
    try:
        data = request.json or {}
        conn = database.get_db()
        cur = conn.cursor()
        cur.execute("SELECT id FROM tasks")
        ids = []
        for r in cur.fetchall():
            try:
                ids.append(int(r[0].split("-")[1]))
            except (IndexError, ValueError):
                pass
        conn.close()
        next_id_num = (max(ids) + 1) if ids else 1001
        
        task_id = f"TSK-{next_id_num}"
        now_str = get_local_now().strftime("%Y-%m-%d %H:%M")
        
        start_time = data.get("start_time", "")
        end_time = data.get("end_time", "")
        status = data.get("status", "Pending")
        
        if status == "In Progress" and not start_time:
            start_time = now_str
        elif status == "Completed":
            if not start_time:
                start_time = now_str
            if not end_time:
                end_time = now_str
                
        duration = calculate_duration(start_time, end_time)
        
        owner = data.get("owner", "").strip() or "Unassigned"
        assigned_time = ""
        assignment_history = ""
        if owner != "Unassigned":
            assigned_time = now_str
            assignment_history = f"[{now_str}] Task assigned to {owner}"
        
        if status == "Pending":
            pending_reason = data.get("pending_reason", "").strip()
            reason_str = f" (Reason: {pending_reason})" if pending_reason else ""
            if assignment_history:
                assignment_history += f"\n[{now_str}] Moved to Pending{reason_str}"
            else:
                assignment_history = f"[{now_str}] Moved to Pending{reason_str}"

        new_task = {
            "id": task_id,
            "description": data.get("description", "").strip(),
            "owner": owner,
            "start_time": start_time,
            "end_time": end_time,
            "duration": duration,
            "status": status,
            "last_updated": now_str,
            "pending_reason": data.get("pending_reason", "").strip(),
            "assigned_time": assigned_time,
            "assignment_history": assignment_history
        }
        
        database.db_insert_task(new_task)
        return jsonify(new_task), 201
    except Exception as e:
        return jsonify({"error": "error", "message": str(e)}), 500

@app.route("/api/tasks/export", methods=["GET"])
def export_tasks():
    try:
        start_date_str = request.args.get("start_date", "").strip()
        end_date_str = request.args.get("end_date", "").strip()

        tasks = load_tasks_from_excel()

        # Parse query dates
        start_date = None
        end_date = None
        if start_date_str:
            try:
                start_date = datetime.datetime.strptime(start_date_str, "%Y-%m-%d").date()
            except ValueError:
                return jsonify({"error": "invalid", "message": "Start date must be in YYYY-MM-DD format."}), 400
        if end_date_str:
            try:
                end_date = datetime.datetime.strptime(end_date_str, "%Y-%m-%d").date()
            except ValueError:
                return jsonify({"error": "invalid", "message": "End date must be in YYYY-MM-DD format."}), 400

        # Helper function to extract date from task dates
        def get_task_date(t):
            st = t.get("start_time", "")
            if st and st != "—":
                try:
                    return datetime.datetime.strptime(st.split(" ")[0], "%Y-%m-%d").date()
                except ValueError:
                    pass
            lu = t.get("last_updated", "")
            if lu and lu != "—":
                try:
                    return datetime.datetime.strptime(lu.split(" ")[0], "%Y-%m-%d").date()
                except ValueError:
                    pass
            return None

        # Helper function to extract reference dynamically
        def extract_reference(description):
            if not description:
                return ""
            import re
            match = re.search(r'\b(CR|TKI|L3)\s*[-_]?\s*\d[a-z0-9-_]*', description, re.IGNORECASE)
            if match:
                return re.sub(r'\s+', '', match.group(0).upper())
            return ""

        # Helper function to extract only the escalation recipient names
        def extract_escalated_to(escalation_history):
            if not escalation_history:
                return ""
            import re
            recipients = []
            for line in escalation_history.split('\n'):
                line = line.strip()
                if not line:
                    continue
                match = re.search(r'to\s+([a-zA-Z0-9_\-\.\s]+?)(?:\s+at|\s+on|\]|\:|\s*$|\s+because)', line, re.IGNORECASE)
                if match:
                    recipients.append(match.group(1).strip())
            return ", ".join(recipients) if recipients else ""

        filtered_tasks = []
        for t in tasks:
            if not start_date and not end_date:
                filtered_tasks.append(t)
                continue
            t_date = get_task_date(t)
            if not t_date:
                continue
            if start_date and t_date < start_date:
                continue
            if end_date and t_date > end_date:
                continue
            filtered_tasks.append(t)

        # Create a new workbook in memory
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Tasks"

        headers = [
            "Description", "Reference", "Category", "Forwarded By", "Owner", 
            "Start Time", "End Time", "Duration", "Status", "MIS Status", "Last Updated", 
            "Pending Reason", "Config Status", "Verified By"
        ]
        ws.append(headers)

        # Styles
        header_fill = PatternFill(start_color="107C41", end_color="107C41", fill_type="solid")
        header_font = Font(name="Segoe UI", size=11, bold=True, color="FFFFFF")
        center_align = Alignment(horizontal="center", vertical="center")
        thin_border = Border(
            left=Side(style='thin', color='D9D9D9'),
            right=Side(style='thin', color='D9D9D9'),
            top=Side(style='thin', color='D9D9D9'),
            bottom=Side(style='thin', color='D9D9D9')
        )
        data_font = Font(name="Segoe UI", size=10)

        # Style header
        for col_idx in range(1, len(headers) + 1):
            cell = ws.cell(row=1, column=col_idx)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = center_align

        # Populate data
        for idx, t in enumerate(filtered_tasks):
            row_idx = idx + 2
            
            # Resolve Reference and Forwarded By dynamically
            reference = extract_reference(t.get("description", ""))
            forwarded_by = t.get("forwarded_by", "")
            if not forwarded_by:
                desc = t.get("description", "")
                desc_lower = desc.lower()
                import re
                forwarded_list = []
                if re.search(r'\bncss\b', desc_lower):
                    forwarded_list.append("NCSS")
                if re.search(r'\bbnoc\b', desc_lower):
                    forwarded_list.append("BNOC")
                if re.search(r'\bsat\b', desc_lower):
                    forwarded_list.append("SAT")
                if re.search(r'\bsales\b', desc_lower):
                    forwarded_list.append("Sales")
                if re.search(r'\bnmc\b', desc_lower):
                    forwarded_list.append("NMC")
                if re.search(r'\bbackbone\b', desc_lower):
                    forwarded_list.append("Backbone")
                if re.search(r'\bini\b', desc_lower):
                    forwarded_list.append("INI")
                if re.search(r'\bngnc\b', desc_lower):
                    forwarded_list.append("NGNC")
                if re.search(r'\bsystem\s+team\b', desc_lower):
                    forwarded_list.append("System Team")
                if re.search(r'\bpower\s+team\b', desc_lower):
                    forwarded_list.append("Power Team")
                if re.search(r'\bproject\b', desc_lower):
                    forwarded_list.append("PROJECT")
                forwarded_by = ", ".join(forwarded_list) if forwarded_list else ""

            escalated_to = extract_escalated_to(t.get("escalation_history", ""))

            # Calculate Category dynamically
            category = "—"
            desc_lower = t.get("description", "").lower()
            if "meeting" in desc_lower:
                category = "MEETING"
            elif reference and (reference.startswith("TKI") or reference.startswith("CR")):
                category = "IMPLEMENTATION"
            elif "backbone" in desc_lower:
                category = "BACKBONE"
            elif "project" in desc_lower:
                category = "PROJECT"

            # Resolve verification values
            cfg_val = t.get("config_status", "")
            cfg_state = "Unverified"
            verified_by = "—"
            if cfg_val and cfg_val.strip() != "":
                cfg_state = "Verified"
                verified_by = cfg_val.replace("Verified by ", "")

            row_data = [
                t.get("description", ""),
                reference,
                category,
                forwarded_by,
                t.get("owner", ""),
                t.get("start_time", ""),
                t.get("end_time", ""),
                t.get("duration", ""),
                t.get("status", "Pending"),
                t.get("mis_status", "Not Closed"),
                t.get("last_updated", ""),
                t.get("pending_reason", ""),
                cfg_state,
                verified_by
            ]
            ws.append(row_data)

            # Style data row
            for col_idx in range(1, len(headers) + 1):
                cell = ws.cell(row=row_idx, column=col_idx)
                cell.font = data_font
                cell.border = thin_border
                
                # Center align appropriate columns (Ref, Cat, Forwarded, Owner, Times, Duration, Status, MIS Status, Updated, Config, Verified By)
                if col_idx in [2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 13, 14]:
                    cell.alignment = center_align
                else:
                    cell.alignment = Alignment(horizontal="left", vertical="center")

                # Color status column (column 9)
                if col_idx == 9:
                    status = t.get("status", "Pending")
                    if status == "Completed":
                        cell.fill = PatternFill(start_color="E2F0D9", end_color="E2F0D9", fill_type="solid")
                        cell.font = Font(name="Segoe UI", size=10, color="385723", bold=True)
                    elif status == "In Progress":
                        cell.fill = PatternFill(start_color="DDEBF7", end_color="DDEBF7", fill_type="solid")
                        cell.font = Font(name="Segoe UI", size=10, color="1F4E78", bold=True)
                    elif status == "Pending":
                        cell.fill = PatternFill(start_color="FFF2CC", end_color="FFF2CC", fill_type="solid")
                        cell.font = Font(name="Segoe UI", size=10, color="7F6000", bold=True)

        # Auto width
        for col in ws.columns:
            max_len = max(len(str(cell.value or '')) for cell in col)
            col_letter = get_column_letter(col[0].column)
            ws.column_dimensions[col_letter].width = max(max_len + 3, 12)

        # Save to buffer
        file_stream = io.BytesIO()
        wb.save(file_stream)
        file_stream.seek(0)
        wb.close()

        filename = f"tasks_report_{start_date_str}_to_{end_date_str}.xlsx" if (start_date_str and end_date_str) else "tasks_report_full.xlsx"
        return send_file(
            file_stream,
            mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            as_attachment=True,
            download_name=filename
        )

    except Exception as e:
        print(f"Error exporting tasks: {e}")
        return jsonify({"error": "error", "message": str(e)}), 500

@app.route("/api/tasks/<task_id>", methods=["PUT"])
def update_task(task_id):
    try:
        data = request.json or {}
        task = database.db_get_task_by_id(task_id)
        if not task:
            return jsonify({"error": "not_found", "message": "Task not found"}), 404
            
        now_str = get_local_now().strftime("%Y-%m-%d %H:%M")
        
        old_owner = task.get("owner", "Unassigned")
        old_status = task.get("status", "Pending")
        old_pending_reason = task.get("pending_reason", "")
        
        if "description" in data:
            task["description"] = data["description"].strip()
        if "owner" in data:
            task["owner"] = data["owner"].strip() or "Unassigned"
        if "pending_reason" in data:
            task["pending_reason"] = data["pending_reason"].strip()
        if "escalation_history" in data:
            task["escalation_history"] = data["escalation_history"].strip()
        if "config_status" in data:
            task["config_status"] = data["config_status"].strip()
        if "mis_status" in data:
            task["mis_status"] = data["mis_status"].strip() or "Not Closed"
            
        old_status = task["status"]
        new_status = data.get("status", old_status)

        if new_status != "Pending":
            task["pending_reason"] = ""
        
        start_time = data.get("start_time", task.get("start_time", ""))
        end_time = data.get("end_time", task.get("end_time", ""))
        
        if new_status != old_status:
            task["status"] = new_status
            if new_status == "In Progress":
                if not start_time:
                    start_time = now_str
                end_time = ""
            elif new_status == "Completed":
                if not start_time:
                    start_time = now_str
                if not end_time:
                    end_time = now_str
            elif new_status == "Pending":
                start_time = ""
                end_time = ""
        else:
            if start_time and new_status == "Pending":
                task["status"] = "In Progress"
            if end_time and new_status != "Completed":
                task["status"] = "Completed"
                
        task["start_time"] = start_time
        task["end_time"] = end_time
        task["duration"] = calculate_duration(start_time, end_time)
        # History Logging logic:
        history_logs = []
        new_owner = task.get("owner", "Unassigned")
        new_status = task.get("status", "Pending")
        new_pending_reason = task.get("pending_reason", "")

        if new_owner != old_owner:
            if new_owner != "Unassigned":
                task["assigned_time"] = now_str
                history_logs.append(f"[{now_str}] Task assigned to {new_owner}")
            else:
                task["assigned_time"] = ""
                history_logs.append(f"[{now_str}] Task unassigned")

        if new_status != old_status:
            if new_status == "Pending":
                reason_str = f" (Reason: {new_pending_reason})" if new_pending_reason else ""
                history_logs.append(f"[{now_str}] Moved to Pending{reason_str}")
            elif old_status == "Pending":
                history_logs.append(f"[{now_str}] Moved to {new_status} (Cleared pending status)")
            else:
                history_logs.append(f"[{now_str}] Moved to {new_status}")
        elif new_status == "Pending" and new_pending_reason != old_pending_reason:
            history_logs.append(f"[{now_str}] Pending reason updated to: {new_pending_reason}")

        if history_logs:
            old_history = task.get("assignment_history", "")
            log_str = "\n".join(history_logs)
            if old_history and old_history.strip() != "":
                task["assignment_history"] = old_history.strip() + "\n" + log_str
            else:
                task["assignment_history"] = log_str

        task["last_updated"] = now_str
        database.db_update_task(task)
        return jsonify(task)
        
    except Exception as e:
        return jsonify({"error": "error", "message": str(e)}), 500

@app.route("/api/tasks/<task_id>", methods=["DELETE"])
def delete_task(task_id):
    try:
        task = database.db_get_task_by_id(task_id)
        if not task:
            return jsonify({"error": "not_found", "message": "Task not found"}), 404
        database.db_delete_task(task_id)
        return jsonify({"success": True})
    except Exception as e:
        return jsonify({"error": "error", "message": str(e)}), 500

@app.route("/api/tasks", methods=["DELETE"])
def clear_all_tasks():
    try:
        database.db_clear_all_tasks()
        return jsonify({"success": True, "message": "All tasks cleared successfully."})
    except Exception as e:
        print(f"Error clearing all tasks: {e}")
        return jsonify({"error": "error", "message": str(e)}), 500

@app.route("/api/tasks/open", methods=["POST"])
def open_excel():
    try:
        init_excel()
        if sys.platform == "win32":
            os.startfile(EXCEL_FILE)
            return jsonify({"success": True, "path": EXCEL_FILE})
        else:
            return jsonify({"error": "unsupported_platform", "message": "Opening Excel is only supported directly on Windows."}), 400
    except Exception as e:
        return jsonify({"error": "error", "message": str(e)}), 500

@app.route("/api/shifts", methods=["GET"])
def get_shifts():
    try:
        shifts = load_shifts_from_excel()
        return jsonify(shifts)
    except Exception as e:
        return jsonify({"error": "error", "message": str(e)}), 500

@app.route("/api/shifts", methods=["POST"])
def save_shifts():
    try:
        data = request.json or {}
        database.db_save_shifts(data)
        return jsonify({"success": True, "message": "Shifts saved successfully."})
    except Exception as e:
        return jsonify({"error": "error", "message": str(e)}), 500

@app.route("/api/quicklinks", methods=["GET"])
def get_quick_links():
    try:
        links = load_quick_links_from_excel()
        return jsonify(links)
    except Exception as e:
        return jsonify({"error": "error", "message": str(e)}), 500

@app.route("/api/quicklinks", methods=["POST"])
def save_quick_links():
    try:
        data = request.json or {}
        links_list = data.get("links", [])
        database.db_save_quicklinks(links_list)
        return jsonify({"success": True, "message": "Quick links saved to Excel successfully."})
    except Exception as e:
        return jsonify({"error": "error", "message": str(e)}), 500

QUICK_TASK_PRESETS = [
    {"label": "Ticket Follow-up", "description": "Ticket follow-up and customer update"},
    {"label": "Link Down Check", "description": "Link down troubleshooting and RFO check"},
    {"label": "OLT / ONU T-Shoot", "description": "OLT / ONU optical & MAC troubleshooting"},
    {"label": "BGP / Routing", "description": "BGP peering / routing verification"},
    {"label": "Customer Support", "description": "Customer technical support & call handling"},
    {"label": "CR Implementation", "description": "CR / network configuration implementation"},
    {"label": "Core / Peering", "description": "Core / aggregation / peering health check"},
    {"label": "Monitoring", "description": "NOC real-time link & alarm monitoring"},
    {"label": "Meeting", "description": "Team / operational coordination meeting"},
    {"label": "Shift Handover", "description": "Shift handover & pending task review"},
]


def _normalize_eng_name(name):
    return " ".join(str(name or "").strip().lower().replace("sh", "s").split())


def _is_time_in_shift(now_dt, start_str, end_str):
    if not start_str or not end_str:
        return False
    try:
        s_parts = [int(x) for x in str(start_str).strip().split(":")[:2]]
        e_parts = [int(x) for x in str(end_str).strip().split(":")[:2]]
        if len(s_parts) < 2 or len(e_parts) < 2:
            return False
        cur_min = now_dt.hour * 60 + now_dt.minute
        s_min = s_parts[0] * 60 + s_parts[1]
        e_min = e_parts[0] * 60 + e_parts[1]
        if s_min <= e_min:
            return s_min <= cur_min <= e_min
        return cur_min >= s_min or cur_min <= e_min
    except Exception:
        return False


def compute_duty_status_payload(target_date=None):
    now_dt = get_local_now()
    date_str = (target_date or "").strip() or now_dt.strftime("%Y-%m-%d")

    users = database.db_get_users()
    roster = database.db_get_roster()
    shifts = database.db_get_shifts()
    tasks = database.db_get_filtered_dashboard_tasks()
    active_breaks = database.db_get_active_breaks()
    breaks_summary = database.db_get_breaks_summary(date_str)
    eng_break_map = {e["username"].lower(): e for e in breaks_summary.get("by_engineer", [])}

    today_roster = []
    for r in roster:
        r_date = str(r.get("date") or "").strip().split("T")[0].split(" ")[0]
        if r_date == date_str:
            today_roster.append(r)
    has_roster_today = len(today_roster) > 0

    non_admin_users = [
        u for u in users
        if u["username"].strip().lower() != MASTER_ADMIN_USER
        and u["name"].strip().lower() != "system administrator"
    ]

    # Map every engineer by normalized name / username
    roster_names_seen = {}
    for r in today_roster:
        owner = str(r.get("owner") or "").strip()
        if owner:
            roster_names_seen[owner.lower()] = owner

    user_by_key = {}
    for u in non_admin_users:
        user_by_key[u["username"].strip().lower()] = u
        user_by_key[u["name"].strip().lower()] = u

    # Build unified engineer records
    seen_usernames = set()
    engineers_raw = []

    def _find_roster_entry(display_name, username):
        n1 = _normalize_eng_name(display_name)
        n2 = _normalize_eng_name(username)
        for r in today_roster:
            ro = str(r.get("owner") or "").strip()
            rn = _normalize_eng_name(ro)
            if not rn:
                continue
            if rn == n1 or rn == n2 or (len(rn) >= 3 and (rn in n1 or n1 in rn)):
                return r
        return None

    def _find_active_tasks(display_name, username):
        d_low = display_name.strip().lower()
        u_low = username.strip().lower()
        matched = []
        for t in tasks:
            if t.get("status") != "In Progress":
                continue
            t_owner = str(t.get("owner") or "").strip().lower()
            if t_owner == d_low or t_owner == u_low:
                start_str = t.get("start_time") or ""
                elapsed_fmt = ""
                if start_str:
                    elapsed_fmt = calculate_duration(start_str, now_dt.strftime("%Y-%m-%d %H:%M"))
                matched.append({
                    "id": t.get("id"),
                    "description": t.get("description", ""),
                    "start_time": start_str,
                    "elapsed_formatted": elapsed_fmt or "0m",
                })
        return matched

    for u in non_admin_users:
        u_lower = u["username"].strip().lower()
        if u_lower in seen_usernames:
            continue
        seen_usernames.add(u_lower)
        display_name = u["name"].strip() or u["username"].strip()

        r_entry = _find_roster_entry(display_name, u_lower)
        shift_code = (r_entry.get("code") or "").strip().upper() if r_entry else ""
        shift_name = (r_entry.get("shift_name") or "").strip() if r_entry else ""
        shift_start = (r_entry.get("start_time") or "").strip() if r_entry else ""
        shift_end = (r_entry.get("end_time") or "").strip() if r_entry else ""
        if r_entry and (not shift_start or not shift_end) and shift_code in shifts:
            shift_start = shifts[shift_code].get("start", "")
            shift_end = shifts[shift_code].get("end", "")

        is_off = False
        if r_entry:
            sn_low = shift_name.lower()
            if shift_code in ("D/O", "DO", "LEAVE", "HOLIDAY", "OFF") or any(
                k in sn_low for k in ("day off", "duty off", "holiday", "leave")
            ):
                is_off = True

        on_roster_shift = bool(r_entry) and (not is_off) and _is_time_in_shift(now_dt, shift_start, shift_end)
        active_break = active_breaks.get(u_lower)
        is_heartbeat_online = (
            u_lower in ONLINE_USERS
            and (now_dt - ONLINE_USERS[u_lower]).total_seconds() < ONLINE_TIMEOUT_SECONDS
        )
        is_online = is_heartbeat_online or bool(active_break)
        active_tasks = _find_active_tasks(display_name, u_lower)
        is_busy = len(active_tasks) > 0

        if active_break:
            state = "break"
            state_label = f"Break Mode ({active_break['category']})"
        elif is_busy:
            state = "busy"
            state_label = "Busy"
        elif is_online:
            state = "available"
            state_label = "Online (Available)"
        else:
            state = "offline"
            state_label = "Offline"

        # Determine if this engineer is counted as "on duty now"
        if has_roster_today:
            is_on_duty_now = on_roster_shift or is_online or is_busy
        else:
            is_on_duty_now = is_online or is_busy

        b_stats = eng_break_map.get(u_lower, {})
        engineers_raw.append({
            "username": u["username"],
            "name": display_name,
            "shift_code": shift_code,
            "shift_name": shift_name,
            "shift_start": shift_start,
            "shift_end": shift_end,
            "on_roster_shift": on_roster_shift,
            "is_on_duty_now": is_on_duty_now,
            "is_online": is_online,
            "in_break": bool(active_break),
            "is_busy": is_busy,
            "state": state,
            "state_label": state_label,
            "active_break": active_break,
            "active_tasks": active_tasks,
            "today_breaks_count": b_stats.get("total_count", 0),
            "today_breaks_seconds": b_stats.get("total_seconds", 0),
            "today_breaks_minutes": b_stats.get("total_minutes", 0.0),
            "today_breaks_formatted": b_stats.get("formatted", "0s"),
        })

    # Include any roster-only engineers not in users table who are on shift today
    for r in today_roster:
        ro = str(r.get("owner") or "").strip()
        if not ro:
            continue
        r_low = ro.lower()
        if r_low in user_by_key:
            continue
        # Check fuzzy match against seen users
        matched_seen = any(
            _normalize_eng_name(e["name"]) == _normalize_eng_name(ro)
            for e in engineers_raw
        )
        if matched_seen:
            continue
        shift_code = (r.get("code") or "").strip().upper()
        shift_name = (r.get("shift_name") or "").strip()
        shift_start = (r.get("start_time") or "").strip()
        shift_end = (r.get("end_time") or "").strip()
        if (not shift_start or not shift_end) and shift_code in shifts:
            shift_start = shifts[shift_code].get("start", "")
            shift_end = shifts[shift_code].get("end", "")
        is_off = shift_code in ("D/O", "DO", "LEAVE", "HOLIDAY", "OFF") or any(
            k in shift_name.lower() for k in ("day off", "duty off", "holiday", "leave")
        )
        on_roster_shift = (not is_off) and _is_time_in_shift(now_dt, shift_start, shift_end)
        active_tasks = _find_active_tasks(ro, r_low)
        is_busy = len(active_tasks) > 0
        state = "busy" if is_busy else "offline"
        is_on_duty_now = on_roster_shift or is_busy
        engineers_raw.append({
            "username": r_low,
            "name": ro,
            "shift_code": shift_code,
            "shift_name": shift_name,
            "shift_start": shift_start,
            "shift_end": shift_end,
            "on_roster_shift": on_roster_shift,
            "is_on_duty_now": is_on_duty_now,
            "is_online": False,
            "in_break": False,
            "is_busy": is_busy,
            "state": state,
            "state_label": "Busy" if is_busy else "Offline",
            "active_break": None,
            "active_tasks": active_tasks,
            "today_breaks_count": 0,
            "today_breaks_seconds": 0,
            "today_breaks_minutes": 0.0,
            "today_breaks_formatted": "0s",
        })

    state_rank = {"available": 0, "busy": 1, "break": 2, "offline": 3}
    engineers_raw.sort(key=lambda e: (0 if e["is_on_duty_now"] else 1, state_rank.get(e["state"], 9), e["name"].lower()))

    on_duty_engineers = [e for e in engineers_raw if e["is_on_duty_now"]]
    available_count = sum(1 for e in on_duty_engineers if e["state"] == "available")
    busy_count = sum(1 for e in on_duty_engineers if e["state"] == "busy")
    break_count = sum(1 for e in on_duty_engineers if e["state"] == "break")
    offline_on_duty_count = sum(1 for e in on_duty_engineers if e["state"] == "offline")

    return {
        "server_time": now_dt.strftime("%Y-%m-%d %H:%M:%S"),
        "date": date_str,
        "has_roster_today": has_roster_today,
        "break_categories": database.BREAK_CATEGORIES,
        "quick_task_presets": QUICK_TASK_PRESETS,
        "summary": {
            "on_duty_count": len(on_duty_engineers),
            "available_count": available_count,
            "busy_count": busy_count,
            "break_count": break_count,
            "offline_on_duty_count": offline_on_duty_count,
        },
        "engineers": on_duty_engineers,
        "all_engineers": engineers_raw,
        "break_categories_today": breaks_summary["categories"],
        "break_totals_today": breaks_summary["totals"],
        "break_by_engineer_today": breaks_summary["by_engineer"],
        "recent_breaks_today": breaks_summary["recent_breaks"],
    }


@app.route("/api/task-presets", methods=["GET"])
def get_task_presets():
    return jsonify({
        "quick_task_presets": QUICK_TASK_PRESETS,
        "break_categories": database.BREAK_CATEGORIES,
    })


@app.route("/api/breaks/start", methods=["POST"])
def start_engineer_break():
    try:
        data = request.get_json(silent=True) or {}
        claims = getattr(g, "auth_user", None) or {}
        is_admin = claims.get("role") == "admin"
        username = str(data.get("username") or "").strip().lower() if is_admin else str(claims.get("u") or "").strip().lower()
        if not username:
            username = str(claims.get("u") or "").strip().lower()
        engineer_name = str(data.get("engineer_name") or "").strip() if is_admin else str(claims.get("name") or "").strip()
        category = str(data.get("category") or "Break").strip()
        note = str(data.get("note") or "").strip()
        source = str(data.get("source") or "app").strip()

        if not username:
            return jsonify({"error": "invalid_input", "message": "Username is required."}), 400

        if not engineer_name:
            if username == MASTER_ADMIN_USER:
                engineer_name = "System Administrator"
            else:
                users = database.db_get_users()
                matched = next((u for u in users if u["username"].lower() == username), None)
                engineer_name = matched["name"] if matched else username

        ONLINE_USERS[username] = get_local_now()
        created, closed_prev = database.db_start_break(username, engineer_name, category, note=note, source=source)
        return jsonify({
            "success": True,
            "status": "break",
            "break_mode": True,
            "active_break": created,
            "closed_previous": closed_prev,
            "message": f"{engineer_name} entered Break Mode ({created['category']})."
        }), 200
    except Exception as e:
        return jsonify({"error": "error", "message": str(e)}), 500


@app.route("/api/breaks/back", methods=["POST"])
def end_engineer_break():
    try:
        data = request.get_json(silent=True) or {}
        claims = getattr(g, "auth_user", None) or {}
        is_admin = claims.get("role") == "admin"
        username = str(data.get("username") or "").strip().lower() if is_admin else str(claims.get("u") or "").strip().lower()
        if not username:
            username = str(claims.get("u") or "").strip().lower()
        if not username:
            return jsonify({"error": "invalid_input", "message": "Username is required."}), 400

        ONLINE_USERS[username] = get_local_now()
        completed = database.db_end_break(username)
        return jsonify({
            "success": True,
            "status": "online",
            "break_mode": False,
            "completed_break": completed,
            "message": (
                f"Break ended ({completed['category']}, {completed['elapsed_formatted']}). You are now Online."
                if completed else "You are now Online."
            )
        }), 200
    except Exception as e:
        return jsonify({"error": "error", "message": str(e)}), 500


@app.route("/api/breaks/summary", methods=["GET"])
def get_breaks_summary_route():
    try:
        date_str = request.args.get("date", "").strip() or None
        return jsonify(database.db_get_breaks_summary(date_str)), 200
    except Exception as e:
        return jsonify({"error": "error", "message": str(e)}), 500


@app.route("/api/duty-status", methods=["GET"])
def get_duty_status_route():
    try:
        active_username = request.args.get("username", "").strip().lower()
        if active_username:
            ONLINE_USERS[active_username] = get_local_now()
        date_str = request.args.get("date", "").strip() or None
        return jsonify(compute_duty_status_payload(date_str)), 200
    except Exception as e:
        return jsonify({"error": "error", "message": str(e)}), 500


@app.route("/api/tasks/quick-finish", methods=["POST"])
def quick_finish_task():
    try:
        data = request.get_json(silent=True) or {}
        owner_name = str(data.get("owner") or data.get("owner_name") or "").strip()
        username = str(data.get("username") or "").strip()
        task_id = str(data.get("task_id") or "").strip()

        tasks = database.db_get_filtered_dashboard_tasks()
        if task_id:
            target = next((t for t in tasks if t.get("id") == task_id), None)
            if not target:
                return jsonify({"error": "not_found", "message": "Task not found."}), 404
        else:
            candidates = []
            o_low = owner_name.lower()
            u_low = username.lower()
            for t in tasks:
                if t.get("status") != "In Progress":
                    continue
                t_own = str(t.get("owner") or "").strip().lower()
                if (o_low and t_own == o_low) or (u_low and t_own == u_low):
                    candidates.append(t)

            if not candidates:
                return jsonify({"error": "not_found", "message": "No running In Progress task found."}), 404
            if len(candidates) > 1:
                return jsonify({
                    "error": "multiple_active",
                    "message": "Multiple active tasks found. Select a task to finish.",
                    "active_tasks": candidates
                }), 409
            target = candidates[0]

        now_str = get_local_now().strftime("%Y-%m-%d %H:%M")
        target["status"] = "Completed"
        if not target.get("start_time"):
            target["start_time"] = now_str
        target["end_time"] = now_str
        target["duration"] = calculate_duration(target["start_time"], target["end_time"])
        target["last_updated"] = now_str
        database.db_update_task(target)
        return jsonify({"success": True, "task": target}), 200
    except Exception as e:
        return jsonify({"error": "error", "message": str(e)}), 500


@app.route("/api/dashboard-state", methods=["GET"])
def get_dashboard_state():
    try:
        active_username = request.args.get("username", "").strip().lower()
        if active_username:
            ONLINE_USERS[active_username] = get_local_now()
            
        filtered_tasks = database.db_get_filtered_dashboard_tasks()
        users = database.db_get_users()
        active_breaks = database.db_get_active_breaks()
        safe_users = []
        now = get_local_now()
        for u in users:
            u_name = u["username"].lower()
            active_break = active_breaks.get(u_name)
            is_online = bool(active_break) or (u_name in ONLINE_USERS and (now - ONLINE_USERS[u_name]).total_seconds() < ONLINE_TIMEOUT_SECONDS)
            safe_users.append({
                "username": u["username"],
                "name": u["name"],
                "created_at": u.get("created_at", ""),
                "role": "admin" if u_name == MASTER_ADMIN_USER else "user",
                "reports_access": u.get("reports_access", "false"),
                "is_online": is_online,
                "in_break": bool(active_break),
                "break_category": active_break["category"] if active_break else "",
                "active_break": active_break
            })
            
        roster = database.db_get_roster()
        shifts = database.db_get_shifts()
        duty_status = compute_duty_status_payload()
        ncss_summary = database.db_get_ncss_summary()
        try:
            wa_summary = database.db_get_wa_stats()
            wa_outside_messages = database.db_get_wa_messages(
                domain="relevant",
                only_outside=True,
                hours=168,
                limit=100,
            )
        except Exception:
            wa_summary = {}
            wa_outside_messages = []

        return jsonify({
            "tasks": filtered_tasks,
            "users": safe_users,
            "roster": roster,
            "shifts": shifts,
            "duty_status": duty_status,
            "ncss_summary": ncss_summary,
            "wa_summary": wa_summary,
            "wa_outside_messages": wa_outside_messages,
        })
    except Exception as e:
        print(f"Error loading dashboard state: {e}")
        return jsonify({"error": "error", "message": str(e)}), 500

def format_vlan_ranges(vlan_list):
    """Convert [101, 102, 103, 105, 108, 109, 110] into '101-103, 105, 108-110'"""
    if not vlan_list:
        return ""
    sorted_vlans = sorted(list(set(vlan_list)))
    ranges = []
    start = sorted_vlans[0]
    end = sorted_vlans[0]
    
    for v in sorted_vlans[1:]:
        if v == end + 1:
            end = v
        else:
            if start == end:
                ranges.append(str(start))
            else:
                ranges.append(f"{start}-{end}")
            start = v
            end = v
    if start == end:
        ranges.append(str(start))
    else:
        ranges.append(f"{start}-{end}")
    return ", ".join(ranges)

@app.route("/vlan-search")
@app.route("/vlan-search/")
def serve_vlan_search():
    return send_from_directory(os.path.join(app.static_folder, "vlan-search"), "index.html")

@app.route("/t-shoot")
@app.route("/t-shoot/")
def serve_t_shoot():
    return send_from_directory(os.path.join(app.static_folder, "t-shoot"), "index.html")

@app.route("/api/vlan/search", methods=["POST"])
def api_vlan_search():
    try:
        data = request.json or {}
        host_ip = data.get("host_ip", "").strip()
        username = data.get("username", "").strip()
        password = data.get("password", "")
        port = int(data.get("port", 22))
        device_type = data.get("device_type", "huawei").strip().lower()
        vlan_min = int(data.get("vlan_min", 1))
        vlan_max = int(data.get("vlan_max", 4094))

        if not host_ip or not username or not password:
            return jsonify({"success": False, "message": "Host IP, Username, and Password are required."}), 400

        import paramiko
        import re
        import time

        client = paramiko.SSHClient()
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        
        try:
            client.connect(
                hostname=host_ip,
                port=port,
                username=username,
                password=password,
                timeout=12,
                allow_agent=False,
                look_for_keys=False
            )
        except Exception as conn_err:
            return jsonify({"success": False, "message": f"SSH Connection failed: {str(conn_err)}"}), 400

        channel = client.invoke_shell()
        time.sleep(0.5)

        # Device specific commands
        if device_type == "huawei":
            commands = [
                "screen-length 0 temporary",
                "dis current-configuration | in vlan-type dot1q",
                "undo screen-length temporary",
                "quit"
            ]
        elif device_type == "cisco":
            commands = [
                "terminal length 0",
                "sh running-config | in encapsulation dot1Q",
                "exit"
            ]
        elif device_type == "juniper":
            commands = [
                "set cli screen-length 0",
                "show configuration | match vlan-id",
                "exit"
            ]
        elif device_type == "mikrotik":
            commands = [
                "/interface vlan print terse",
                "quit"
            ]
        else: # default fallback
            commands = [
                "dis current-configuration | in vlan-type dot1q",
                "sh running-config | in encapsulation dot1Q",
                "quit"
            ]

        for cmd in commands:
            channel.send(cmd + "\n")
            time.sleep(0.8)

        output = ""
        while channel.recv_ready():
            chunk = channel.recv(65535).decode("utf-8", errors="ignore")
            output += chunk
            time.sleep(0.2)

        client.close()

        # Extract configured VLANs
        configured_vlans_set = set()
        matched_details = []

        lines = output.splitlines()
        for line in lines:
            line_str = line.strip()
            # Ignore echo of the search commands themselves
            if any(cmd.lower() in line_str.lower() for cmd in commands):
                continue
            
            # Find all numbers in the configuration line
            numbers = [int(n) for n in re.findall(r'\b\d+\b', line_str)]
            for num in numbers:
                if 1 <= num <= 4094:
                    configured_vlans_set.add(num)
                    matched_details.append({
                        "vlan_id": num,
                        "line": line_str
                    })

        sorted_configured = sorted(list(configured_vlans_set))
        
        # Calculate available free VLANs within requested range
        full_range_set = set(range(vlan_min, vlan_max + 1))
        available_set = full_range_set - configured_vlans_set
        sorted_available = sorted(list(available_set))

        return jsonify({
            "success": True,
            "device_type": device_type,
            "host_ip": host_ip,
            "vlan_min": vlan_min,
            "vlan_max": vlan_max,
            "total_configured": len(sorted_configured),
            "total_available": len(sorted_available),
            "configured_vlans": sorted_configured,
            "configured_details": matched_details,
            "available_vlans": sorted_available,
            "available_ranges": format_vlan_ranges(sorted_available),
            "configured_ranges": format_vlan_ranges(sorted_configured),
            "raw_output": output
        })

    except Exception as e:
        return jsonify({"success": False, "message": f"Server error processing VLAN search: {str(e)}"}), 500


# --- Project Work & Progress Tracking Endpoints ---

@app.route("/api/projects", methods=["GET"])
def get_projects():
    try:
        projects = database.db_get_all_projects()
        return jsonify(projects), 200
    except Exception as e:
        return jsonify({"error": "error", "message": str(e)}), 500

@app.route("/api/projects", methods=["POST"])
def create_project():
    try:
        data = request.json or {}
        name = (data.get("name") or "").strip()
        description = (data.get("description") or "").strip()
        assigned_to = (data.get("assigned_to") or "Unassigned").strip()
        created_by = (data.get("created_by") or "Admin").strip()
        target_date = (data.get("target_date") or "").strip()

        if not name:
            return jsonify({"error": "invalid_input", "message": "Project name is required."}), 400

        proj = database.db_create_project(name, description, assigned_to, created_by, target_date)
        return jsonify({"success": True, "project": proj}), 201
    except Exception as e:
        return jsonify({"error": "error", "message": str(e)}), 500

@app.route("/api/projects/<project_id>/update", methods=["POST"])
def add_project_progress_update(project_id):
    try:
        data = request.json or {}
        note = (data.get("note") or "").strip()
        progress = data.get("progress")
        status = data.get("status")
        updated_by = (data.get("updated_by") or "").strip()
        user_role = (data.get("role") or "").strip().lower()

        if not note:
            return jsonify({"error": "invalid_input", "message": "Progress update note cannot be empty."}), 400

        all_projs = database.db_get_all_projects()
        target_proj = next((p for p in all_projs if p.get("id") == project_id), None)
        if not target_proj:
            return jsonify({"error": "not_found", "message": "Project not found."}), 404

        u_lower = updated_by.lower()
        assigned_list = [x.strip().lower() for x in (target_proj.get("assigned_to") or "").split(",") if x.strip()]
        creator_lower = (target_proj.get("created_by") or "").strip().lower()
        is_admin = user_role == "admin" or u_lower in ["admin", "system administrator"]

        if not (is_admin or (u_lower and (u_lower in assigned_list or u_lower == creator_lower))):
            return jsonify({
                "error": "forbidden",
                "message": "Only the assigned user, the user who assigned this project, or Admin can update progress."
            }), 403

        proj = database.db_add_project_update(project_id, note, progress, status, updated_by)
        return jsonify({"success": True, "project": proj}), 200
    except Exception as e:
        return jsonify({"error": "error", "message": str(e)}), 500

@app.route("/api/projects/<project_id>/finish", methods=["POST"])
def finish_project_route(project_id):
    try:
        data = request.json or {}
        updated_by = (data.get("updated_by") or "").strip()
        user_role = (data.get("role") or "").strip().lower()
        note = (data.get("note") or "").strip()

        all_projs = database.db_get_all_projects()
        target_proj = next((p for p in all_projs if p.get("id") == project_id), None)
        if not target_proj:
            return jsonify({"error": "not_found", "message": "Project not found."}), 404

        u_lower = updated_by.lower()
        assigned_list = [x.strip().lower() for x in (target_proj.get("assigned_to") or "").split(",") if x.strip()]
        creator_lower = (target_proj.get("created_by") or "").strip().lower()
        is_admin = user_role == "admin" or u_lower in ["admin", "system administrator"]

        if not (is_admin or (u_lower and (u_lower in assigned_list or u_lower == creator_lower))):
            return jsonify({
                "error": "forbidden",
                "message": "Only the assigned user, the user who assigned this project, or Admin can finish this project."
            }), 403

        proj = database.db_finish_project(project_id, updated_by, note)
        return jsonify({"success": True, "project": proj}), 200
    except Exception as e:
        return jsonify({"error": "error", "message": str(e)}), 500

@app.route("/api/projects/<project_id>", methods=["PUT"])
def update_project_details(project_id):
    try:
        data = request.json or {}
        proj = database.db_update_project(
            project_id,
            name=data.get("name"),
            description=data.get("description"),
            assigned_to=data.get("assigned_to"),
            target_date=data.get("target_date"),
            status=data.get("status"),
            progress=data.get("progress"),
            updated_by=data.get("updated_by", "Admin")
        )
        if not proj:
            return jsonify({"error": "not_found", "message": "Project not found."}), 404
        return jsonify({"success": True, "project": proj}), 200
    except Exception as e:
        return jsonify({"error": "error", "message": str(e)}), 500

@app.route("/api/projects/<project_id>", methods=["DELETE"])
def delete_project_route(project_id):
    try:
        deleted = database.db_delete_project(project_id)
        if not deleted:
            return jsonify({"error": "not_found", "message": "Project not found."}), 404
        return jsonify({"success": True, "message": "Project deleted."}), 200
    except Exception as e:
        return jsonify({"error": "error", "message": str(e)}), 500


# --- NCSS Task Management Module Endpoints ---

@app.route("/api/ncss-tasks", methods=["GET"])
def get_ncss_tasks():
    try:
        tasks = database.db_get_all_ncss_tasks()
        return jsonify(tasks), 200
    except Exception as e:
        return jsonify({"error": "error", "message": str(e)}), 500

@app.route("/api/ncss-tasks", methods=["POST"])
def create_ncss_task():
    try:
        data = request.json or {}
        description = (data.get("description") or "").strip()
        if not description:
            return jsonify({"error": "invalid_input", "message": "Task description is required."}), 400
        category = (data.get("category") or "Other").strip()
        assigned_to = (data.get("assigned_to") or "Unassigned").strip()
        assigned_by = (data.get("assigned_by") or "").strip()
        status = (data.get("status") or "").strip() or None
        pending_reason = (data.get("pending_reason") or "").strip()

        task = database.db_create_ncss_task(
            description=description,
            category=category,
            assigned_to=assigned_to,
            assigned_by=assigned_by,
            status=status,
            pending_reason=pending_reason
        )
        return jsonify({"success": True, "task": task}), 201
    except Exception as e:
        return jsonify({"error": "error", "message": str(e)}), 500

@app.route("/api/ncss-tasks/<task_id>", methods=["PUT"])
def update_ncss_task(task_id):
    try:
        data = request.json or {}
        wants_unassign = (
            ("assigned_to" in data and str(data.get("assigned_to") or "").strip().lower() == "unassigned")
            or str(data.get("status") or "").strip() == "Unassigned"
        )
        if wants_unassign:
            claims = getattr(g, "auth_user", None) or {}
            is_admin = claims.get("role") == "admin" or claims.get("u") == MASTER_ADMIN_USER
            if not is_admin:
                return jsonify({"error": "forbidden", "message": "Only Admin can unassign a task."}), 403

        task = database.db_update_ncss_task(task_id, data)
        if not task:
            return jsonify({"error": "not_found", "message": "NCSS Task not found."}), 404
        return jsonify({"success": True, "task": task}), 200
    except Exception as e:
        return jsonify({"error": "error", "message": str(e)}), 500

@app.route("/api/ncss-tasks/<task_id>", methods=["DELETE"])
def delete_ncss_task(task_id):
    try:
        deleted = database.db_delete_ncss_task(task_id)
        if not deleted:
            return jsonify({"error": "not_found", "message": "NCSS Task not found."}), 404
        return jsonify({"success": True, "message": "NCSS Task deleted."}), 200
    except Exception as e:
        return jsonify({"error": "error", "message": str(e)}), 500

@app.route("/api/ncss-tasks/export", methods=["GET"])
def export_ncss_tasks():
    try:
        tasks = database.db_get_all_ncss_tasks()
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "NCSS_Tasks"
        headers = [
            "Task ID", "Category", "Description", "Assigned To", "Assigned By",
            "Assign Time", "Start Time", "End Time", "Duration",
            "Status", "Pending Reason", "Latest Update", "Assignment History", "Last Updated"
        ]
        ws.append(headers)
        header_fill = PatternFill(start_color="0F766E", end_color="0F766E", fill_type="solid")
        header_font = Font(name="Segoe UI", size=11, bold=True, color="FFFFFF")
        center_align = Alignment(horizontal="center", vertical="center")
        for col_idx in range(1, len(headers) + 1):
            c = ws.cell(row=1, column=col_idx)
            c.fill = header_fill
            c.font = header_font
            c.alignment = center_align
        for t in tasks:
            ws.append([
                t.get("id", ""),
                t.get("category", "Other"),
                t.get("description", ""),
                t.get("assigned_to", ""),
                t.get("assigned_by", ""),
                t.get("assigned_time", ""),
                t.get("start_time", ""),
                t.get("end_time", ""),
                t.get("duration", ""),
                t.get("status", ""),
                t.get("pending_reason", ""),
                t.get("latest_update", ""),
                t.get("assignment_history", ""),
                t.get("last_updated", "")
            ])
        widths = [14, 24, 42, 20, 20, 20, 20, 20, 14, 14, 28, 36, 48, 20]
        for idx, w in enumerate(widths, 1):
            ws.column_dimensions[openpyxl.utils.get_column_letter(idx)].width = w

        bio = io.BytesIO()
        wb.save(bio)
        bio.seek(0)
        fname = f"ncss_tasks_{get_local_now().strftime('%Y%m%d_%H%M')}.xlsx"
        return send_file(
            bio,
            as_attachment=True,
            download_name=fname,
            mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )
    except Exception as e:
        return jsonify({"error": "error", "message": str(e)}), 500


# ------------------------------------------------------------------
# WhatsApp Operations Module (NGNC Installation & Troubleshoot)
# ------------------------------------------------------------------
@app.route("/whatsapp")
def whatsapp_redirect():
    return redirect("/whatsapp/")


@app.route("/whatsapp/")
@app.route("/whatsapp/troubleshoot")
@app.route("/whatsapp/installation")
@app.route("/whatsapp/sat")
def whatsapp_index():
    resp = send_from_directory("static/whatsapp", "index.html")
    resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    resp.headers["Pragma"] = "no-cache"
    return resp


@app.route("/whatsapp/<path:path>")
def whatsapp_static(path):
    return send_from_directory("static/whatsapp", path)


@app.route("/api/whatsapp/internal/ingest", methods=["POST"])
def wa_internal_ingest():
    data = request.json or {}
    items = data.get("messages") or []
    inserted = database.db_ingest_wa_messages(items, whatsapp_classifier.classify_whatsapp_message)
    return jsonify({"ok": True, "inserted": inserted})


@app.route("/api/whatsapp/internal/events", methods=["POST"])
def wa_internal_events():
    data = request.json or {}
    events = data.get("events") or []
    res = database.db_process_wa_events(events)
    return jsonify({"ok": True, **res})


@app.route("/api/whatsapp/internal/groups", methods=["POST"])
def wa_internal_groups():
    data = request.json or {}
    groups = data.get("groups") or []
    count = database.db_upsert_wa_groups(groups)
    return jsonify({"ok": True, "groups_synced": count})


@app.route("/api/whatsapp/ingest", methods=["POST"])
def wa_authenticated_ingest():
    """Allows authenticated operator/admin or external WhatsApp Autopilot hook to push messages."""
    data = request.json or {}
    items = data.get("messages")
    if items is None and data.get("body"):
        items = [data]
    inserted = database.db_ingest_wa_messages(items or [], whatsapp_classifier.classify_whatsapp_message)
    return jsonify({"ok": True, "inserted": inserted})


@app.route("/api/whatsapp/status", methods=["GET"])
def wa_status():
    stats = database.db_get_wa_stats()
    bridge = {"status": "bridge_offline", "phone": None, "pushName": None, "qrAvailable": False, "lastError": None}
    try:
        code, data = _wa_bridge_request("GET", "/status", timeout=3)
        if code == 200 and isinstance(data, dict):
            bridge = {
                "status": data.get("status", "disconnected"),
                "phone": data.get("phone"),
                "pushName": data.get("pushName"),
                "qrAvailable": bool(data.get("qrAvailable")),
                "connectedAt": data.get("connectedAt"),
                "lastError": data.get("lastError"),
                "targetPhone": data.get("targetPhone"),
                "pairingCode": data.get("pairingCode"),
            }
    except Exception as exc:
        bridge["lastError"] = str(exc)
    return jsonify({"ok": True, "bridge": bridge, "stats": stats})


@app.route("/api/whatsapp/qr", methods=["GET"])
def wa_qr():
    try:
        code, data = _wa_bridge_request("GET", "/qr", timeout=4)
        return jsonify(data), code
    except Exception as exc:
        return jsonify({"ok": False, "status": "bridge_offline", "qr": None, "error": str(exc)}), 503


@app.route("/api/whatsapp/connect", methods=["POST"])
def wa_connect():
    payload = request.json or {}
    try:
        code, data = _wa_bridge_request("POST", "/connect", payload=payload, timeout=10)
        return jsonify(data), code
    except Exception as exc:
        return jsonify({"ok": False, "error": f"WhatsApp bridge unreachable: {exc}"}), 503


@app.route("/api/whatsapp/pairing-code", methods=["POST"])
def wa_pairing_code():
    data = request.json or {}
    phone = (data.get("phone") or "").strip()
    if not phone:
        return jsonify({"ok": False, "message": "Specific WhatsApp phone number is required (e.g. 01712345678)."}), 400
    try:
        code, resp = _wa_bridge_request("POST", "/pairing-code", payload={"phone": phone}, timeout=16)
        return jsonify(resp), code
    except Exception as exc:
        return jsonify({"ok": False, "error": f"WhatsApp bridge unreachable: {exc}"}), 503


@app.route("/api/whatsapp/disconnect", methods=["POST"])
def wa_disconnect():
    try:
        code, data = _wa_bridge_request("POST", "/disconnect", timeout=8)
        return jsonify(data), code
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 503


@app.route("/api/whatsapp/logout", methods=["POST"])
def wa_logout():
    try:
        code, data = _wa_bridge_request("POST", "/logout", timeout=10)
        return jsonify(data), code
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 503


@app.route("/api/whatsapp/groups", methods=["GET"])
def wa_groups():
    refresh = request.args.get("refresh", "0") == "1"
    bridge_err = None
    try:
        code, data = _wa_bridge_request("GET", "/groups", params={"refresh": "1" if refresh else "0"}, timeout=12)
        if code == 200 and data.get("groups"):
            database.db_upsert_wa_groups(data["groups"])
        elif not data.get("ok"):
            bridge_err = data.get("error")
    except Exception as exc:
        bridge_err = str(exc)
    groups = database.db_get_wa_groups()
    return jsonify({"ok": True, "groups": groups, "bridge_error": bridge_err})


@app.route("/api/whatsapp/groups/tag", methods=["POST"])
def wa_tag_group():
    data = request.json or {}
    jid = (data.get("jid") or "").strip()
    tag = (data.get("group_tag") or "unassigned").strip()
    title = data.get("title")
    if not jid:
        return jsonify({"ok": False, "message": "Group JID required."}), 400
    res = database.db_set_wa_group_tag(jid, tag, title=title)
    database.db_reclassify_wa_group_messages(jid, whatsapp_classifier.classify_whatsapp_message)
    return jsonify({"ok": True, **res})


@app.route("/api/whatsapp/groups/add", methods=["POST"])
def wa_add_group():
    data = request.json or {}
    jid = (data.get("jid") or data.get("wa_group_id") or "").strip()
    title = (data.get("title") or "").strip()
    tag = (data.get("group_tag") or "both").strip()
    if not jid:
        return jsonify({"ok": False, "message": "WA Group ID (JID) is required."}), 400
    if "@" not in jid:
        jid = f"{jid}@g.us"
    res = database.db_set_wa_group_tag(jid, tag, title=(title or jid))
    database.db_reclassify_wa_group_messages(jid, whatsapp_classifier.classify_whatsapp_message)
    return jsonify({"ok": True, **res, "title": title or jid}), 201


@app.route("/api/whatsapp/groups/<path:jid>", methods=["DELETE"])
def wa_delete_group(jid):
    clean_jid = (jid or "").strip()
    if not clean_jid:
        return jsonify({"ok": False, "message": "Group JID required."}), 400
    deleted = database.db_delete_wa_group(clean_jid)
    return jsonify({"ok": True, "deleted": bool(deleted), "jid": clean_jid})


@app.route("/api/whatsapp/groups/prune", methods=["POST"])
def wa_prune_groups():
    removed = database.db_prune_wa_groups_to_tagged()
    return jsonify({"ok": True, "removed": removed, "groups": database.db_get_wa_groups()})


@app.route("/api/whatsapp/staff", methods=["GET", "POST"])
def wa_staff_collection():
    if request.method == "GET":
        team_slug = (request.args.get("team") or "").strip()
        active_only = request.args.get("active_only", "0") == "1"
        search = (request.args.get("q") or "").strip()
        teams = database.db_get_wa_teams()
        staff = database.db_get_wa_staff(team_slug=team_slug, active_only=active_only, search=search)
        return jsonify({"ok": True, "teams": teams, "staff": staff})

    data = request.json or {}
    try:
        member = database.db_create_wa_staff(
            name=data.get("name"),
            phone=data.get("phone"),
            designation=data.get("designation", ""),
            employee_code=data.get("employee_code", ""),
            team_slug=data.get("team_slug") or "ngnc_engineer",
            notes=data.get("notes", ""),
        )
        return jsonify({"ok": True, "member": member}), 201
    except KeyError:
        return jsonify({"ok": False, "message": "That WhatsApp number is already assigned to another staff member."}), 409
    except ValueError as exc:
        return jsonify({"ok": False, "message": str(exc)}), 400


@app.route("/api/whatsapp/staff/<int:staff_id>", methods=["PATCH", "DELETE"])
def wa_staff_item(staff_id):
    if request.method == "DELETE":
        deleted = database.db_delete_wa_staff(staff_id)
        if not deleted:
            return jsonify({"ok": False, "message": "Staff member not found."}), 404
        return jsonify({"ok": True, "deleted": True, "id": staff_id})

    data = request.json or {}
    try:
        updated = database.db_update_wa_staff(staff_id, data)
        if not updated:
            return jsonify({"ok": False, "message": "Staff member not found."}), 404
        return jsonify({"ok": True, "member": updated})
    except KeyError:
        return jsonify({"ok": False, "message": "That WhatsApp number is already assigned to another staff member."}), 409
    except ValueError as exc:
        return jsonify({"ok": False, "message": str(exc)}), 400


@app.route("/api/whatsapp/staff/report", methods=["GET"])
def wa_staff_report():
    days = int(request.args.get("days") or 7)
    rep = database.db_get_wa_staff_report(days=days)
    return jsonify({"ok": True, **rep})


@app.route("/api/whatsapp/sync", methods=["POST"])
def wa_sync():
    try:
        code, data = _wa_bridge_request("POST", "/sync", timeout=12)
        if code == 200 and data.get("groups_refreshed") is not None:
            g_code, g_data = _wa_bridge_request("GET", "/groups", params={"refresh": "1"}, timeout=12)
            if g_code == 200 and g_data.get("groups"):
                database.db_upsert_wa_groups(g_data["groups"])
        return jsonify(data), code
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 503


@app.route("/api/whatsapp/messages", methods=["GET"])
def wa_messages():
    domain = (request.args.get("domain") or "relevant").strip().lower()
    category = (request.args.get("category") or "").strip()
    chat_jid = (request.args.get("chat_jid") or "").strip()
    search = (request.args.get("q") or "").strip()
    hours = int(request.args.get("hours") or 72)
    unlinked = request.args.get("unlinked", "0") == "1"
    tagged_only = request.args.get("tagged_only", "0") == "1"
    only_outside = request.args.get("only_outside", "0") == "1"
    ack_status = (request.args.get("ack_status") or "").strip().lower()
    limit = int(request.args.get("limit") or 150)

    msgs = database.db_get_wa_messages(
        domain=domain,
        category=category,
        chat_jid=chat_jid,
        search=search,
        hours=hours,
        only_unlinked=unlinked,
        tagged_only=tagged_only,
        only_outside=only_outside,
        ack_status=ack_status,
        limit=limit,
    )
    stats = database.db_get_wa_stats()
    return jsonify({"ok": True, "messages": msgs, "stats": stats})


@app.route("/api/whatsapp/messages/<int:msg_id>/ack", methods=["POST"])
def wa_message_ack(msg_id):
    data = request.json or {}
    status = (data.get("status") or "acknowledged").strip().lower()
    note = (data.get("note") or "").strip()
    auth_name = (getattr(g, "auth_user", {}) or {}).get("name") or "NGNC Operator"
    actor = (data.get("actor") or auth_name).strip()
    try:
        updated = database.db_set_wa_message_ack_status(msg_id, status=status, actor_name=actor, note=note)
    except ValueError as exc:
        return jsonify({"ok": False, "message": str(exc)}), 400
    if not updated:
        return jsonify({"ok": False, "message": "WhatsApp message not found."}), 404
    return jsonify({"ok": True, "message": updated, "stats": database.db_get_wa_stats()})


@app.route("/api/whatsapp/send", methods=["POST"])
def wa_send():
    data = request.json or {}
    jid = (data.get("jid") or "").strip()
    text = (data.get("text") or "").strip()
    reply_msg_id = data.get("reply_to_msg_id")
    if not jid or not text:
        return jsonify({"ok": False, "message": "Group/chat JID and message text are required."}), 400
    try:
        code, resp = _wa_bridge_request("POST", "/send", payload={"jid": jid, "text": text}, timeout=10)
        if code == 200 and reply_msg_id:
            try:
                auth_name = (getattr(g, "auth_user", {}) or {}).get("name") or "NGNC Operator"
                new_status = "solved" if database._is_staff_solve_text(text) else "acknowledged"
                database.db_set_wa_message_ack_status(int(reply_msg_id), status=new_status, actor_name=auth_name, note=text)
            except Exception:
                pass
        return jsonify(resp), code
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 503


@app.route("/api/whatsapp/messages/<int:msg_id>/create-task", methods=["POST"])
def wa_create_task_from_message(msg_id):
    msg = database.db_get_wa_message_by_id(msg_id)
    if not msg:
        return jsonify({"ok": False, "message": "WhatsApp message not found."}), 404

    if msg.get("linked_task_id"):
        return jsonify({"ok": True, "already_linked": True, "task_id": msg["linked_task_id"]})

    data = request.json or {}
    auth_name = (getattr(g, "auth_user", {}) or {}).get("name") or ""
    owner = (data.get("owner") or auth_name or "Unassigned").strip()
    status = (data.get("status") or "In Progress").strip()
    if status not in ("Pending", "In Progress", "Completed"):
        status = "In Progress"

    dom = msg.get("ngnc_domain")
    domain_tag = "WA-INSTALL" if dom == "installation" else ("WA-SAT" if dom == "sat" else "WA-TSHOOT")
    ids = msg.get("extracted_ids") or []
    id_part = f" | ID:{','.join(ids[:2])}" if ids else ""
    group_short = (msg.get("chat_title") or "WhatsApp")[:28]
    body_short = " ".join((msg.get("body") or "").split())[:220]
    default_desc = f"[{domain_tag} | {group_short}{id_part}] {body_short}"
    desc = (data.get("description") or default_desc).strip()

    conn = database.get_db()
    try:
        cur = conn.cursor()
        cur.execute("SELECT id FROM tasks")
        task_nums = []
        for r in cur.fetchall():
            try:
                task_nums.append(int(r[0].split("-")[1]))
            except (IndexError, ValueError):
                pass
    finally:
        conn.close()

    next_id_num = (max(task_nums) + 1) if task_nums else 1001
    task_id = f"TSK-{next_id_num}"
    now_str = get_local_now().strftime("%Y-%m-%d %H:%M")

    start_time = now_str if status in ("In Progress", "Completed") else ""
    end_time = now_str if status == "Completed" else ""
    duration = calculate_duration(start_time, end_time)
    assigned_time = now_str if owner != "Unassigned" else ""
    hist_parts = []
    if owner != "Unassigned":
        hist_parts.append(f"[{now_str}] Task assigned to {owner} (from {domain_tag} #{msg_id})")
    if status == "Pending":
        pending_reason = (data.get("pending_reason") or "Pending verification from WhatsApp").strip()
        hist_parts.append(f"[{now_str}] Moved to Pending (Reason: {pending_reason})")
    else:
        pending_reason = ""

    new_task = {
        "id": task_id,
        "description": desc,
        "owner": owner,
        "start_time": start_time,
        "end_time": end_time,
        "duration": duration,
        "status": status,
        "last_updated": now_str,
        "pending_reason": pending_reason,
        "assigned_time": assigned_time,
        "assignment_history": "\n".join(hist_parts),
    }
    database.db_insert_task(new_task)
    database.db_link_wa_message_task(msg_id, task_id)
    return jsonify({"ok": True, "task": new_task, "message_id": msg_id}), 201


def _parse_semver_tuple(ver_str):
    import re as _re
    parts = [int(x) for x in _re.findall(r"\d+", str(ver_str or ""))[:3]]
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts)


def _find_latest_release_binary(prefix, ext):
    base_dir = os.path.dirname(os.path.abspath(__file__))
    candidates = []
    for folder_name in ("app_releases", "builds"):
        folder = os.path.join(base_dir, folder_name)
        if not os.path.isdir(folder):
            continue
        for fname in os.listdir(folder):
            if fname.startswith(prefix) and fname.endswith(ext):
                ver_part = fname[len(prefix):-len(ext)].lstrip("v")
                fpath = os.path.join(folder, fname)
                if os.path.isfile(fpath):
                    candidates.append((_parse_semver_tuple(ver_part), ver_part, fname, fpath))
    if not candidates:
        return None
    candidates.sort(key=lambda x: x[0], reverse=True)
    return candidates[0]


def _read_app_release_metadata():
    base_dir = os.path.dirname(os.path.abspath(__file__))
    ver_file = os.path.join(base_dir, "VERSION")
    latest_ver = "1.0.0"
    if os.path.exists(ver_file):
        try:
            raw = open(ver_file, "r", encoding="utf-8").read().strip().lstrip("v")
            if raw:
                latest_ver = raw
        except Exception:
            pass

    sv = _parse_semver_tuple(latest_ver)
    version_code = sv[0] * 10000 + sv[1] * 100 + sv[2]

    rel_title = f"v{latest_ver}"
    rel_notes = ""
    rel_file = os.path.join(base_dir, "RELEASE_NOTES.md")
    if os.path.exists(rel_file):
        try:
            lines = open(rel_file, "r", encoding="utf-8").read().splitlines()
            capturing = False
            notes_lines = []
            for ln in lines:
                s = ln.strip()
                if s.startswith("## "):
                    if capturing:
                        break
                    capturing = True
                    rel_title = s[3:].strip()
                    continue
                if capturing:
                    if s == "---":
                        break
                    if s:
                        notes_lines.append(s)
            rel_notes = "\n".join(notes_lines[:8])[:700]
        except Exception:
            pass

    desk = _find_latest_release_binary("NGNC-Dashboard-Desktop-v", ".exe")
    andb = _find_latest_release_binary("NGNC-Dashboard-Android-v", ".apk")

    return {
        "ok": True,
        "latest_version": latest_ver,
        "latest_tag": f"v{latest_ver}",
        "version_code": version_code,
        "release_title": rel_title,
        "release_notes": rel_notes,
        "desktop_available": bool(desk),
        "desktop_version": desk[1] if desk else latest_ver,
        "desktop_filename": desk[2] if desk else f"NGNC-Dashboard-Desktop-v{latest_ver}.exe",
        "desktop_size": os.path.getsize(desk[3]) if desk else 0,
        "desktop_path": desk[3] if desk else "",
        "desktop_download_url": "/api/app/download/desktop",
        "android_available": bool(andb),
        "android_version": andb[1] if andb else latest_ver,
        "android_filename": andb[2] if andb else f"NGNC-Dashboard-Android-v{latest_ver}.apk",
        "android_size": os.path.getsize(andb[3]) if andb else 0,
        "android_path": andb[3] if andb else "",
        "android_download_url": "/api/app/download/android",
        "github_releases_url": "https://github.com/ujjalbs/NGNC-Dashboard/releases",
    }


@app.route("/api/app/version", methods=["GET"])
def api_app_version():
    meta = _read_app_release_metadata()
    meta.pop("desktop_path", None)
    meta.pop("android_path", None)
    return jsonify(meta)


@app.route("/api/app/download/<platform_name>", methods=["GET"])
def api_app_download(platform_name):
    plat = str(platform_name or "").strip().lower()
    meta = _read_app_release_metadata()
    if plat == "desktop":
        fpath = meta.get("desktop_path") or ""
        fname = meta.get("desktop_filename") or "NGNC-Dashboard-Desktop.exe"
    elif plat == "android":
        fpath = meta.get("android_path") or ""
        fname = meta.get("android_filename") or "NGNC-Dashboard-Android.apk"
    else:
        return jsonify({"ok": False, "message": "Unknown platform. Use desktop or android."}), 400

    if not fpath or not os.path.exists(fpath):
        return jsonify({"ok": False, "message": f"Installer for {plat} not uploaded yet."}), 404
    return send_file(fpath, as_attachment=True, download_name=fname)


if __name__ == "__main__":
    try:
        init_excel()
    except PermissionError:
        print("[WARNING] tasks.xlsx is currently open. The database will initialize when the file is closed.")
    port = int(os.environ.get("PORT", 5050))
    ssl_ctx = None
    if os.environ.get("NGNC_SSL") == "1":
        base_dir = os.path.dirname(os.path.abspath(__file__))
        cert_file = os.path.join(base_dir, "ssl", "server.crt")
        key_file = os.path.join(base_dir, "ssl", "server.key")
        if os.path.exists(cert_file) and os.path.exists(key_file):
            ssl_ctx = (cert_file, key_file)
    app.run(host="0.0.0.0", port=port, debug=True, ssl_context=ssl_ctx)
