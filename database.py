import os
import sys
import sqlite3
import datetime
import threading
import time
import hashlib
import hmac
import secrets
import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_FILE = os.path.join(BASE_DIR, "tasks.db")
NCSS_DB_FILE = os.path.join(BASE_DIR, "ncss_tasks.db")
PROJECTS_DB_FILE = os.path.join(BASE_DIR, "projects.db")
ROSTER_DB_FILE = os.path.join(BASE_DIR, "duty_roster.db")
BREAKS_DB_FILE = os.path.join(BASE_DIR, "engineer_breaks.db")
WHATSAPP_DB_FILE = os.path.join(BASE_DIR, "whatsapp_ops.db")
EXCEL_FILE = os.path.join(BASE_DIR, "tasks.xlsx")

NCSS_CATEGORIES = [
    "Installation",
    "Troubleshooting / Support",
    "Shifting / Migration",
    "Configuration / CR",
    "Other",
]

MASTER_ADMIN_USER = "admin"
MASTER_ADMIN_PASS = "admin123"

_sync_lock = threading.Lock()
_pending_excel_sync = False
_sync_timer = None

def get_local_now():
    tz_bd = datetime.timezone(datetime.timedelta(hours=6))
    return datetime.datetime.now(tz_bd)

def _open_sqlite(db_path):
    conn = sqlite3.connect(db_path, timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA synchronous = NORMAL;")
    conn.execute("PRAGMA busy_timeout = 30000;")
    return conn

def get_db():
    return _open_sqlite(DB_FILE)

def get_ncss_db():
    return _open_sqlite(NCSS_DB_FILE)

def get_projects_db():
    return _open_sqlite(PROJECTS_DB_FILE)

def get_roster_db():
    return _open_sqlite(ROSTER_DB_FILE)

def get_breaks_db():
    return _open_sqlite(BREAKS_DB_FILE)

def get_whatsapp_db():
    return _open_sqlite(WHATSAPP_DB_FILE)

def compute_forwarded_by(desc):
    import re
    if not desc:
        return ""
    desc_lower = str(desc).lower()
    forwarded_list = []
    if re.search(r'\bncss\b', desc_lower): forwarded_list.append("NCSS")
    if re.search(r'\bbnoc\b', desc_lower): forwarded_list.append("BNOC")
    if re.search(r'\bsat\b', desc_lower): forwarded_list.append("SAT")
    if re.search(r'\bsales\b', desc_lower): forwarded_list.append("Sales")
    if re.search(r'\bnmc\b', desc_lower): forwarded_list.append("NMC")
    if re.search(r'\bbackbone\b', desc_lower): forwarded_list.append("Backbone")
    if re.search(r'\bini\b', desc_lower): forwarded_list.append("INI")
    if re.search(r'\bngnc\b', desc_lower): forwarded_list.append("NGNC")
    if re.search(r'\bsystem\s+team\b', desc_lower): forwarded_list.append("System Team")
    if re.search(r'\bpower\s+team\b', desc_lower): forwarded_list.append("Power Team")
    if re.search(r'\bproject\b', desc_lower): forwarded_list.append("PROJECT")
    return ", ".join(forwarded_list) if forwarded_list else ""

def init_db():
    """Initializes tables in SQLite database if they do not exist."""
    conn = get_db()
    with conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS tasks (
            id TEXT PRIMARY KEY,
            description TEXT,
            owner TEXT,
            start_time TEXT,
            end_time TEXT,
            duration TEXT,
            status TEXT DEFAULT 'Pending',
            last_updated TEXT,
            pending_reason TEXT,
            escalation_history TEXT,
            config_status TEXT,
            mis_status TEXT DEFAULT 'Not Closed',
            assigned_time TEXT,
            assignment_history TEXT,
            forwarded_by TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status);
        CREATE INDEX IF NOT EXISTS idx_tasks_owner ON tasks(owner);
        CREATE INDEX IF NOT EXISTS idx_tasks_last_updated ON tasks(last_updated);

        CREATE TABLE IF NOT EXISTS owners (
            name TEXT PRIMARY KEY
        );

        CREATE TABLE IF NOT EXISTS users (
            username TEXT PRIMARY KEY,
            name TEXT,
            password TEXT,
            created_at TEXT,
            reports_access TEXT DEFAULT 'false'
        );

        CREATE TABLE IF NOT EXISTS shifts (
            code TEXT PRIMARY KEY,
            name TEXT,
            start_time TEXT,
            end_time TEXT
        );

        CREATE TABLE IF NOT EXISTS roster (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            owner TEXT,
            date TEXT,
            code TEXT,
            start_time TEXT,
            end_time TEXT,
            shift_name TEXT,
            UNIQUE(owner, date)
        );
        CREATE INDEX IF NOT EXISTS idx_roster_date ON roster(date);
        CREATE INDEX IF NOT EXISTS idx_roster_owner ON roster(owner);

        CREATE TABLE IF NOT EXISTS quicklinks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT,
            url TEXT
        );

        CREATE TABLE IF NOT EXISTS projects (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            description TEXT,
            assigned_to TEXT,
            created_by TEXT,
            created_at TEXT,
            target_date TEXT DEFAULT '',
            finished_at TEXT DEFAULT '',
            status TEXT DEFAULT 'In Progress',
            progress INTEGER DEFAULT 0,
            last_updated TEXT,
            updates_json TEXT DEFAULT '[]'
        );

        CREATE TABLE IF NOT EXISTS engineer_breaks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL,
            engineer_name TEXT NOT NULL,
            category TEXT NOT NULL,
            start_time TEXT NOT NULL,
            end_time TEXT DEFAULT '',
            duration_seconds INTEGER DEFAULT 0,
            date_str TEXT NOT NULL,
            status TEXT DEFAULT 'Active',
            source TEXT DEFAULT 'app',
            note TEXT DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS idx_breaks_date ON engineer_breaks(date_str);
        CREATE INDEX IF NOT EXISTS idx_breaks_user_status ON engineer_breaks(username, status);

        CREATE TABLE IF NOT EXISTS login_attempts (
            attempt_key TEXT PRIMARY KEY,
            fail_count INTEGER DEFAULT 0,
            first_fail_ts REAL DEFAULT 0,
            locked_until REAL DEFAULT 0
        );
        """)
    conn.close()

    # Initialize dedicated individual module databases
    r_conn = get_roster_db()
    with r_conn:
        r_conn.executescript("""
        CREATE TABLE IF NOT EXISTS shifts (
            code TEXT PRIMARY KEY,
            name TEXT,
            start_time TEXT,
            end_time TEXT
        );
        CREATE TABLE IF NOT EXISTS roster (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            owner TEXT,
            date TEXT,
            code TEXT,
            start_time TEXT,
            end_time TEXT,
            shift_name TEXT,
            UNIQUE(owner, date)
        );
        CREATE INDEX IF NOT EXISTS idx_roster_date ON roster(date);
        CREATE INDEX IF NOT EXISTS idx_roster_owner ON roster(owner);
        """)
    r_conn.close()

    p_conn = get_projects_db()
    with p_conn:
        _ensure_projects_table(p_conn)
    p_conn.close()

    b_conn = get_breaks_db()
    with b_conn:
        _ensure_breaks_table(b_conn)
    b_conn.close()

    n_conn = get_ncss_db()
    with n_conn:
        _ensure_ncss_tasks_table(n_conn)
    n_conn.close()

    w_conn = get_whatsapp_db()
    with w_conn:
        _ensure_whatsapp_tables(w_conn)
    w_conn.close()

    _migrate_legacy_tables_to_separate_dbs()

def _migrate_legacy_tables_to_separate_dbs():
    """One-time safe data migration: copies existing rows from legacy tables in tasks.db
    into their dedicated individual database files (duty_roster.db, projects.db,
    engineer_breaks.db, ncss_tasks.db) if the new database is empty. Never deletes legacy data.
    """
    if not os.path.exists(DB_FILE):
        return
    src = get_db()
    try:
        cur = src.cursor()
        existing_tables = {r[0] for r in cur.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}

        # 1. Shifts & Roster -> duty_roster.db
        r_conn = get_roster_db()
        try:
            with r_conn:
                if "shifts" in existing_tables and r_conn.execute("SELECT COUNT(*) FROM shifts").fetchone()[0] == 0:
                    rows = cur.execute("SELECT code, name, start_time, end_time FROM shifts").fetchall()
                    for row in rows:
                        r_conn.execute("INSERT OR IGNORE INTO shifts VALUES (?, ?, ?, ?)", tuple(row))
                if "roster" in existing_tables and r_conn.execute("SELECT COUNT(*) FROM roster").fetchone()[0] == 0:
                    rows = cur.execute("SELECT owner, date, code, start_time, end_time, shift_name FROM roster").fetchall()
                    for row in rows:
                        r_conn.execute(
                            "INSERT OR IGNORE INTO roster (owner, date, code, start_time, end_time, shift_name) VALUES (?, ?, ?, ?, ?, ?)",
                            tuple(row)
                        )
        finally:
            r_conn.close()

        # 2. Projects -> projects.db
        if "projects" in existing_tables:
            p_conn = get_projects_db()
            try:
                with p_conn:
                    _ensure_projects_table(p_conn)
                    if p_conn.execute("SELECT COUNT(*) FROM projects").fetchone()[0] == 0:
                        rows = cur.execute("SELECT * FROM projects").fetchall()
                        for row in rows:
                            d = dict(row)
                            p_conn.execute("""
                            INSERT OR IGNORE INTO projects
                            (id, name, description, assigned_to, created_by, created_at, target_date, finished_at, status, progress, last_updated, updates_json)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """, (
                                d.get("id"), d.get("name", ""), d.get("description", ""),
                                d.get("assigned_to", ""), d.get("created_by", ""), d.get("created_at", ""),
                                d.get("target_date", ""), d.get("finished_at", ""), d.get("status", "In Progress"),
                                d.get("progress", 0), d.get("last_updated", ""), d.get("updates_json", "[]")
                            ))
            finally:
                p_conn.close()

        # 3. Engineer Breaks -> engineer_breaks.db
        if "engineer_breaks" in existing_tables:
            b_conn = get_breaks_db()
            try:
                with b_conn:
                    _ensure_breaks_table(b_conn)
                    if b_conn.execute("SELECT COUNT(*) FROM engineer_breaks").fetchone()[0] == 0:
                        rows = cur.execute("SELECT username, engineer_name, category, start_time, end_time, duration_seconds, date_str, status, source, note FROM engineer_breaks").fetchall()
                        for row in rows:
                            b_conn.execute("""
                            INSERT INTO engineer_breaks
                            (username, engineer_name, category, start_time, end_time, duration_seconds, date_str, status, source, note)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """, tuple(row))
            finally:
                b_conn.close()

        # 4. NCSS Tasks -> ncss_tasks.db
        if "ncss_tasks" in existing_tables:
            n_conn = get_ncss_db()
            try:
                with n_conn:
                    _ensure_ncss_tasks_table(n_conn)
                    if n_conn.execute("SELECT COUNT(*) FROM ncss_tasks").fetchone()[0] == 0:
                        rows = cur.execute("SELECT * FROM ncss_tasks").fetchall()
                        for row in rows:
                            d = dict(row)
                            n_conn.execute("""
                            INSERT OR IGNORE INTO ncss_tasks
                            (id, category, description, assigned_to, assigned_by, assigned_time, start_time, end_time, duration, status, pending_reason, latest_update, assignment_history, created_at, last_updated, main_task_id)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """, (
                                d.get("id"), d.get("category") or "Other", d.get("description", ""),
                                d.get("assigned_to", "Unassigned"), d.get("assigned_by", ""), d.get("assigned_time", ""),
                                d.get("start_time", ""), d.get("end_time", ""), d.get("duration", ""),
                                d.get("status", "Unassigned"), d.get("pending_reason", ""), d.get("latest_update", ""),
                                d.get("assignment_history", ""), d.get("created_at", ""), d.get("last_updated", ""),
                                d.get("main_task_id", "")
                            ))
            finally:
                n_conn.close()
    except Exception as e:
        print(f"[WARN] Separate DB migration check note: {e}")
    finally:
        src.close()

def migrate_excel_to_sqlite():
    """Reads tasks.xlsx if present and migrates all sheets into tasks.db."""
    init_db()
    conn = get_db()
    
    # Check if tasks table already has data
    cur = conn.cursor()
    cur.execute("SELECT COUNT(*) FROM tasks")
    task_count = cur.fetchone()[0]
    
    if task_count > 0:
        # DB already populated
        conn.close()
        return False

    if not os.path.exists(EXCEL_FILE):
        # Insert defaults
        with conn:
            conn.execute("INSERT OR IGNORE INTO users VALUES (?, ?, ?, ?, ?)",
                         (MASTER_ADMIN_USER, "System Administrator", MASTER_ADMIN_PASS,
                          get_local_now().strftime("%Y-%m-%d %H:%M"), "true"))
            for o in ["Minhaj Uddin", "System Administrator"]:
                conn.execute("INSERT OR IGNORE INTO owners VALUES (?)", (o,))
            default_shifts = [
                ("M", "Morning Shift", "09:30", "18:30"),
                ("EE", "Early Evening Shift", "11:00", "20:00"),
                ("E", "Evening Shift", "14:00", "22:00"),
                ("LE", "Late Evening Shift", "16:00", "00:00")
            ]
            for s in default_shifts:
                conn.execute("INSERT OR IGNORE INTO shifts VALUES (?, ?, ?, ?)", s)
            conn.execute("INSERT INTO quicklinks (name, url) VALUES (?, ?)",
                         ("IPAM", "http://phpipam.link3.net/index.php?page=login"))
        conn.close()
        return True

    print(f"[MIGRATION] Migrating data from {EXCEL_FILE} to {DB_FILE}...")
    try:
        wb = openpyxl.load_workbook(EXCEL_FILE, data_only=True)
    except Exception as e:
        print(f"[MIGRATION ERROR] Could not open {EXCEL_FILE}: {e}")
        conn.close()
        return False

    with conn:
        # 1. Tasks
        if "Tasks" in wb.sheetnames:
            ws = wb["Tasks"]
            for row in ws.iter_rows(min_row=2, values_only=True):
                if not row or not row[0]:
                    continue
                task_id = str(row[0]).strip()
                desc = str(row[1]) if row[1] is not None else ""
                owner = str(row[2]) if row[2] is not None else ""
                
                start_val = row[3]
                if isinstance(start_val, (datetime.datetime, datetime.date)):
                    start_val = start_val.strftime("%Y-%m-%d %H:%M")
                start_time = str(start_val) if start_val is not None else ""

                end_val = row[4]
                if isinstance(end_val, (datetime.datetime, datetime.date)):
                    end_val = end_val.strftime("%Y-%m-%d %H:%M")
                end_time = str(end_val) if end_val is not None else ""

                duration = str(row[5]) if row[5] is not None else ""
                status = str(row[6]) if row[6] is not None else "Pending"

                up_val = row[7]
                if isinstance(up_val, (datetime.datetime, datetime.date)):
                    up_val = up_val.strftime("%Y-%m-%d %H:%M")
                last_updated = str(up_val) if up_val is not None else ""

                pending_reason = str(row[8]) if len(row) > 8 and row[8] is not None else ""
                escalation_history = str(row[9]) if len(row) > 9 and row[9] is not None else ""
                config_status = str(row[10]) if len(row) > 10 and row[10] is not None else ""
                mis_status = str(row[11]) if len(row) > 11 and row[11] is not None else "Not Closed"
                assigned_time = str(row[12]) if len(row) > 12 and row[12] is not None else ""
                assignment_history = str(row[13]) if len(row) > 13 and row[13] is not None else ""
                forwarded_by = compute_forwarded_by(desc)

                conn.execute("""
                INSERT OR REPLACE INTO tasks 
                (id, description, owner, start_time, end_time, duration, status, last_updated,
                 pending_reason, escalation_history, config_status, mis_status, assigned_time,
                 assignment_history, forwarded_by)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (task_id, desc, owner, start_time, end_time, duration, status, last_updated,
                      pending_reason, escalation_history, config_status, mis_status, assigned_time,
                      assignment_history, forwarded_by))

        # 2. Owners
        if "Owners" in wb.sheetnames:
            ws = wb["Owners"]
            for row in ws.iter_rows(min_row=2, max_col=1, values_only=True):
                if row and row[0]:
                    name = str(row[0]).strip()
                    if name:
                        conn.execute("INSERT OR IGNORE INTO owners (name) VALUES (?)", (name,))

        # 3. Users
        if "Users" in wb.sheetnames:
            ws = wb["Users"]
            for row in ws.iter_rows(min_row=2, values_only=True):
                if not row or not row[0]:
                    continue
                username = str(row[0]).strip().lower()
                name = str(row[1]).strip() if len(row) > 1 and row[1] else username
                password = str(row[2]).strip() if len(row) > 2 and row[2] else ""
                
                cr_val = row[3] if len(row) > 3 else ""
                if isinstance(cr_val, (datetime.datetime, datetime.date)):
                    cr_val = cr_val.strftime("%Y-%m-%d %H:%M")
                created_at = str(cr_val) if cr_val else ""

                rep_access = "false"
                if len(row) > 4 and row[4] is not None:
                    rep_access = str(row[4]).strip().lower()
                if username == MASTER_ADMIN_USER:
                    rep_access = "true"

                conn.execute("""
                INSERT OR REPLACE INTO users (username, name, password, created_at, reports_access)
                VALUES (?, ?, ?, ?, ?)
                """, (username, name, password, created_at, rep_access))

        # Ensure admin exists
        conn.execute("INSERT OR IGNORE INTO users VALUES (?, ?, ?, ?, ?)",
                     (MASTER_ADMIN_USER, "System Administrator", MASTER_ADMIN_PASS,
                      get_local_now().strftime("%Y-%m-%d %H:%M"), "true"))

        # 4. Shifts
        if "Shifts" in wb.sheetnames:
            ws = wb["Shifts"]
            for row in ws.iter_rows(min_row=2, values_only=True):
                if not row or not row[0]:
                    continue
                code = str(row[0]).strip().upper()
                s_name = str(row[1]).strip() if len(row) > 1 and row[1] else ""
                start_t = str(row[2]).strip() if len(row) > 2 and row[2] else ""
                end_t = str(row[3]).strip() if len(row) > 3 and row[3] else ""
                conn.execute("INSERT OR REPLACE INTO shifts VALUES (?, ?, ?, ?)",
                             (code, s_name, start_t, end_t))

        # 5. Roster
        if "Roster" in wb.sheetnames:
            ws = wb["Roster"]
            for row in ws.iter_rows(min_row=2, values_only=True):
                if not row or not row[0]:
                    continue
                r_owner = str(row[0]).strip()
                date_val = row[1] if len(row) > 1 else ""
                if isinstance(date_val, (datetime.datetime, datetime.date)):
                    date_val = date_val.strftime("%Y-%m-%d")
                date_str = str(date_val).strip() if date_val else ""

                code = str(row[2]).strip().upper() if len(row) > 2 and row[2] else ""

                start_val = row[3] if len(row) > 3 else ""
                if isinstance(start_val, datetime.time):
                    start_val = start_val.strftime("%H:%M")
                start_t = str(start_val).strip() if start_val else ""

                end_val = row[4] if len(row) > 4 else ""
                if isinstance(end_val, datetime.time):
                    end_val = end_val.strftime("%H:%M")
                end_t = str(end_val).strip() if end_val else ""

                shift_n = str(row[5]).strip() if len(row) > 5 and row[5] else ""

                if "HOLIDAY" in code or code == "H" or "HOLIDAY" in shift_n.upper():
                    code = "HOLIDAY"
                    shift_n = "Holiday"
                    start_t = ""
                    end_t = ""

                conn.execute("""
                INSERT OR REPLACE INTO roster (owner, date, code, start_time, end_time, shift_name)
                VALUES (?, ?, ?, ?, ?, ?)
                """, (r_owner, date_str, code, start_t, end_t, shift_n))

        # 6. QuickLinks
        if "QuickLinks" in wb.sheetnames:
            ws = wb["QuickLinks"]
            for row in ws.iter_rows(min_row=2, values_only=True):
                if not row or not row[0]:
                    continue
                ql_name = str(row[0]).strip()
                ql_url = str(row[1]).strip() if len(row) > 1 and row[1] else ""
                conn.execute("INSERT INTO quicklinks (name, url) VALUES (?, ?)", (ql_name, ql_url))

    wb.close()
    conn.close()
    print("[MIGRATION SUCCESS] SQLite migration completed successfully.")
    return True

# --- High-Speed DB Access APIs ---

def db_get_all_tasks():
    conn = get_db()
    cur = conn.cursor()
    cur.execute("SELECT * FROM tasks")
    rows = [dict(r) for r in cur.fetchall()]
    conn.close()
    return rows

def db_get_filtered_dashboard_tasks():
    today_str = get_local_now().strftime("%Y-%m-%d")
    conn = get_db()
    cur = conn.cursor()
    # Filter: Non-completed tasks OR completed today
    query = """
    SELECT * FROM tasks 
    WHERE status != 'Completed' 
       OR end_time LIKE ? 
       OR (end_time = '' AND last_updated LIKE ?)
    """
    cur.execute(query, (f"{today_str}%", f"{today_str}%"))
    rows = [dict(r) for r in cur.fetchall()]
    conn.close()
    return rows

def db_get_task_by_id(task_id):
    conn = get_db()
    cur = conn.cursor()
    cur.execute("SELECT * FROM tasks WHERE id = ?", (task_id,))
    row = cur.fetchone()
    conn.close()
    return dict(row) if row else None

def db_insert_task(task):
    task["forwarded_by"] = compute_forwarded_by(task.get("description", ""))
    conn = get_db()
    with conn:
        conn.execute("""
        INSERT INTO tasks 
        (id, description, owner, start_time, end_time, duration, status, last_updated,
         pending_reason, escalation_history, config_status, mis_status, assigned_time,
         assignment_history, forwarded_by)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            task["id"],
            task.get("description", ""),
            task.get("owner", "Unassigned"),
            task.get("start_time", ""),
            task.get("end_time", ""),
            task.get("duration", ""),
            task.get("status", "Pending"),
            task.get("last_updated", ""),
            task.get("pending_reason", ""),
            task.get("escalation_history", ""),
            task.get("config_status", ""),
            task.get("mis_status", "Not Closed"),
            task.get("assigned_time", ""),
            task.get("assignment_history", ""),
            task["forwarded_by"]
        ))
    conn.close()
    schedule_excel_sync()
    return task

def db_update_task(task):
    task["forwarded_by"] = compute_forwarded_by(task.get("description", ""))
    conn = get_db()
    with conn:
        conn.execute("""
        UPDATE tasks SET
            description = ?,
            owner = ?,
            start_time = ?,
            end_time = ?,
            duration = ?,
            status = ?,
            last_updated = ?,
            pending_reason = ?,
            escalation_history = ?,
            config_status = ?,
            mis_status = ?,
            assigned_time = ?,
            assignment_history = ?,
            forwarded_by = ?
        WHERE id = ?
        """, (
            task.get("description", ""),
            task.get("owner", "Unassigned"),
            task.get("start_time", ""),
            task.get("end_time", ""),
            task.get("duration", ""),
            task.get("status", "Pending"),
            task.get("last_updated", ""),
            task.get("pending_reason", ""),
            task.get("escalation_history", ""),
            task.get("config_status", ""),
            task.get("mis_status", "Not Closed"),
            task.get("assigned_time", ""),
            task.get("assignment_history", ""),
            task["forwarded_by"],
            task["id"]
        ))
    conn.close()
    # Reverse 2-way sync into dedicated ncss_tasks.db (no nested locks)
    try:
        ncss_conn = get_ncss_db()
        try:
            with ncss_conn:
                _ensure_ncss_tasks_table(ncss_conn)
                cur = ncss_conn.cursor()
                cur.execute("SELECT id FROM ncss_tasks WHERE main_task_id = ?", (task["id"],))
                linked_ncss = cur.fetchone()
                if linked_ncss:
                    new_owner = (task.get("owner") or "Unassigned").strip() or "Unassigned"
                    new_st = task.get("status", "Pending")
                    ncss_conn.execute("""
                    UPDATE ncss_tasks SET
                        assigned_to = ?,
                        start_time = ?,
                        end_time = ?,
                        duration = ?,
                        status = ?,
                        pending_reason = ?,
                        assignment_history = ?,
                        last_updated = ?
                    WHERE id = ?
                    """, (
                        new_owner,
                        task.get("start_time", ""),
                        task.get("end_time", ""),
                        task.get("duration", ""),
                        new_st,
                        task.get("pending_reason", ""),
                        task.get("assignment_history", ""),
                        task.get("last_updated", ""),
                        linked_ncss["id"]
                    ))
        finally:
            ncss_conn.close()
    except Exception as e:
        print(f"[WARN] Reverse NCSS sync skipped: {e}")
    schedule_excel_sync()
    return task

def db_delete_task(task_id):
    conn = get_db()
    with conn:
        conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
    conn.close()
    try:
        ncss_conn = get_ncss_db()
        try:
            with ncss_conn:
                _ensure_ncss_tasks_table(ncss_conn)
                ncss_conn.execute("UPDATE ncss_tasks SET main_task_id = '' WHERE main_task_id = ?", (task_id,))
        finally:
            ncss_conn.close()
    except Exception:
        pass
    schedule_excel_sync()

def db_clear_all_tasks():
    conn = get_db()
    with conn:
        conn.execute("DELETE FROM tasks")
    conn.close()
    schedule_excel_sync()

def db_get_users():
    conn = get_db()
    cur = conn.cursor()
    cur.execute("SELECT * FROM users")
    users = [dict(u) for u in cur.fetchall()]
    conn.close()
    # Ensure master admin is always present
    if not any(u["username"].lower() == MASTER_ADMIN_USER for u in users):
        users.append({
            "username": MASTER_ADMIN_USER,
            "name": "System Administrator",
            "password": MASTER_ADMIN_PASS,
            "created_at": "",
            "reports_access": "true"
        })
    return users

def hash_password(plain_password):
    salt = secrets.token_hex(16)
    dk = hashlib.scrypt(
        str(plain_password).encode("utf-8"),
        salt=bytes.fromhex(salt),
        n=16384,
        r=8,
        p=1,
        dklen=32,
    )
    return f"scrypt${salt}${dk.hex()}"


def verify_password(plain_password, stored_password):
    plain = str(plain_password or "")
    stored = str(stored_password or "")
    if not stored:
        return False
    if stored.startswith("scrypt$"):
        parts = stored.split("$")
        if len(parts) != 3:
            return False
        try:
            salt = bytes.fromhex(parts[1])
            expected = bytes.fromhex(parts[2])
            dk = hashlib.scrypt(plain.encode("utf-8"), salt=salt, n=16384, r=8, p=1, dklen=len(expected))
            return hmac.compare_digest(dk, expected)
        except Exception:
            return False
    return hmac.compare_digest(plain.encode("utf-8"), stored.encode("utf-8"))


def db_upgrade_user_password_hash(username, plain_password):
    u_clean = str(username or "").strip().lower()
    if not u_clean:
        return
    hashed = hash_password(plain_password)
    conn = get_db()
    try:
        with conn:
            conn.execute("UPDATE users SET password = ? WHERE LOWER(username) = ?", (hashed, u_clean))
    finally:
        conn.close()


def _ensure_login_attempts_table(conn):
    conn.execute("""
    CREATE TABLE IF NOT EXISTS login_attempts (
        attempt_key TEXT PRIMARY KEY,
        fail_count INTEGER DEFAULT 0,
        first_fail_ts REAL DEFAULT 0,
        locked_until REAL DEFAULT 0
    )
    """)


def db_check_login_rate_limit(attempt_key, window_sec=300):
    now_ts = time.time()
    conn = get_db()
    try:
        _ensure_login_attempts_table(conn)
        cur = conn.cursor()
        cur.execute("SELECT fail_count, first_fail_ts, locked_until FROM login_attempts WHERE attempt_key = ?", (attempt_key,))
        row = cur.fetchone()
        if not row:
            return True, 0
        locked_until = float(row["locked_until"] or 0)
        if locked_until > now_ts:
            return False, max(1, int(locked_until - now_ts))
        first_ts = float(row["first_fail_ts"] or 0)
        if first_ts and (now_ts - first_ts) > window_sec:
            with conn:
                conn.execute("DELETE FROM login_attempts WHERE attempt_key = ?", (attempt_key,))
        return True, 0
    finally:
        conn.close()


def db_record_login_failure(attempt_key, max_fails=8, window_sec=300, lock_sec=300):
    now_ts = time.time()
    conn = get_db()
    try:
        with conn:
            _ensure_login_attempts_table(conn)
            cur = conn.cursor()
            cur.execute("SELECT fail_count, first_fail_ts FROM login_attempts WHERE attempt_key = ?", (attempt_key,))
            row = cur.fetchone()
            if not row or (now_ts - float(row["first_fail_ts"] or 0)) > window_sec:
                fail_count = 1
                first_ts = now_ts
            else:
                fail_count = int(row["fail_count"] or 0) + 1
                first_ts = float(row["first_fail_ts"] or now_ts)
            locked_until = (now_ts + lock_sec) if fail_count >= max_fails else 0.0
            conn.execute(
                """
                INSERT INTO login_attempts (attempt_key, fail_count, first_fail_ts, locked_until)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(attempt_key) DO UPDATE SET
                    fail_count = excluded.fail_count,
                    first_fail_ts = excluded.first_fail_ts,
                    locked_until = excluded.locked_until
                """,
                (attempt_key, fail_count, first_ts, locked_until),
            )
    finally:
        conn.close()


def db_clear_login_failures(attempt_key):
    conn = get_db()
    try:
        with conn:
            _ensure_login_attempts_table(conn)
            conn.execute("DELETE FROM login_attempts WHERE attempt_key = ?", (attempt_key,))
    finally:
        conn.close()


def db_add_user(username, name, password):
    u_clean = username.strip().lower()
    if not u_clean:
        return False, "Username cannot be empty."
    conn = get_db()
    try:
        with conn:
            cur = conn.cursor()
            cur.execute("SELECT username FROM users WHERE LOWER(username) = ?", (u_clean,))
            if cur.fetchone():
                return False, "Username already exists."
            now_str = get_local_now().strftime("%Y-%m-%d %H:%M")
            hashed_pw = hash_password(password)
            conn.execute("INSERT INTO users (username, name, password, created_at, reports_access) VALUES (?, ?, ?, ?, ?)",
                         (username.strip(), name.strip(), hashed_pw, now_str, "false"))
            conn.execute("INSERT OR IGNORE INTO owners (name) VALUES (?)", (name.strip(),))
    finally:
        conn.close()
    schedule_excel_sync()
    return True, "User created successfully."

def db_delete_user(username):
    u_clean = username.strip().lower()
    if u_clean == MASTER_ADMIN_USER:
        return False, "Cannot delete the master admin account."
    conn = get_db()
    try:
        with conn:
            cur = conn.cursor()
            cur.execute("DELETE FROM users WHERE LOWER(username) = ?", (u_clean,))
            deleted = cur.rowcount > 0
    finally:
        conn.close()
    if deleted:
        schedule_excel_sync()
        return True, "User deleted successfully."
    return False, "User not found."

def db_update_user_password(username, current_password, new_password, is_admin_override=False):
    u_clean = username.strip().lower()
    if not u_clean:
        return False, "Username cannot be empty."
    if not new_password or len(str(new_password).strip()) < 3:
        return False, "New password must be at least 3 characters."

    conn = get_db()
    try:
        with conn:
            cur = conn.cursor()
            cur.execute("SELECT password FROM users WHERE LOWER(username) = ?", (u_clean,))
            row = cur.fetchone()
            if not row:
                return False, "User not found."
            if not is_admin_override:
                if not verify_password(current_password, row["password"]):
                    return False, "Current password does not match."
            hashed_pw = hash_password(str(new_password).strip())
            conn.execute("UPDATE users SET password = ? WHERE LOWER(username) = ?", (hashed_pw, u_clean))
    finally:
        conn.close()
    schedule_excel_sync()
    return True, "Password updated successfully."

def db_toggle_reports_access(username, status_str):
    u_clean = username.strip().lower()
    if u_clean == MASTER_ADMIN_USER:
        return True, "Master admin retains full access."
    conn = get_db()
    try:
        with conn:
            conn.execute("UPDATE users SET reports_access = ? WHERE LOWER(username) = ?", (status_str.lower(), u_clean))
    finally:
        conn.close()
    schedule_excel_sync()
    return True, f"Reports access updated to {status_str}."

def db_get_owners():
    conn = get_db()
    cur = conn.cursor()
    cur.execute("SELECT name FROM owners ORDER BY name ASC")
    owners = [r["name"] for r in cur.fetchall()]
    conn.close()
    if not owners:
        owners = ["Minhaj Uddin", "System Administrator"]
    return owners

def db_add_owner(name):
    clean_name = name.strip()
    if not clean_name:
        return False
    conn = get_db()
    added = False
    try:
        with conn:
            cur = conn.cursor()
            cur.execute("SELECT name FROM owners WHERE LOWER(name) = ?", (clean_name.lower(),))
            if not cur.fetchone():
                conn.execute("INSERT INTO owners (name) VALUES (?)", (clean_name,))
                added = True
    finally:
        conn.close()
    if added:
        schedule_excel_sync()
    return added

def db_get_shifts():
    conn = get_roster_db()
    cur = conn.cursor()
    cur.execute("SELECT * FROM shifts")
    rows = cur.fetchall()
    shifts = {}
    for r in rows:
        shifts[r["code"]] = {"name": r["name"], "start": r["start_time"], "end": r["end_time"]}
    conn.close()
    if not shifts:
        shifts = {
            "M": {"start": "09:30", "end": "18:30", "name": "Morning Shift"},
            "EE": {"start": "11:00", "end": "20:00", "name": "Early Evening Shift"},
            "E": {"start": "14:00", "end": "22:00", "name": "Evening Shift"},
            "LE": {"start": "16:00", "end": "00:00", "name": "Late Evening Shift"}
        }
    return shifts

def db_save_shifts(shifts_dict):
    conn = get_roster_db()
    with conn:
        conn.execute("DELETE FROM shifts")
        for code, details in shifts_dict.items():
            conn.execute("INSERT INTO shifts VALUES (?, ?, ?, ?)", (
                code.upper().strip(),
                details.get("name", "").strip(),
                details.get("start", "").strip(),
                details.get("end", "").strip()
            ))
    conn.close()
    schedule_excel_sync()

def db_get_roster():
    conn = get_roster_db()
    cur = conn.cursor()
    cur.execute("SELECT owner, date, code, start_time, end_time, shift_name FROM roster")
    roster = [dict(r) for r in cur.fetchall()]
    conn.close()
    return roster

def db_batch_update_roster(updates_list, shift_hours=None):
    if shift_hours is None:
        shift_hours = db_get_shifts()
    conn = get_roster_db()
    with conn:
        for item in updates_list:
            owner = item.get("owner", "").strip()
            date_str = item.get("date", "").strip()
            code = item.get("code", "").strip().upper()
            if not owner or not date_str or not code:
                continue

            shift_name = "Day off"
            start_time = ""
            end_time = ""
            if code in shift_hours:
                sh = shift_hours[code]
                shift_name = sh.get("name", "")
                start_time = sh.get("start", "")
                end_time = sh.get("end", "")
            elif code == "LEAVE":
                shift_name = "Casual/Sick Leave"
            elif "HOLIDAY" in code or code == "H":
                code = "HOLIDAY"
                shift_name = "Holiday"
                start_time = ""
                end_time = ""

            conn.execute("""
            INSERT INTO roster (owner, date, code, start_time, end_time, shift_name)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(owner, date) DO UPDATE SET
                code = excluded.code,
                start_time = excluded.start_time,
                end_time = excluded.end_time,
                shift_name = excluded.shift_name
            """, (owner, date_str, code, start_time, end_time, shift_name))
    conn.close()
    schedule_excel_sync()

def db_get_quicklinks():
    conn = get_db()
    cur = conn.cursor()
    cur.execute("SELECT name, url FROM quicklinks")
    links = [dict(r) for r in cur.fetchall()]
    conn.close()
    if not links:
        links = [{"name": "IPAM", "url": "http://phpipam.link3.net/index.php?page=login"}]
    return links

def db_save_quicklinks(links_list):
    conn = get_db()
    with conn:
        conn.execute("DELETE FROM quicklinks")
        for item in links_list:
            name = item.get("name", "").strip()
            url = item.get("url", "").strip()
            if name and url:
                conn.execute("INSERT INTO quicklinks (name, url) VALUES (?, ?)", (name, url))
    conn.close()
    schedule_excel_sync()

# --- Asynchronous Background Excel Sync (Zero User Latency) ---

def schedule_excel_sync(delay_seconds=3.0):
    """Debounces Excel file writes so multiple rapid task updates result in a single clean write."""
    global _sync_timer, _pending_excel_sync
    _pending_excel_sync = True
    if _sync_timer and _sync_timer.is_alive():
        _sync_timer.cancel()
    _sync_timer = threading.Timer(delay_seconds, _do_background_excel_sync)
    _sync_timer.daemon = True
    _sync_timer.start()

def _do_background_excel_sync():
    """Worker thread target to sync SQLite state into tasks.xlsx safely."""
    global _pending_excel_sync
    with _sync_lock:
        if not _pending_excel_sync:
            return
        _pending_excel_sync = False
        try:
            write_full_excel_from_db(EXCEL_FILE)
            print(f"[{get_local_now().strftime('%H:%M:%S')}] Background Excel sync completed successfully.")
        except Exception as e:
            print(f"[BACKGROUND EXCEL SYNC WARNING] Could not write to {EXCEL_FILE}: {e}")

def write_full_excel_from_db(target_path):
    """Generates the full, styled tasks.xlsx workbook containing all 6 sheets from SQLite."""
    wb = openpyxl.Workbook()
    header_fill = PatternFill(start_color="107C41", end_color="107C41", fill_type="solid")
    header_font = Font(name="Segoe UI", size=11, bold=True, color="FFFFFF")
    center_align = Alignment(horizontal="center", vertical="center")
    data_font = Font(name="Segoe UI", size=10)
    thin_border = Border(
        left=Side(style='thin', color='D9D9D9'),
        right=Side(style='thin', color='D9D9D9'),
        top=Side(style='thin', color='D9D9D9'),
        bottom=Side(style='thin', color='D9D9D9')
    )

    # 1. Sheet: Tasks
    ws_tasks = wb.active
    ws_tasks.title = "Tasks"
    headers_tasks = ["Task ID", "Description", "Owner", "Start Time", "End Time", "Duration", "Status",
                     "Last Updated", "Pending Reason", "Escalation History", "Config Status", "MIS Status",
                     "Assigned Time", "Assignment History"]
    ws_tasks.append(headers_tasks)
    for col_idx in range(1, len(headers_tasks) + 1):
        cell = ws_tasks.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = center_align

    tasks = db_get_all_tasks()
    for idx, t in enumerate(tasks):
        row_idx = idx + 2
        row_data = [
            t.get("id", ""),
            t.get("description", ""),
            t.get("owner", ""),
            t.get("start_time", ""),
            t.get("end_time", ""),
            t.get("duration", ""),
            t.get("status", "Pending"),
            t.get("last_updated", ""),
            t.get("pending_reason", ""),
            t.get("escalation_history", ""),
            t.get("config_status", ""),
            t.get("mis_status", "Not Closed"),
            t.get("assigned_time", ""),
            t.get("assignment_history", "")
        ]
        ws_tasks.append(row_data)
        for col_idx in range(1, len(headers_tasks) + 1):
            cell = ws_tasks.cell(row=row_idx, column=col_idx)
            cell.font = data_font
            cell.border = thin_border
            if col_idx in [1, 4, 5, 6, 7, 8, 12]:
                cell.alignment = center_align
            else:
                cell.alignment = Alignment(horizontal="left", vertical="center")

            status = t.get("status", "Pending")
            if col_idx == 7:  # Status column
                if status == "Completed":
                    cell.fill = PatternFill(start_color="D9EAD3", end_color="D9EAD3", fill_type="solid")
                    cell.font = Font(name="Segoe UI", size=10, color="274E13", bold=True)
                elif status == "In Progress":
                    cell.fill = PatternFill(start_color="FCE5CD", end_color="FCE5CD", fill_type="solid")
                    cell.font = Font(name="Segoe UI", size=10, color="783F04", bold=True)
                else:
                    cell.fill = PatternFill(start_color="FFF2CC", end_color="FFF2CC", fill_type="solid")
                    cell.font = Font(name="Segoe UI", size=10, color="7F6000", bold=True)

    for col in ws_tasks.columns:
        col_letter = get_column_letter(col[0].column)
        max_len = max(len(str(cell.value or '')) for cell in col)
        ws_tasks.column_dimensions[col_letter].width = max(max_len + 3, 12)

    # 2. Sheet: Owners
    ws_owners = wb.create_sheet(title="Owners")
    ws_owners.append(["Owner Name"])
    ws_owners.cell(row=1, column=1).fill = header_fill
    ws_owners.cell(row=1, column=1).font = header_font
    ws_owners.cell(row=1, column=1).alignment = center_align
    ws_owners.column_dimensions['A'].width = 25
    for o in db_get_owners():
        ws_owners.append([o])

    # 3. Sheet: Users
    ws_users = wb.create_sheet(title="Users")
    headers_users = ["User ID", "Full Name", "Password", "Created At", "Reports Access"]
    ws_users.append(headers_users)
    for col_idx in range(1, len(headers_users) + 1):
        cell = ws_users.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = center_align
    for u in db_get_users():
        ws_users.append([u["username"], u["name"], u["password"], u["created_at"], u.get("reports_access", "false")])
    for col in ws_users.columns:
        max_len = max(len(str(cell.value or '')) for cell in col)
        col_letter = get_column_letter(col[0].column)
        ws_users.column_dimensions[col_letter].width = max(max_len + 3, 15)

    # 4. Sheet: Roster
    ws_roster = wb.create_sheet(title="Roster")
    headers_roster = ["Operator Name", "Date", "Shift Code", "Start Time", "End Time", "Shift Name"]
    ws_roster.append(headers_roster)
    for col_idx in range(1, len(headers_roster) + 1):
        cell = ws_roster.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = center_align
    for r in db_get_roster():
        ws_roster.append([r["owner"], r["date"], r["code"], r["start_time"], r["end_time"], r["shift_name"]])
    ws_roster.column_dimensions['A'].width = 25
    ws_roster.column_dimensions['B'].width = 15
    ws_roster.column_dimensions['C'].width = 12
    ws_roster.column_dimensions['D'].width = 12
    ws_roster.column_dimensions['E'].width = 12
    ws_roster.column_dimensions['F'].width = 20

    # 5. Sheet: Shifts
    ws_shifts = wb.create_sheet(title="Shifts")
    headers_shifts = ["Shift Code", "Shift Name", "Start Time", "End Time"]
    ws_shifts.append(headers_shifts)
    for col_idx in range(1, len(headers_shifts) + 1):
        cell = ws_shifts.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = center_align
    for code, sh in db_get_shifts().items():
        ws_shifts.append([code, sh.get("name", ""), sh.get("start", ""), sh.get("end", "")])
    ws_shifts.column_dimensions['A'].width = 12
    ws_shifts.column_dimensions['B'].width = 25
    ws_shifts.column_dimensions['C'].width = 15
    ws_shifts.column_dimensions['D'].width = 15

    # 6. Sheet: QuickLinks
    ws_links = wb.create_sheet(title="QuickLinks")
    headers_links = ["Portal Name", "URL"]
    ws_links.append(headers_links)
    for col_idx in range(1, len(headers_links) + 1):
        cell = ws_links.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = center_align
    for ql in db_get_quicklinks():
        ws_links.append([ql.get("name", ""), ql.get("url", "")])
    ws_links.column_dimensions['A'].width = 25
    ws_links.column_dimensions['B'].width = 50

    # 7. Sheet: Projects
    ws_projects = wb.create_sheet(title="Projects")
    headers_projects = ["Project ID", "Project Name", "Description", "Assigned To", "Created By", "Created At", "Target Finish Date", "Finished At", "Status", "Progress (%)", "Last Updated", "Updates Log"]
    ws_projects.append(headers_projects)
    for col_idx in range(1, len(headers_projects) + 1):
        cell = ws_projects.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = center_align
    for p in db_get_all_projects():
        updates_text = "\n".join(
            f"[{u.get('timestamp', '')}] ({u.get('user', '')} - {u.get('progress', 0)}%): {u.get('note', '')}"
            for u in p.get("updates", [])
        )
        ws_projects.append([
            p.get("id", ""),
            p.get("name", ""),
            p.get("description", ""),
            p.get("assigned_to", ""),
            p.get("created_by", ""),
            p.get("created_at", ""),
            p.get("target_date", ""),
            p.get("finished_at", ""),
            p.get("status", "In Progress"),
            p.get("progress", 0),
            p.get("last_updated", ""),
            updates_text
        ])
    ws_projects.column_dimensions['A'].width = 14
    ws_projects.column_dimensions['B'].width = 28
    ws_projects.column_dimensions['C'].width = 35
    ws_projects.column_dimensions['D'].width = 22
    ws_projects.column_dimensions['E'].width = 20
    ws_projects.column_dimensions['F'].width = 18
    ws_projects.column_dimensions['G'].width = 18
    ws_projects.column_dimensions['H'].width = 18
    ws_projects.column_dimensions['I'].width = 15
    ws_projects.column_dimensions['J'].width = 14
    ws_projects.column_dimensions['K'].width = 18
    ws_projects.column_dimensions['L'].width = 50

    # 8. Sheet: NCSS_Tasks
    ws_ncss = wb.create_sheet(title="NCSS_Tasks")
    headers_ncss = ["Task ID", "Category", "Description", "Assigned To", "Assigned By", "Assign Time", "Start Time", "End Time", "Duration", "Status", "Pending Reason", "Latest Update", "Assignment History", "Last Updated"]
    ws_ncss.append(headers_ncss)
    for col_idx in range(1, len(headers_ncss) + 1):
        cell = ws_ncss.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = center_align
    for nt in db_get_all_ncss_tasks():
        ws_ncss.append([
            nt.get("id", ""),
            nt.get("category", "Other"),
            nt.get("description", ""),
            nt.get("assigned_to", ""),
            nt.get("assigned_by", ""),
            nt.get("assigned_time", ""),
            nt.get("start_time", ""),
            nt.get("end_time", ""),
            nt.get("duration", ""),
            nt.get("status", "Unassigned"),
            nt.get("pending_reason", ""),
            nt.get("latest_update", ""),
            nt.get("assignment_history", ""),
            nt.get("last_updated", "")
        ])
    ws_ncss.column_dimensions['A'].width = 14
    ws_ncss.column_dimensions['B'].width = 24
    ws_ncss.column_dimensions['C'].width = 40
    ws_ncss.column_dimensions['D'].width = 20
    ws_ncss.column_dimensions['E'].width = 20
    ws_ncss.column_dimensions['F'].width = 20
    ws_ncss.column_dimensions['G'].width = 20
    ws_ncss.column_dimensions['H'].width = 20
    ws_ncss.column_dimensions['I'].width = 14
    ws_ncss.column_dimensions['J'].width = 15
    ws_ncss.column_dimensions['K'].width = 28
    ws_ncss.column_dimensions['L'].width = 36
    ws_ncss.column_dimensions['M'].width = 48
    ws_ncss.column_dimensions['N'].width = 20

    # Safe atomic replace for Excel file
    temp_target = target_path + ".tmp"
    wb.save(temp_target)
    wb.close()
    if os.path.exists(target_path):
        try:
            os.replace(temp_target, target_path)
        except OSError:
            # Fallback if locked
            time.sleep(0.5)
            os.replace(temp_target, target_path)
    else:
        os.rename(temp_target, target_path)

def reload_tasks_from_excel_file(excel_path):
    """Reloads tasks table from an external or uploaded excel file."""
    if not os.path.exists(excel_path):
        return 0
    wb = openpyxl.load_workbook(excel_path, data_only=True)
    if "Tasks" not in wb.sheetnames:
        wb.close()
        return 0
    ws = wb["Tasks"]
    conn = get_db()
    count = 0
    with conn:
        conn.execute("DELETE FROM tasks")
        for row in ws.iter_rows(min_row=2, values_only=True):
            if not row or not row[0]:
                continue
            task_id = str(row[0]).strip()
            desc = str(row[1]) if row[1] is not None else ""
            owner = str(row[2]) if row[2] is not None else ""
            start_val = row[3]
            if isinstance(start_val, (datetime.datetime, datetime.date)):
                start_val = start_val.strftime("%Y-%m-%d %H:%M")
            start_time = str(start_val) if start_val is not None else ""
            end_val = row[4]
            if isinstance(end_val, (datetime.datetime, datetime.date)):
                end_val = end_val.strftime("%Y-%m-%d %H:%M")
            end_time = str(end_val) if end_val is not None else ""
            duration = str(row[5]) if row[5] is not None else ""
            status = str(row[6]) if row[6] is not None else "Pending"
            up_val = row[7]
            if isinstance(up_val, (datetime.datetime, datetime.date)):
                up_val = up_val.strftime("%Y-%m-%d %H:%M")
            last_updated = str(up_val) if up_val is not None else ""
            pending_reason = str(row[8]) if len(row) > 8 and row[8] is not None else ""
            escalation_history = str(row[9]) if len(row) > 9 and row[9] is not None else ""
            config_status = str(row[10]) if len(row) > 10 and row[10] is not None else ""
            mis_status = str(row[11]) if len(row) > 11 and row[11] is not None else "Not Closed"
            assigned_time = str(row[12]) if len(row) > 12 and row[12] is not None else ""
            assignment_history = str(row[13]) if len(row) > 13 and row[13] is not None else ""
            forwarded_by = compute_forwarded_by(desc)

            conn.execute("""
            INSERT OR REPLACE INTO tasks 
            (id, description, owner, start_time, end_time, duration, status, last_updated,
             pending_reason, escalation_history, config_status, mis_status, assigned_time,
             assignment_history, forwarded_by)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (task_id, desc, owner, start_time, end_time, duration, status, last_updated,
                  pending_reason, escalation_history, config_status, mis_status, assigned_time,
                  assignment_history, forwarded_by))
            count += 1
    wb.close()
    conn.close()
    schedule_excel_sync()
    return count


def reload_roster_from_excel_file(excel_path):
    """Reloads roster table from an external or uploaded excel file."""
    if not os.path.exists(excel_path):
        return 0
    wb = openpyxl.load_workbook(excel_path, data_only=True)
    if "Roster" not in wb.sheetnames:
        wb.close()
        return 0
    ws = wb["Roster"]
    conn = get_roster_db()
    count = 0
    with conn:
        conn.execute("DELETE FROM roster")
        for row in ws.iter_rows(min_row=2, values_only=True):
            if not row or not row[0]:
                continue
            r_owner = str(row[0]).strip()
            date_val = row[1] if len(row) > 1 else ""
            if isinstance(date_val, (datetime.datetime, datetime.date)):
                date_val = date_val.strftime("%Y-%m-%d")
            date_str = str(date_val).strip() if date_val else ""
            code = str(row[2]).strip().upper() if len(row) > 2 and row[2] else ""
            start_val = row[3] if len(row) > 3 else ""
            if isinstance(start_val, datetime.time):
                start_val = start_val.strftime("%H:%M")
            start_t = str(start_val).strip() if start_val else ""
            end_val = row[4] if len(row) > 4 else ""
            if isinstance(end_val, datetime.time):
                end_val = end_val.strftime("%H:%M")
            end_t = str(end_val).strip() if end_val else ""
            shift_n = str(row[5]).strip() if len(row) > 5 and row[5] else ""

            if "HOLIDAY" in code or code == "H" or "HOLIDAY" in shift_n.upper():
                code = "HOLIDAY"
                shift_n = "Holiday"
                start_t = ""
                end_t = ""

            conn.execute("""
            INSERT OR REPLACE INTO roster (owner, date, code, start_time, end_time, shift_name)
            VALUES (?, ?, ?, ?, ?, ?)
            """, (r_owner, date_str, code, start_t, end_t, shift_n))
            count += 1
    wb.close()
    conn.close()
    schedule_excel_sync()
    return count

def db_replace_roster(roster_entries):
    """Directly replaces the roster table in dedicated duty_roster.db and schedules background Excel sync."""
    conn = get_roster_db()
    count = 0
    try:
        with conn:
            conn.execute("DELETE FROM roster")
            for entry in roster_entries:
                if not entry or len(entry) < 6:
                    continue
                r_owner, date_str, code, start_t, end_t, shift_n = entry[:6]
                conn.execute("""
                INSERT OR REPLACE INTO roster (owner, date, code, start_time, end_time, shift_name)
                VALUES (?, ?, ?, ?, ?, ?)
                """, (str(r_owner).strip(), str(date_str).strip(), str(code).strip().upper(),
                      str(start_t).strip(), str(end_t).strip(), str(shift_n).strip()))
                count += 1
    finally:
        conn.close()
    schedule_excel_sync()
    return count


# --- Project Work & Progress Tracking APIs ---

def _ensure_projects_table(conn):
    conn.execute("""
    CREATE TABLE IF NOT EXISTS projects (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        description TEXT,
        assigned_to TEXT,
        created_by TEXT,
        created_at TEXT,
        target_date TEXT DEFAULT '',
        finished_at TEXT DEFAULT '',
        status TEXT DEFAULT 'In Progress',
        progress INTEGER DEFAULT 0,
        last_updated TEXT,
        updates_json TEXT DEFAULT '[]'
    )
    """)
    try:
        conn.execute("ALTER TABLE projects ADD COLUMN target_date TEXT DEFAULT ''")
    except Exception:
        pass
    try:
        conn.execute("ALTER TABLE projects ADD COLUMN finished_at TEXT DEFAULT ''")
    except Exception:
        pass

def db_get_all_projects():
    import json
    conn = get_projects_db()
    try:
        _ensure_projects_table(conn)
        cur = conn.cursor()
        cur.execute("SELECT * FROM projects ORDER BY last_updated DESC, created_at DESC")
        rows = cur.fetchall()
        projects = []
        for r in rows:
            d = dict(r)
            d["target_date"] = d.get("target_date") or ""
            d["finished_at"] = d.get("finished_at") or ""
            try:
                d["updates"] = json.loads(d.get("updates_json") or "[]")
            except Exception:
                d["updates"] = []
            d.pop("updates_json", None)
            projects.append(d)
        return projects
    finally:
        conn.close()

def db_create_project(name, description, assigned_to, created_by, target_date=""):
    import json
    clean_name = (name or "").strip()
    if not clean_name:
        return None
    clean_desc = (description or "").strip()
    clean_assigned = (assigned_to or "Unassigned").strip()
    clean_creator = (created_by or "Admin").strip()
    clean_target = (target_date or "").strip()
    now_str = get_local_now().strftime("%Y-%m-%d %H:%M")

    conn = get_projects_db()
    try:
        with conn:
            _ensure_projects_table(conn)
            cur = conn.cursor()
            cur.execute("SELECT id FROM projects")
            ids = []
            for r in cur.fetchall():
                try:
                    ids.append(int(str(r[0]).split("-")[1]))
                except (IndexError, ValueError):
                    pass
            next_num = (max(ids) + 1) if ids else 1001
            project_id = f"PRJ-{next_num}"

            init_note = f"Project created and assigned to {clean_assigned}."
            if clean_target:
                init_note += f" Target finish date: {clean_target}."

            initial_updates = [{
                "timestamp": now_str,
                "user": clean_creator,
                "note": init_note,
                "progress": 0,
                "status": "In Progress"
            }]
            updates_json = json.dumps(initial_updates, ensure_ascii=False)

            conn.execute("""
            INSERT INTO projects (id, name, description, assigned_to, created_by, created_at, target_date, finished_at, status, progress, last_updated, updates_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (project_id, clean_name, clean_desc, clean_assigned, clean_creator, now_str, clean_target, "", "In Progress", 0, now_str, updates_json))
    finally:
        conn.close()

    schedule_excel_sync()
    return {
        "id": project_id,
        "name": clean_name,
        "description": clean_desc,
        "assigned_to": clean_assigned,
        "created_by": clean_creator,
        "created_at": now_str,
        "target_date": clean_target,
        "finished_at": "",
        "status": "In Progress",
        "progress": 0,
        "last_updated": now_str,
        "updates": initial_updates
    }

def db_add_project_update(project_id, note, progress=None, status=None, updated_by="User"):
    import json
    clean_note = (note or "").strip()
    if not clean_note:
        return None
    now_str = get_local_now().strftime("%Y-%m-%d %H:%M")

    conn = get_projects_db()
    try:
        with conn:
            _ensure_projects_table(conn)
            cur = conn.cursor()
            cur.execute("SELECT * FROM projects WHERE id = ?", (project_id,))
            row = cur.fetchone()
            if not row:
                return None
            proj = dict(row)
            try:
                updates = json.loads(proj.get("updates_json") or "[]")
            except Exception:
                updates = []

            new_progress = proj.get("progress", 0)
            if progress is not None:
                try:
                    new_progress = max(0, min(100, int(progress)))
                except (ValueError, TypeError):
                    pass

            new_status = (status or proj.get("status") or "In Progress").strip()
            if new_progress == 100 and status is None:
                new_status = "Completed"
            elif new_status == "Completed" and progress is None:
                new_progress = 100

            finished_at = proj.get("finished_at") or ""
            if new_status == "Completed":
                new_progress = 100
                if not finished_at:
                    finished_at = now_str
            else:
                finished_at = ""

            update_entry = {
                "timestamp": now_str,
                "user": (updated_by or "User").strip(),
                "note": clean_note,
                "progress": new_progress,
                "status": new_status
            }
            updates.insert(0, update_entry)
            updates_json = json.dumps(updates, ensure_ascii=False)

            conn.execute("""
            UPDATE projects
            SET status = ?, progress = ?, finished_at = ?, last_updated = ?, updates_json = ?
            WHERE id = ?
            """, (new_status, new_progress, finished_at, now_str, updates_json, project_id))

            proj["status"] = new_status
            proj["progress"] = new_progress
            proj["finished_at"] = finished_at
            proj["last_updated"] = now_str
            proj["updates"] = updates
            proj.pop("updates_json", None)
    finally:
        conn.close()

    schedule_excel_sync()
    return proj

def db_finish_project(project_id, updated_by="User", note=None):
    import json
    now_str = get_local_now().strftime("%Y-%m-%d %H:%M")
    clean_user = (updated_by or "User").strip()
    clean_note = (note or "").strip()
    if not clean_note:
        clean_note = f"Project marked as Finished / Completed at {now_str}."

    conn = get_projects_db()
    try:
        with conn:
            _ensure_projects_table(conn)
            cur = conn.cursor()
            cur.execute("SELECT * FROM projects WHERE id = ?", (project_id,))
            row = cur.fetchone()
            if not row:
                return None
            proj = dict(row)
            try:
                updates = json.loads(proj.get("updates_json") or "[]")
            except Exception:
                updates = []

            updates.insert(0, {
                "timestamp": now_str,
                "user": clean_user,
                "note": clean_note,
                "progress": 100,
                "status": "Completed"
            })
            updates_json = json.dumps(updates, ensure_ascii=False)

            conn.execute("""
            UPDATE projects
            SET status = 'Completed', progress = 100, finished_at = ?, last_updated = ?, updates_json = ?
            WHERE id = ?
            """, (now_str, now_str, updates_json, project_id))

            proj["status"] = "Completed"
            proj["progress"] = 100
            proj["finished_at"] = now_str
            proj["last_updated"] = now_str
            proj["updates"] = updates
            proj.pop("updates_json", None)
    finally:
        conn.close()

    schedule_excel_sync()
    return proj

def db_update_project(project_id, name=None, description=None, assigned_to=None, target_date=None, status=None, progress=None, updated_by="Admin"):
    import json
    now_str = get_local_now().strftime("%Y-%m-%d %H:%M")
    conn = get_projects_db()
    try:
        with conn:
            _ensure_projects_table(conn)
            cur = conn.cursor()
            cur.execute("SELECT * FROM projects WHERE id = ?", (project_id,))
            row = cur.fetchone()
            if not row:
                return None
            proj = dict(row)
            try:
                updates = json.loads(proj.get("updates_json") or "[]")
            except Exception:
                updates = []

            new_name = (name.strip() if name is not None and name.strip() else proj["name"])
            new_desc = (description.strip() if description is not None else proj.get("description", ""))
            old_assigned = proj.get("assigned_to", "")
            new_assigned = (assigned_to.strip() if assigned_to is not None and assigned_to.strip() else old_assigned)
            old_target = proj.get("target_date") or ""
            new_target = (target_date.strip() if target_date is not None else old_target)
            new_status = (status.strip() if status is not None and status.strip() else proj.get("status", "In Progress"))
            new_progress = proj.get("progress", 0)
            if progress is not None:
                try:
                    new_progress = max(0, min(100, int(progress)))
                except (ValueError, TypeError):
                    pass

            change_notes = []
            if new_assigned != old_assigned:
                change_notes.append(f"Project reassigned from {old_assigned} to {new_assigned}.")
            if new_target != old_target:
                change_notes.append(f"Target finish date updated to {new_target or 'None'}.")
            if change_notes:
                updates.insert(0, {
                    "timestamp": now_str,
                    "user": (updated_by or "Admin").strip(),
                    "note": " ".join(change_notes),
                    "progress": new_progress,
                    "status": new_status
                })

            updates_json = json.dumps(updates, ensure_ascii=False)
            conn.execute("""
            UPDATE projects
            SET name = ?, description = ?, assigned_to = ?, target_date = ?, status = ?, progress = ?, last_updated = ?, updates_json = ?
            WHERE id = ?
            """, (new_name, new_desc, new_assigned, new_target, new_status, new_progress, now_str, updates_json, project_id))

            proj["name"] = new_name
            proj["description"] = new_desc
            proj["assigned_to"] = new_assigned
            proj["target_date"] = new_target
            proj["status"] = new_status
            proj["progress"] = new_progress
            proj["last_updated"] = now_str
            proj["updates"] = updates
            proj.pop("updates_json", None)
    finally:
        conn.close()

    schedule_excel_sync()
    return proj

def db_delete_project(project_id):
    conn = get_projects_db()
    deleted = False
    try:
        with conn:
            _ensure_projects_table(conn)
            cur = conn.cursor()
            cur.execute("DELETE FROM projects WHERE id = ?", (project_id,))
            deleted = cur.rowcount > 0
    finally:
        conn.close()
    if deleted:
        schedule_excel_sync()
    return deleted


# --- Engineer Break Mode & Duty Analytics ---

BREAK_CATEGORIES = [
    "Break",
    "Lunch Break",
    "Evening Break",
    "Dinner Break",
    "Refreshment Break",
    "Prayer Break",
]

_BREAK_CATEGORY_ALIASES = {
    "break": "Break",
    "general break": "Break",
    "short break": "Break",
    "lunch": "Lunch Break",
    "lunch break": "Lunch Break",
    "lunch-break": "Lunch Break",
    "evening": "Evening Break",
    "evening break": "Evening Break",
    "evening-break": "Evening Break",
    "dinner": "Dinner Break",
    "dinner break": "Dinner Break",
    "dinner-break": "Dinner Break",
    "refreshment": "Refreshment Break",
    "refreshment break": "Refreshment Break",
    "refreshment-break": "Refreshment Break",
    "tea break": "Refreshment Break",
    "prayer": "Prayer Break",
    "prayer break": "Prayer Break",
    "prayer-break": "Prayer Break",
    "namaz": "Prayer Break",
    "namaz break": "Prayer Break",
}


def normalize_break_category(category):
    raw = str(category or "Break").strip()
    key = raw.lower().replace("_", " ").replace("-", " ")
    key = " ".join(key.split())
    if key in _BREAK_CATEGORY_ALIASES:
        return _BREAK_CATEGORY_ALIASES[key]
    for canonical in BREAK_CATEGORIES:
        if canonical.lower() == key:
            return canonical
    return "Break" if not raw else raw


def format_duration_seconds(seconds):
    total_sec = max(0, int(seconds or 0))
    hours, rem = divmod(total_sec, 3600)
    minutes, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours}h {minutes}m"
    if minutes > 0:
        return f"{minutes}m {secs}s" if secs > 0 and minutes < 10 else f"{minutes}m"
    return f"{secs}s"


def _parse_local_dt(dt_str):
    if not dt_str:
        return None
    tz_bd = datetime.timezone(datetime.timedelta(hours=6))
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            dt = datetime.datetime.strptime(str(dt_str).strip(), fmt)
            return dt.replace(tzinfo=tz_bd)
        except ValueError:
            continue
    return None


def _ensure_breaks_table(conn):
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS engineer_breaks (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT NOT NULL,
        engineer_name TEXT NOT NULL,
        category TEXT NOT NULL,
        start_time TEXT NOT NULL,
        end_time TEXT DEFAULT '',
        duration_seconds INTEGER DEFAULT 0,
        date_str TEXT NOT NULL,
        status TEXT DEFAULT 'Active',
        source TEXT DEFAULT 'app',
        note TEXT DEFAULT ''
    );
    CREATE INDEX IF NOT EXISTS idx_breaks_date ON engineer_breaks(date_str);
    CREATE INDEX IF NOT EXISTS idx_breaks_user_status ON engineer_breaks(username, status);
    """)


def _enrich_break_row(row_dict, now_dt=None):
    if now_dt is None:
        now_dt = get_local_now()
    item = dict(row_dict)
    if item.get("status") == "Active":
        start_dt = _parse_local_dt(item.get("start_time"))
        elapsed = max(0, int((now_dt - start_dt).total_seconds())) if start_dt else 0
        item["elapsed_seconds"] = elapsed
        item["duration_seconds"] = elapsed
        item["elapsed_formatted"] = format_duration_seconds(elapsed)
    else:
        dur = int(item.get("duration_seconds") or 0)
        item["elapsed_seconds"] = dur
        item["elapsed_formatted"] = format_duration_seconds(dur)
    return item


def _close_active_breaks_for_conn(conn, username_lower, now_dt):
    now_str = now_dt.strftime("%Y-%m-%d %H:%M:%S")
    cur = conn.cursor()
    cur.execute(
        "SELECT * FROM engineer_breaks WHERE LOWER(username) = ? AND status = 'Active' ORDER BY id DESC",
        (username_lower,)
    )
    active_rows = [dict(r) for r in cur.fetchall()]
    closed = []
    for row in active_rows:
        start_dt = _parse_local_dt(row.get("start_time"))
        dur_sec = max(0, int((now_dt - start_dt).total_seconds())) if start_dt else 0
        conn.execute(
            "UPDATE engineer_breaks SET end_time = ?, duration_seconds = ?, status = 'Completed' WHERE id = ?",
            (now_str, dur_sec, row["id"])
        )
        row["end_time"] = now_str
        row["duration_seconds"] = dur_sec
        row["status"] = "Completed"
        closed.append(_enrich_break_row(row, now_dt))
    return closed


def db_start_break(username, engineer_name, category, note="", source="app"):
    u_lower = str(username or "").strip().lower()
    eng_name = str(engineer_name or username or "").strip()
    cat = normalize_break_category(category)
    now_dt = get_local_now()
    now_str = now_dt.strftime("%Y-%m-%d %H:%M:%S")
    date_str = now_dt.strftime("%Y-%m-%d")

    conn = get_breaks_db()
    try:
        with conn:
            _ensure_breaks_table(conn)
            closed_prev = _close_active_breaks_for_conn(conn, u_lower, now_dt)
            cur = conn.cursor()
            cur.execute(
                """
                INSERT INTO engineer_breaks
                (username, engineer_name, category, start_time, end_time, duration_seconds, date_str, status, source, note)
                VALUES (?, ?, ?, ?, '', 0, ?, 'Active', ?, ?)
                """,
                (u_lower, eng_name, cat, now_str, date_str, str(source or "app").strip(), str(note or "").strip())
            )
            new_id = cur.lastrowid
            cur.execute("SELECT * FROM engineer_breaks WHERE id = ?", (new_id,))
            created = _enrich_break_row(dict(cur.fetchone()), now_dt)
    finally:
        conn.close()
    return created, closed_prev


def db_end_break(username):
    u_lower = str(username or "").strip().lower()
    now_dt = get_local_now()
    conn = get_breaks_db()
    try:
        with conn:
            _ensure_breaks_table(conn)
            closed = _close_active_breaks_for_conn(conn, u_lower, now_dt)
    finally:
        conn.close()
    return closed[0] if closed else None


def db_get_active_breaks():
    now_dt = get_local_now()
    conn = get_breaks_db()
    result = {}
    try:
        _ensure_breaks_table(conn)
        cur = conn.cursor()
        cur.execute("SELECT * FROM engineer_breaks WHERE status = 'Active' ORDER BY id DESC")
        for r in cur.fetchall():
            row = _enrich_break_row(dict(r), now_dt)
            u_lower = row["username"].lower()
            if u_lower not in result:
                result[u_lower] = row
    finally:
        conn.close()
    return result


def db_get_user_active_break(username):
    u_lower = str(username or "").strip().lower()
    if not u_lower:
        return None
    return db_get_active_breaks().get(u_lower)


def db_get_breaks_summary(date_str=None):
    now_dt = get_local_now()
    target_date = (date_str or "").strip() or now_dt.strftime("%Y-%m-%d")
    conn = get_breaks_db()
    try:
        _ensure_breaks_table(conn)
        cur = conn.cursor()
        cur.execute(
            "SELECT * FROM engineer_breaks WHERE date_str = ? ORDER BY id DESC",
            (target_date,)
        )
        rows = [_enrich_break_row(dict(r), now_dt) for r in cur.fetchall()]
    finally:
        conn.close()

    cat_map = {}
    for cat in BREAK_CATEGORIES:
        cat_map[cat] = {
            "category": cat,
            "count": 0,
            "total_seconds": 0,
            "total_minutes": 0.0,
            "total_hours": 0.0,
            "formatted": "0s",
            "active_now_count": 0,
        }

    eng_map = {}
    total_count = 0
    total_seconds = 0

    for item in rows:
        cat = normalize_break_category(item.get("category"))
        if cat not in cat_map:
            cat_map[cat] = {
                "category": cat,
                "count": 0,
                "total_seconds": 0,
                "total_minutes": 0.0,
                "total_hours": 0.0,
                "formatted": "0s",
                "active_now_count": 0,
            }
        sec = int(item.get("duration_seconds") or 0)
        cat_map[cat]["count"] += 1
        cat_map[cat]["total_seconds"] += sec
        if item.get("status") == "Active":
            cat_map[cat]["active_now_count"] += 1

        total_count += 1
        total_seconds += sec

        u_lower = item["username"].lower()
        if u_lower not in eng_map:
            eng_map[u_lower] = {
                "username": u_lower,
                "engineer_name": item["engineer_name"],
                "total_count": 0,
                "total_seconds": 0,
                "total_minutes": 0.0,
                "total_hours": 0.0,
                "formatted": "0s",
                "active_break": None,
                "categories": {c: {"count": 0, "total_seconds": 0, "total_minutes": 0.0, "formatted": "0s"} for c in BREAK_CATEGORIES},
            }
        eng = eng_map[u_lower]
        eng["total_count"] += 1
        eng["total_seconds"] += sec
        if item.get("status") == "Active" and eng["active_break"] is None:
            eng["active_break"] = item
        if cat not in eng["categories"]:
            eng["categories"][cat] = {"count": 0, "total_seconds": 0, "total_minutes": 0.0, "formatted": "0s"}
        eng["categories"][cat]["count"] += 1
        eng["categories"][cat]["total_seconds"] += sec

    categories_list = []
    for cat in list(cat_map.keys()):
        entry = cat_map[cat]
        s = entry["total_seconds"]
        entry["total_minutes"] = round(s / 60.0, 1)
        entry["total_hours"] = round(s / 3600.0, 2)
        entry["formatted"] = format_duration_seconds(s)
        categories_list.append(entry)

    by_engineer = []
    for eng in eng_map.values():
        s = eng["total_seconds"]
        eng["total_minutes"] = round(s / 60.0, 1)
        eng["total_hours"] = round(s / 3600.0, 2)
        eng["formatted"] = format_duration_seconds(s)
        for c_entry in eng["categories"].values():
            cs = c_entry["total_seconds"]
            c_entry["total_minutes"] = round(cs / 60.0, 1)
            c_entry["formatted"] = format_duration_seconds(cs)
        by_engineer.append(eng)
    by_engineer.sort(key=lambda x: (-x["total_seconds"], x["engineer_name"].lower()))

    return {
        "date": target_date,
        "categories": categories_list,
        "totals": {
            "total_count": total_count,
            "total_seconds": total_seconds,
            "total_minutes": round(total_seconds / 60.0, 1),
            "total_hours": round(total_seconds / 3600.0, 2),
            "formatted": format_duration_seconds(total_seconds),
        },
        "by_engineer": by_engineer,
        "recent_breaks": rows,
    }


# ==============================================================================
# NCSS TASK MANAGEMENT MODULE (Dedicated SQLite Database: ncss_tasks.db)
# ==============================================================================

def _normalize_ncss_category(cat):
    val = (cat or "").strip()
    for allowed in NCSS_CATEGORIES:
        if val.lower() == allowed.lower():
            return allowed
    return "Other"

def _ensure_ncss_tasks_table(conn):
    conn.execute("""
    CREATE TABLE IF NOT EXISTS ncss_tasks (
        id TEXT PRIMARY KEY,
        category TEXT DEFAULT 'Other',
        description TEXT NOT NULL,
        assigned_to TEXT DEFAULT 'Unassigned',
        assigned_by TEXT DEFAULT '',
        assigned_time TEXT DEFAULT '',
        start_time TEXT DEFAULT '',
        end_time TEXT DEFAULT '',
        duration TEXT DEFAULT '',
        status TEXT DEFAULT 'Unassigned',
        pending_reason TEXT DEFAULT '',
        latest_update TEXT DEFAULT '',
        assignment_history TEXT DEFAULT '',
        created_at TEXT DEFAULT '',
        last_updated TEXT DEFAULT '',
        main_task_id TEXT DEFAULT ''
    )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_ncss_tasks_status ON ncss_tasks(status)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_ncss_tasks_assigned_to ON ncss_tasks(assigned_to)")
    for col_sql in (
        "ALTER TABLE ncss_tasks ADD COLUMN category TEXT DEFAULT 'Other'",
        "ALTER TABLE ncss_tasks ADD COLUMN latest_update TEXT DEFAULT ''",
        "ALTER TABLE ncss_tasks ADD COLUMN main_task_id TEXT DEFAULT ''",
    ):
        try:
            conn.execute(col_sql)
        except Exception:
            pass

def _format_main_ncss_desc(desc, category=""):
    clean = (desc or "").strip()
    cat = (category or "").strip()
    prefix = f"[NCSS - {cat}]" if cat and cat != "Other" else "[NCSS]"
    if not clean:
        return prefix
    if clean.lower().startswith("[ncss"):
        return clean
    return f"{prefix} {clean}"

def _sync_ncss_to_main_task(ncss_task):
    """Synchronizes an NCSS task from dedicated ncss_tasks.db into main tasks.db
    without holding nested write locks across databases.
    """
    assigned = (ncss_task.get("assigned_to") or "Unassigned").strip() or "Unassigned"
    status = (ncss_task.get("status") or "Unassigned").strip()
    main_id = (ncss_task.get("main_task_id") or "").strip()

    if assigned.lower() == "unassigned" or status == "Unassigned":
        if main_id:
            t_conn = get_db()
            try:
                with t_conn:
                    t_conn.execute("DELETE FROM tasks WHERE id = ?", (main_id,))
            finally:
                t_conn.close()
            n_conn = get_ncss_db()
            try:
                with n_conn:
                    n_conn.execute("UPDATE ncss_tasks SET main_task_id = '' WHERE id = ?", (ncss_task["id"],))
            finally:
                n_conn.close()
            ncss_task["main_task_id"] = ""
        return ""

    main_desc = _format_main_ncss_desc(ncss_task.get("description", ""), ncss_task.get("category", ""))
    fwd = compute_forwarded_by(main_desc) or "NCSS"
    start_short = (ncss_task.get("start_time") or "")[:16]
    end_short = (ncss_task.get("end_time") or "")[:16]
    assign_short = (ncss_task.get("assigned_time") or "")[:16]
    lu_short = (ncss_task.get("last_updated") or "")[:16]
    dur = ncss_task.get("duration") or ""
    p_reason = ncss_task.get("pending_reason") or ""
    hist = ncss_task.get("assignment_history") or ""

    new_main_id = main_id
    t_conn = get_db()
    try:
        with t_conn:
            cur = t_conn.cursor()
            exists = False
            if main_id:
                cur.execute("SELECT id FROM tasks WHERE id = ?", (main_id,))
                exists = cur.fetchone() is not None

            if exists:
                t_conn.execute("""
                UPDATE tasks SET
                    description = ?,
                    owner = ?,
                    start_time = ?,
                    end_time = ?,
                    duration = ?,
                    status = ?,
                    last_updated = ?,
                    pending_reason = ?,
                    assigned_time = ?,
                    assignment_history = ?,
                    forwarded_by = ?
                WHERE id = ?
                """, (
                    main_desc, assigned, start_short, end_short, dur, status,
                    lu_short, p_reason, assign_short, hist, fwd, main_id
                ))
            else:
                cur.execute("SELECT id FROM tasks")
                ids = []
                for r in cur.fetchall():
                    try:
                        ids.append(int(str(r[0]).split("-")[1]))
                    except (IndexError, ValueError):
                        pass
                next_num = (max(ids) + 1) if ids else 1001
                new_main_id = f"TSK-{next_num}"
                t_conn.execute("""
                INSERT INTO tasks (
                    id, description, owner, start_time, end_time, duration, status, last_updated,
                    pending_reason, escalation_history, config_status, mis_status, assigned_time,
                    assignment_history, forwarded_by
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    new_main_id, main_desc, assigned, start_short, end_short, dur, status, lu_short,
                    p_reason, "", "", "Not Closed", assign_short, hist, fwd
                ))
    finally:
        t_conn.close()

    if new_main_id and new_main_id != main_id:
        n_conn = get_ncss_db()
        try:
            with n_conn:
                n_conn.execute("UPDATE ncss_tasks SET main_task_id = ? WHERE id = ?", (new_main_id, ncss_task["id"]))
        finally:
            n_conn.close()
        ncss_task["main_task_id"] = new_main_id
    return new_main_id

def _calc_ncss_duration(start_str, end_str):
    if not start_str or not end_str:
        return ""
    formats = ["%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M"]
    start_dt = None
    end_dt = None
    for fmt in formats:
        if not start_dt:
            try:
                start_dt = datetime.datetime.strptime(start_str.strip(), fmt)
            except ValueError:
                pass
        if not end_dt:
            try:
                end_dt = datetime.datetime.strptime(end_str.strip(), fmt)
            except ValueError:
                pass
    if not start_dt or not end_dt:
        return ""
    diff = end_dt - start_dt
    total_seconds = int(diff.total_seconds())
    if total_seconds < 0:
        return "0m"
    days = total_seconds // 86400
    hours = (total_seconds % 86400) // 3600
    minutes = (total_seconds % 3600) // 60
    seconds = total_seconds % 60
    parts = []
    if days > 0:
        parts.append(f"{days}d")
    if hours > 0:
        parts.append(f"{hours}h")
    if minutes > 0:
        parts.append(f"{minutes}m")
    if not parts:
        parts.append(f"{seconds}s")
    return " ".join(parts)

def db_get_all_ncss_tasks():
    conn = get_ncss_db()
    try:
        _ensure_ncss_tasks_table(conn)
        cur = conn.cursor()
        cur.execute("SELECT * FROM ncss_tasks ORDER BY created_at DESC, id DESC")
        rows = []
        for r in cur.fetchall():
            d = dict(r)
            d["category"] = d.get("category") or "Other"
            rows.append(d)
        return rows
    finally:
        conn.close()

def db_get_ncss_summary():
    """Returns live NCSS KPI counts (unassigned, pending, in_progress, today_total, total)."""
    today_str = get_local_now().strftime("%Y-%m-%d")
    tasks = db_get_all_ncss_tasks()
    unassigned = 0
    pending = 0
    in_progress = 0
    completed = 0
    today_total = 0
    for t in tasks:
        st = (t.get("status") or "").strip()
        assigned = (t.get("assigned_to") or "Unassigned").strip().lower()
        is_unassigned = (st == "Unassigned") or (assigned == "unassigned" and not t.get("start_time") and st != "Completed")
        if is_unassigned:
            unassigned += 1
        elif st == "Pending":
            pending += 1
        elif st == "In Progress":
            in_progress += 1
        elif st == "Completed":
            completed += 1
        created = (t.get("created_at") or "").strip()
        if created.startswith(today_str):
            today_total += 1
    return {
        "unassigned": unassigned,
        "pending": pending,
        "in_progress": in_progress,
        "completed": completed,
        "today_total": today_total,
        "total": len(tasks),
    }

def db_get_ncss_task_by_id(task_id):
    conn = get_ncss_db()
    try:
        _ensure_ncss_tasks_table(conn)
        cur = conn.cursor()
        cur.execute("SELECT * FROM ncss_tasks WHERE id = ?", (task_id,))
        row = cur.fetchone()
        if not row:
            return None
        d = dict(row)
        d["category"] = d.get("category") or "Other"
        return d
    finally:
        conn.close()

def db_create_ncss_task(description, category="Other", assigned_to="Unassigned", assigned_by="", status=None, pending_reason=""):
    clean_desc = (description or "").strip()
    if not clean_desc:
        return None
    clean_cat = _normalize_ncss_category(category)
    clean_assigned = (assigned_to or "Unassigned").strip() or "Unassigned"
    clean_by = (assigned_by or "").strip()
    clean_reason = (pending_reason or "").strip()

    if clean_assigned.lower() == "unassigned":
        clean_assigned = "Unassigned"
        clean_status = "Unassigned"
    else:
        clean_status = (status or "In Progress").strip()
        if clean_status not in ("In Progress", "Pending", "Completed"):
            clean_status = "In Progress"

    now_str = get_local_now().strftime("%Y-%m-%d %H:%M:%S")
    assigned_time = now_str if clean_assigned != "Unassigned" else ""
    start_time = now_str if clean_status in ("In Progress", "Completed") else ""
    end_time = now_str if clean_status == "Completed" else ""
    duration = _calc_ncss_duration(start_time, end_time) if (start_time and end_time) else ""

    by_suffix = f" by {clean_by}" if clean_by else ""
    history_lines = []
    if clean_assigned != "Unassigned":
        history_lines.append(f"[{now_str}] [{clean_cat}] Task added, assigned to {clean_assigned} & auto-started (In Progress){by_suffix}")
    else:
        history_lines.append(f"[{now_str}] [{clean_cat}] Task added (Unassigned — waiting for assignment){by_suffix}")

    if clean_status == "Pending" and clean_reason:
        history_lines.append(f"[{now_str}] Pending reason: {clean_reason}")
    elif clean_status == "Completed":
        history_lines.append(f"[{now_str}] Task completed{by_suffix}")

    assignment_history = "\n".join(history_lines)

    conn = get_ncss_db()
    try:
        with conn:
            _ensure_ncss_tasks_table(conn)
            cur = conn.cursor()
            cur.execute("SELECT id FROM ncss_tasks")
            ids = []
            for r in cur.fetchall():
                try:
                    ids.append(int(str(r[0]).split("-")[1]))
                except (IndexError, ValueError):
                    pass
            next_num = (max(ids) + 1) if ids else 1001
            task_id = f"NCSS-{next_num}"

            conn.execute("""
            INSERT INTO ncss_tasks (
                id, category, description, assigned_to, assigned_by, assigned_time,
                start_time, end_time, duration, status, pending_reason,
                latest_update, assignment_history, created_at, last_updated, main_task_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                task_id, clean_cat, clean_desc, clean_assigned, clean_by, assigned_time,
                start_time, end_time, duration, clean_status, clean_reason,
                "", assignment_history, now_str, now_str, ""
            ))
            created_task = {
                "id": task_id,
                "category": clean_cat,
                "description": clean_desc,
                "assigned_to": clean_assigned,
                "assigned_by": clean_by,
                "assigned_time": assigned_time,
                "start_time": start_time,
                "end_time": end_time,
                "duration": duration,
                "status": clean_status,
                "pending_reason": clean_reason,
                "latest_update": "",
                "assignment_history": assignment_history,
                "created_at": now_str,
                "last_updated": now_str,
                "main_task_id": ""
            }
    finally:
        conn.close()

    _sync_ncss_to_main_task(created_task)
    schedule_excel_sync()
    return created_task

def db_update_ncss_task(task_id, updates):
    now_str = get_local_now().strftime("%Y-%m-%d %H:%M:%S")
    conn = get_ncss_db()
    updated_task = None
    try:
        with conn:
            _ensure_ncss_tasks_table(conn)
            cur = conn.cursor()
            cur.execute("SELECT * FROM ncss_tasks WHERE id = ?", (task_id,))
            row = cur.fetchone()
            if not row:
                return None

            task = dict(row)
            task["category"] = task.get("category") or "Other"
            task["latest_update"] = task.get("latest_update") or ""
            task["main_task_id"] = task.get("main_task_id") or ""
            old_cat = task["category"]
            old_assigned = task.get("assigned_to", "Unassigned") or "Unassigned"
            old_status = task.get("status", "Unassigned") or "Unassigned"
            old_reason = task.get("pending_reason", "")
            old_desc = task.get("description", "")
            actor = (updates.get("updated_by") or updates.get("assigned_by") or "").strip()
            by_suffix = f" by {actor}" if actor else ""
            transfer_note = (updates.get("transfer_note") or "").strip()
            update_note = (updates.get("update_note") or "").strip()

            history_logs = []

            if "category" in updates and updates["category"] is not None:
                new_cat = _normalize_ncss_category(updates["category"])
                if new_cat != old_cat:
                    task["category"] = new_cat
                    history_logs.append(f"[{now_str}] Category changed from {old_cat} to {new_cat}{by_suffix}")

            if "description" in updates and updates["description"] is not None:
                desc_val = str(updates["description"]).strip()
                if desc_val and desc_val != old_desc:
                    task["description"] = desc_val
                    history_logs.append(f"[{now_str}] Task description updated{by_suffix}")

            auto_started_on_assign = False
            unassigned_now = False
            if "assigned_to" in updates and updates["assigned_to"] is not None:
                new_assigned = str(updates["assigned_to"]).strip() or "Unassigned"
                if new_assigned.lower() == "unassigned":
                    new_assigned = "Unassigned"
                if new_assigned != old_assigned:
                    task["assigned_to"] = new_assigned
                    if actor:
                        task["assigned_by"] = actor
                    note_part = f" — Note: {transfer_note}" if transfer_note else ""
                    if new_assigned != "Unassigned":
                        task["assigned_time"] = now_str
                        was_unassigned = (old_assigned.lower() == "unassigned" or old_status == "Unassigned")
                        if was_unassigned:
                            if not task.get("start_time"):
                                task["start_time"] = now_str
                            if "status" not in updates or not updates.get("status"):
                                task["status"] = "In Progress"
                                task["end_time"] = ""
                                task["duration"] = ""
                                task["pending_reason"] = ""
                                auto_started_on_assign = True
                            history_logs.append(f"[{now_str}] Assigned to {new_assigned} & auto-started (In Progress){by_suffix}{note_part}")
                        else:
                            history_logs.append(f"[{now_str}] Reassigned from {old_assigned} to {new_assigned}{by_suffix}{note_part}")
                    else:
                        task["assigned_time"] = ""
                        task["start_time"] = ""
                        task["end_time"] = ""
                        task["duration"] = ""
                        task["pending_reason"] = ""
                        task["status"] = "Unassigned"
                        unassigned_now = True
                        history_logs.append(f"[{now_str}] Unassigned (was {old_assigned}){by_suffix}{note_part}")

            if "pending_reason" in updates and updates["pending_reason"] is not None and not unassigned_now:
                task["pending_reason"] = str(updates["pending_reason"]).strip()

            requested_status = updates.get("status")
            if unassigned_now:
                new_status = "Unassigned"
            elif requested_status and requested_status in ("Unassigned", "Pending", "In Progress", "Completed"):
                new_status = requested_status
            else:
                new_status = task["status"] if auto_started_on_assign else old_status

            if not auto_started_on_assign and not unassigned_now and new_status != old_status:
                task["status"] = new_status
                if new_status == "Unassigned":
                    task["assigned_to"] = "Unassigned"
                    task["assigned_time"] = ""
                    task["start_time"] = ""
                    task["end_time"] = ""
                    task["duration"] = ""
                    task["pending_reason"] = ""
                    history_logs.append(f"[{now_str}] Reset to Unassigned{by_suffix}")
                elif new_status == "In Progress":
                    if not task.get("start_time"):
                        task["start_time"] = now_str
                    task["end_time"] = ""
                    task["duration"] = ""
                    task["pending_reason"] = ""
                    if old_status == "Pending":
                        history_logs.append(f"[{now_str}] Resumed (In Progress){by_suffix}")
                    elif old_status == "Unassigned":
                        history_logs.append(f"[{now_str}] Started (In Progress){by_suffix}")
                    else:
                        history_logs.append(f"[{now_str}] Reopened (In Progress){by_suffix}")
                elif new_status == "Pending":
                    task["end_time"] = ""
                    task["duration"] = ""
                    reason_str = f" (Reason: {task['pending_reason']})" if task.get("pending_reason") else ""
                    history_logs.append(f"[{now_str}] Moved to Pending{reason_str}{by_suffix}")
                elif new_status == "Completed":
                    if not task.get("start_time"):
                        task["start_time"] = now_str
                    task["end_time"] = now_str
                    task["duration"] = _calc_ncss_duration(task["start_time"], task["end_time"])
                    task["pending_reason"] = ""
                    history_logs.append(f"[{now_str}] Completed / Finished (Duration: {task['duration']}){by_suffix}")
            elif not auto_started_on_assign and new_status == "Pending" and task.get("pending_reason", "") != old_reason:
                history_logs.append(f"[{now_str}] Pending reason updated: {task.get('pending_reason', '')}{by_suffix}")

            if update_note:
                author_tag = actor if actor else "User"
                task["latest_update"] = f"[{now_str}] ({author_tag}) {update_note}"
                history_logs.append(f"[{now_str}] Update{by_suffix}: {update_note}")

            if history_logs:
                existing = (task.get("assignment_history") or "").strip()
                added = "\n".join(history_logs)
                task["assignment_history"] = f"{existing}\n{added}" if existing else added

            task["last_updated"] = now_str

            conn.execute("""
            UPDATE ncss_tasks SET
                category = ?,
                description = ?,
                assigned_to = ?,
                assigned_by = ?,
                assigned_time = ?,
                start_time = ?,
                end_time = ?,
                duration = ?,
                status = ?,
                pending_reason = ?,
                latest_update = ?,
                assignment_history = ?,
                last_updated = ?
            WHERE id = ?
            """, (
                task["category"],
                task["description"],
                task["assigned_to"],
                task["assigned_by"],
                task["assigned_time"],
                task["start_time"],
                task["end_time"],
                task["duration"],
                task["status"],
                task["pending_reason"],
                task["latest_update"],
                task["assignment_history"],
                task["last_updated"],
                task_id
            ))
            updated_task = task
    finally:
        conn.close()

    if updated_task:
        _sync_ncss_to_main_task(updated_task)
        schedule_excel_sync()
    return updated_task

def db_delete_ncss_task(task_id):
    conn = get_ncss_db()
    deleted = False
    main_id = ""
    try:
        with conn:
            _ensure_ncss_tasks_table(conn)
            cur = conn.cursor()
            cur.execute("SELECT main_task_id FROM ncss_tasks WHERE id = ?", (task_id,))
            row = cur.fetchone()
            main_id = (row["main_task_id"] if row and row["main_task_id"] else "").strip()
            cur.execute("DELETE FROM ncss_tasks WHERE id = ?", (task_id,))
            deleted = cur.rowcount > 0
    finally:
        conn.close()
    if deleted and main_id:
        t_conn = get_db()
        try:
            with t_conn:
                t_conn.execute("DELETE FROM tasks WHERE id = ?", (main_id,))
        finally:
            t_conn.close()
    if deleted:
        schedule_excel_sync()
    return deleted


# ------------------------------------------------------------------
# WhatsApp Operations Module (whatsapp_ops.db)
# ------------------------------------------------------------------
DEFAULT_NGNC_WA_GROUPS = (
    ("120363047149123050@g.us", "SAT & NGNC", "sat"),
    ("120363211529202689@g.us", "NGNC(B2B,Infra)Troubleshooting", "troubleshoot"),
    ("120363227435886041@g.us", "NGNC(B2B,Infra)Installation", "installation"),
)


def _seed_default_ngnc_wa_groups_conn(conn):
    """One-time seed of link3 NGNC WhatsApp groups imported from WhatsApp Autopilot."""
    seeded = conn.execute(
        "SELECT value FROM wa_settings WHERE key = 'default_ngnc_groups_seeded_v1'"
    ).fetchone()
    if seeded and seeded["value"] == "1":
        return
    now_str = get_local_now().strftime("%Y-%m-%d %H:%M:%S")
    for jid, title, tag in DEFAULT_NGNC_WA_GROUPS:
        cur = conn.execute("SELECT jid, group_tag FROM wa_groups WHERE jid = ?", (jid,)).fetchone()
        if not cur:
            conn.execute(
                """INSERT OR IGNORE INTO wa_groups (jid, title, group_tag, auto_track, participants_count, updated_at)
                   VALUES (?, ?, ?, 1, 0, ?)""",
                (jid, title, tag, now_str),
            )
        elif (cur["group_tag"] or "unassigned") == "unassigned":
            conn.execute(
                "UPDATE wa_groups SET title = ?, group_tag = ?, updated_at = ? WHERE jid = ?",
                (title, tag, now_str, jid),
            )
    conn.execute(
        "INSERT OR REPLACE INTO wa_settings (key, value) VALUES ('default_ngnc_groups_seeded_v1', '1')"
    )


DEFAULT_WA_STAFF_TEAMS = (
    ("ngnc_engineer", "NGNC-Engineer", 10),
    ("bnoc_engineer", "BNOC-Engineer", 20),
    ("sales", "Sales and Marketing", 30),
    ("management", "Management", 40),
    ("service_agent", "Service Agent", 50),
)

DEFAULT_NGNC_WA_STAFF = (
    ("Alamgir Hossen", "SSE", "L3T2429", "01713073250"),
    ("Arifur Rahman Mojumder", "M", "L3T1932", "01787667063"),
    ("Ashiqur Rahman Mozumder", "SSE", "L3T2482", "01335159232"),
    ("Ayan Sarkar", "SSE", "L3T2579", "01787667184"),
    ("Badal Chandra Ghosh", "M", "L3T564", "01787667076"),
    ("Belayet Hossain", "DM", "L3T2293", "01787667060"),
    ("Humayun Kabir Shakil", "AM", "L3T2308", "01787686001"),
    ("Kaiser Ahmed Shuvo", "SSE", "L3T2046", "01787667043"),
    ("Minhaj Uddin", "AM", "L3T2242", "01329669231"),
    ("Mobasshir Kaisar", "SSE", "L3T2414", "01787667074"),
    ("Momin Mia", "SSE", "L3T2415", "01787686011"),
    ("Moumita Saha", "SSE", "L3T1409", "01787667613"),
    ("Rakibul Islam Raju", "AM", "L3T1291", "01313489436"),
    ("Rana Mridha", "SSE", "L3T2428", "01787686072"),
    ("Sabuj Mistry", "AM", "L3T2291", "01329669208"),
    ("Shahid Sarwar Sajeeb", "SSE", "L3T2441", "01787686021"),
)


def normalize_wa_phone(raw_phone, country_code="880"):
    """Normalize BD/international WhatsApp number to canonical msisdn digits + @s.whatsapp.net JID."""
    import re as _re
    d = _re.sub(r"\D+", "", str(raw_phone or ""))
    if not d:
        return "", ""
    if d.startswith("00"):
        d = d[2:]
    if d.startswith("0"):
        d = f"{country_code}{d[1:]}"
    elif not d.startswith(country_code) and len(d) <= 10:
        d = f"{country_code}{d}"
    return d, f"{d}@s.whatsapp.net"


def _seed_default_ngnc_wa_staff_conn(conn):
    """One-time seed of Staff teams and the 16 NGNC-Engineer directory rows from WhatsApp Autopilot."""
    for slug, tname, sort_order in DEFAULT_WA_STAFF_TEAMS:
        conn.execute(
            "INSERT OR IGNORE INTO wa_staff_teams (slug, name, sort_order) VALUES (?, ?, ?)",
            (slug, tname, int(sort_order)),
        )
    seeded = conn.execute(
        "SELECT value FROM wa_settings WHERE key = 'default_ngnc_staff_seeded_v1'"
    ).fetchone()
    if seeded and seeded["value"] == "1":
        return
    now_str = get_local_now().strftime("%Y-%m-%d %H:%M:%S")
    for name, desig, emp_code, phone in DEFAULT_NGNC_WA_STAFF:
        digits, jid = normalize_wa_phone(phone)
        if not digits:
            continue
        conn.execute(
            """INSERT OR IGNORE INTO wa_staff
               (name, designation, phone, phone_digits, wa_jid, employee_code, team_slug, is_active, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, 'ngnc_engineer', 1, ?)""",
            (name, desig, phone, digits, jid, emp_code, now_str),
        )
    conn.execute(
        "INSERT OR REPLACE INTO wa_settings (key, value) VALUES ('default_ngnc_staff_seeded_v1', '1')"
    )


def _prune_to_core_wa_groups_conn(conn):
    """One-time cleanup removing all non-NGNC WhatsApp groups, keeping strictly the 3 core NGNC groups."""
    pruned = conn.execute(
        "SELECT value FROM wa_settings WHERE key = 'prune_to_core_3_groups_v1'"
    ).fetchone()
    if pruned and pruned["value"] == "1":
        return
    keep_jids = tuple(j for j, _, _ in DEFAULT_NGNC_WA_GROUPS)
    placeholders = ",".join("?" for _ in keep_jids)
    conn.execute(f"DELETE FROM wa_groups WHERE jid NOT IN ({placeholders})", keep_jids)
    conn.execute(f"DELETE FROM wa_messages WHERE chat_jid NOT IN ({placeholders})", keep_jids)
    conn.execute(
        "INSERT OR REPLACE INTO wa_settings (key, value) VALUES ('prune_to_core_3_groups_v1', '1')"
    )


def _migrate_sat_group_domain_conn(conn):
    """One-time migration separating SAT & NGNC group messages into dedicated 'sat' domain."""
    done = conn.execute(
        "SELECT value FROM wa_settings WHERE key = 'migrate_sat_group_domain_v1'"
    ).fetchone()
    if done and done["value"] == "1":
        return
    sat_jid = "120363047149123050@g.us"
    conn.execute("UPDATE wa_groups SET group_tag = 'sat' WHERE jid = ? AND group_tag IN ('both', 'unassigned')", (sat_jid,))
    conn.execute(
        "UPDATE wa_messages SET ngnc_domain = 'sat' WHERE chat_jid = ? AND ngnc_domain IN ('installation', 'troubleshoot')",
        (sat_jid,),
    )
    conn.execute(
        "INSERT OR IGNORE INTO wa_settings (key, value) VALUES ('migrate_sat_group_domain_v1', '1')"
    )


def _ensure_wa_column(conn, table, column, col_def):
    existing = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    if column not in existing:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {col_def}")


def _norm_person_name(raw_name):
    import re as _re
    s = str(raw_name or "").lower().strip()
    s = _re.sub(r"[^a-z0-9\s]", " ", s)
    parts = [p for p in s.split() if p]
    while parts and parts[0] in ("md", "mohammad", "mohammed", "mr", "mrs", "ms", "eng", "engr", "sk", "sheikh"):
        parts.pop(0)
    return " ".join(parts)


def _load_active_staff_lookup(conn):
    rows = conn.execute(
        "SELECT id, name, designation, phone, phone_digits, wa_jid, COALESCE(wa_lid, '') AS wa_lid, team_slug FROM wa_staff WHERE is_active = 1"
    ).fetchall()
    phone_map = {}
    jid_map = {}
    lid_map = {}
    name_map = {}
    first_token_buckets = {}
    for r in rows:
        d = dict(r)
        pdig = str(d.get("phone_digits") or "").strip()
        if pdig:
            phone_map[pdig] = d
            if pdig.startswith("880") and len(pdig) >= 11:
                phone_map["0" + pdig[3:]] = d
        norm_p, _ = normalize_wa_phone(d.get("phone") or "")
        if norm_p:
            phone_map[norm_p] = d
        wjid = str(d.get("wa_jid") or "").strip().lower()
        if wjid:
            jid_map[wjid] = d
        wlid = str(d.get("wa_lid") or "").strip().lower()
        if wlid:
            lid_map[wlid] = d
        nm_raw = str(d.get("name") or "").strip().lower()
        nm_norm = _norm_person_name(nm_raw)
        for key in (nm_raw, nm_norm):
            if key and key not in name_map:
                name_map[key] = d
        if nm_norm:
            tok = nm_norm.split()[0]
            if len(tok) >= 4:
                first_token_buckets.setdefault(tok, []).append(d)
    uniq_first_map = {k: v[0] for k, v in first_token_buckets.items() if len(v) == 1}
    return {
        "phone": phone_map,
        "jid": jid_map,
        "lid": lid_map,
        "name": name_map,
        "uniq_first": uniq_first_map,
    }


def _match_active_staff(sender_phone, sender_jid, sender_name, lookup, conn=None):
    import re as _re
    matched = None
    raw_digits = _re.sub(r"\D+", "", str(sender_phone or ""))
    if raw_digits:
        matched = lookup["phone"].get(raw_digits)
        if not matched:
            norm_digits, _ = normalize_wa_phone(raw_digits)
            matched = lookup["phone"].get(norm_digits)

    s_jid = str(sender_jid or "").strip().lower()
    if not matched and s_jid:
        matched = lookup["lid"].get(s_jid) or lookup["jid"].get(s_jid)
        if not matched and not s_jid.endswith("@lid"):
            jid_user = _re.sub(r"\D+", "", s_jid.split("@")[0])
            if jid_user:
                matched = lookup["phone"].get(jid_user)
                if not matched:
                    norm_j, _ = normalize_wa_phone(jid_user)
                    matched = lookup["phone"].get(norm_j)

    # Normalized name fallback when WhatsApp sent @lid with no phone resolution
    if not matched and not raw_digits:
        nm_raw = str(sender_name or "").strip().lower()
        nm_norm = _norm_person_name(nm_raw)
        matched = lookup["name"].get(nm_raw) or lookup["name"].get(nm_norm)
        if not matched and nm_norm and " " not in nm_norm:
            matched = lookup["uniq_first"].get(nm_norm)

    # Auto-learn @lid -> staff member so future lid-only reactions/replies match without pushName
    if matched and s_jid.endswith("@lid") and str(matched.get("wa_lid") or "").lower() != s_jid:
        matched["wa_lid"] = s_jid
        lookup["lid"][s_jid] = matched
        if conn is not None:
            conn.execute("UPDATE wa_staff SET wa_lid = ? WHERE id = ?", (s_jid, int(matched["id"])))

    return matched


def _is_staff_solve_text(body):
    import re as _re
    txt = str(body or "").strip()
    if not txt:
        return False
    if _re.search(r"\b(solved|done|resolved?|fixed|clear(?:ed)?|completed|ok\s*now|up\s*now|link\s*up|service\s*up)\b", txt, _re.IGNORECASE):
        return True
    for bn in ("সমাধান", "হয়েছে", "হয়েছে", "ডান", "কমপ্লিট"):
        if bn in txt:
            return True
    return False


def _is_staff_unquoted_reply_text(body):
    import re as _re
    txt = str(body or "").strip()
    if not txt or _is_staff_solve_text(txt):
        return True
    low = txt.lower()
    if _re.match(r"^(good\s+(morning|afternoon|evening|night)|assalam|wa\s*alaikum|jumma|eid\b)", low):
        return False
    return bool(
        _re.search(
            r"\b(check(?:ing|ed)?|work(?:ing)?|doing|look(?:ing)?|note(?:d)?|on\s+it|ok(?:ay|i)?|sure|yes|team|field|sent|wait|hold|share|reachable|investigat\w+|shift\w*|config\w*|check\s*kort\w*|dekh\w*|vai|brother)\b",
            low,
        )
    )


def _find_target_outside_msg(conn, chat_jid, quoted_wa_id="", extracted_ids=None, ref_ts=0, is_solve=False, body=""):
    import json as _json
    # 1. Exact quoted WhatsApp message ID
    if quoted_wa_id:
        row = conn.execute(
            """SELECT * FROM wa_messages
               WHERE wa_message_id = ? AND is_staff_sender = 0 AND ngnc_domain != 'ignored'
               LIMIT 1""",
            (quoted_wa_id,),
        ).fetchone()
        if row:
            return dict(row)
        # If staff quoted another staff reply in the same thread, trace 1 hop
        q_row = conn.execute(
            "SELECT quoted_wa_message_id FROM wa_messages WHERE wa_message_id = ? LIMIT 1",
            (quoted_wa_id,),
        ).fetchone()
        if q_row and q_row["quoted_wa_message_id"]:
            parent = conn.execute(
                """SELECT * FROM wa_messages
                   WHERE wa_message_id = ? AND is_staff_sender = 0 AND ngnc_domain != 'ignored'
                   LIMIT 1""",
                (q_row["quoted_wa_message_id"],),
            ).fetchone()
            if parent:
                return dict(parent)

    # 2. Shared ticket/CR/Client identifier in same chat within 7 days
    ids_set = {str(x).strip().upper() for x in (extracted_ids or []) if str(x).strip()}
    if ids_set:
        since_ts = max(0, int(ref_ts or 0) - 7 * 86400) if ref_ts else 0
        cands = conn.execute(
            """SELECT * FROM wa_messages
               WHERE chat_jid = ? AND is_staff_sender = 0 AND ack_status IN ('unread', 'acknowledged')
                 AND msg_timestamp <= ? AND msg_timestamp >= ?
               ORDER BY msg_timestamp DESC, id DESC LIMIT 40""",
            (chat_jid, int(ref_ts or 9999999999), since_ts),
        ).fetchall()
        for c in cands:
            try:
                c_ids = {str(x).strip().upper() for x in _json.loads(c["extracted_ids"] or "[]")}
            except Exception:
                c_ids = set()
            if ids_set & c_ids:
                return dict(c)

    # 3. Unquoted recent open outside-staff message in the same group (skip unrelated casual chatter)
    if not _is_staff_unquoted_reply_text(body):
        return None
    window_sec = 4 * 3600 if is_solve else 1800
    min_ts = max(0, int(ref_ts or 0) - window_sec) if ref_ts else 0
    statuses = "('acknowledged', 'unread')" if is_solve else "('unread')"
    row = conn.execute(
        f"""SELECT * FROM wa_messages
            WHERE chat_jid = ? AND is_staff_sender = 0 AND ack_status IN {statuses}
              AND msg_timestamp <= ? AND msg_timestamp >= ?
            ORDER BY msg_timestamp DESC, id DESC LIMIT 1""",
        (chat_jid, int(ref_ts or 9999999999), min_ts),
    ).fetchone()
    return dict(row) if row else None


def _apply_staff_response_conn(
    conn,
    target_row,
    actor_name,
    actor_phone="",
    actor_staff_id=0,
    event_type="reply",
    emoji="",
    note="",
    event_ts=0,
    event_dt_str="",
    is_solve=False,
    target_wa_id_override="",
):
    if not target_row:
        return False
    target_id = int(target_row["id"])
    t_wa_id = str(target_row.get("wa_message_id") or target_wa_id_override or "")
    chat_jid = str(target_row.get("chat_jid") or "")
    now_str = event_dt_str or get_local_now().strftime("%Y-%m-%d %H:%M:%S")
    ts_val = int(event_ts or int(get_local_now().timestamp()))
    actor_lbl = str(actor_name or actor_phone or "NGNC Staff").strip()
    clean_note = str(note or "").strip()[:280]

    # Insert event audit record idempotently
    conn.execute(
        """INSERT OR IGNORE INTO wa_message_events (
               target_msg_id, target_wa_message_id, chat_jid, event_type,
               actor_is_staff, actor_staff_id, actor_name, actor_phone,
               emoji, note, event_timestamp, created_at
           ) VALUES (?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?)""",
        (
            target_id,
            t_wa_id,
            chat_jid,
            event_type,
            int(actor_staff_id or 0),
            actor_lbl,
            str(actor_phone or ""),
            str(emoji or ""),
            clean_note,
            ts_val,
            now_str,
        ),
    )

    cur_status = str(target_row.get("ack_status") or "unread")
    if is_solve or event_type in ("solve", "manual_solve"):
        acked_by = str(target_row.get("acked_by") or "").strip() or actor_lbl
        acked_at = str(target_row.get("acked_at") or "").strip() or now_str
        ack_type = str(target_row.get("ack_type") or "").strip() or ("manual" if event_type == "manual_solve" else "solve_reply")
        ack_note = str(target_row.get("ack_note") or "").strip() or clean_note
        conn.execute(
            """UPDATE wa_messages
               SET ack_status = 'solved',
                   acked_by = ?, acked_at = ?, ack_type = ?, ack_note = ?,
                   solved_by = ?, solved_at = ?, solve_note = ?
               WHERE id = ?""",
            (acked_by, acked_at, ack_type, ack_note, actor_lbl, now_str, clean_note or "Solved by staff", target_id),
        )
        return True

    # Non-solve reaction or reply moves 'unread' -> 'acknowledged' (or refreshes ack proof if still 'acknowledged')
    if cur_status in ("unread", "acknowledged"):
        new_ack_type = event_type if cur_status == "unread" else (str(target_row.get("ack_type") or event_type))
        acked_by = str(target_row.get("acked_by") or "").strip() or actor_lbl
        acked_at = str(target_row.get("acked_at") or "").strip() or now_str
        ack_note = clean_note if (cur_status == "unread" and clean_note) else (str(target_row.get("ack_note") or "").strip() or clean_note)
        conn.execute(
            """UPDATE wa_messages
               SET ack_status = 'acknowledged',
                   acked_by = ?, acked_at = ?, ack_type = ?, ack_note = ?
               WHERE id = ?""",
            (acked_by, acked_at, new_ack_type, ack_note, target_id),
        )
        return True
    return False


def _backfill_staff_ack_tracking_conn(conn):
    """Cleanup legacy reaction artifacts + backfill staff/outside & ack/solve tracking with @lid learning."""
    import json as _json
    done = conn.execute(
        "SELECT value FROM wa_settings WHERE key = 'backfill_staff_ack_tracking_v2'"
    ).fetchone()
    if done and done["value"] == "1":
        return

    # Purge standalone reaction artifacts captured before reaction interceptor existed
    conn.execute("DELETE FROM wa_messages WHERE body = '[reaction attachment]' OR msg_type = 'reaction'")

    lookup = _load_active_staff_lookup(conn)
    rows = conn.execute(
        "SELECT * FROM wa_messages ORDER BY msg_timestamp ASC, id ASC"
    ).fetchall()

    # Pass 1: mark every message as staff vs outside (learning @lid -> staff along the way)
    staff_rows = []
    for r in rows:
        d = dict(r)
        st = _match_active_staff(d.get("sender_phone"), d.get("sender_jid"), d.get("sender_name"), lookup, conn=conn)
        is_staff = 1 if (st is not None or d.get("direction") == "out") else 0
        staff_id = int(st["id"]) if st else 0
        status = "staff_msg" if is_staff else ("ignored" if d.get("ngnc_domain") == "ignored" else "unread")
        conn.execute(
            "UPDATE wa_messages SET is_staff_sender = ?, staff_sender_id = ?, ack_status = ? WHERE id = ?",
            (is_staff, staff_id, status, d["id"]),
        )
        if is_staff and d.get("ngnc_domain") != "ignored":
            d["staff_sender_id"] = staff_id
            d["staff_display_name"] = st["name"] if st else (d.get("sender_name") or "NGNC Desk")
            staff_rows.append(d)

    # Pass 2: replay historical staff messages to transition prior outside messages -> acknowledged / solved
    for sr in staff_rows:
        try:
            ids = _json.loads(sr.get("extracted_ids") or "[]")
        except Exception:
            ids = []
        is_solve = _is_staff_solve_text(sr.get("body") or "") or bool(sr.get("is_resolution"))
        target = _find_target_outside_msg(
            conn,
            sr.get("chat_jid") or "",
            quoted_wa_id=str(sr.get("quoted_wa_message_id") or ""),
            extracted_ids=ids,
            ref_ts=int(sr.get("msg_timestamp") or 0),
            is_solve=is_solve,
            body=sr.get("body") or "",
        )
        if target:
            _apply_staff_response_conn(
                conn,
                target,
                actor_name=sr.get("staff_display_name") or sr.get("sender_name") or "NGNC Staff",
                actor_phone=sr.get("sender_phone") or "",
                actor_staff_id=sr.get("staff_sender_id") or 0,
                event_type="solve" if is_solve else "reply",
                note=sr.get("body") or "",
                event_ts=int(sr.get("msg_timestamp") or 0),
                event_dt_str=str(sr.get("created_at") or ""),
                is_solve=is_solve,
            )

    conn.execute(
        "INSERT OR REPLACE INTO wa_settings (key, value) VALUES ('backfill_staff_ack_tracking_v2', '1')"
    )


def _ensure_whatsapp_tables(conn):
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS wa_groups (
        jid TEXT PRIMARY KEY,
        title TEXT,
        group_tag TEXT DEFAULT 'unassigned',
        auto_track INTEGER DEFAULT 1,
        participants_count INTEGER DEFAULT 0,
        last_message_at TEXT DEFAULT '',
        updated_at TEXT DEFAULT ''
    );
    CREATE INDEX IF NOT EXISTS idx_wa_groups_tag ON wa_groups(group_tag);

    CREATE TABLE IF NOT EXISTS wa_messages (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        wa_message_id TEXT UNIQUE,
        chat_jid TEXT,
        chat_title TEXT,
        is_group INTEGER DEFAULT 1,
        sender_jid TEXT,
        sender_phone TEXT,
        sender_name TEXT,
        direction TEXT DEFAULT 'in',
        msg_type TEXT DEFAULT 'text',
        body TEXT,
        ngnc_domain TEXT DEFAULT 'general',
        issue_category TEXT DEFAULT 'general',
        category_label TEXT DEFAULT 'General',
        extracted_ids TEXT DEFAULT '[]',
        extracted_meta TEXT DEFAULT '{}',
        is_resolution INTEGER DEFAULT 0,
        linked_task_id TEXT DEFAULT '',
        quoted_wa_message_id TEXT DEFAULT '',
        is_staff_sender INTEGER DEFAULT 0,
        staff_sender_id INTEGER DEFAULT 0,
        ack_status TEXT DEFAULT 'unread',
        acked_by TEXT DEFAULT '',
        acked_at TEXT DEFAULT '',
        ack_type TEXT DEFAULT '',
        ack_note TEXT DEFAULT '',
        solved_by TEXT DEFAULT '',
        solved_at TEXT DEFAULT '',
        solve_note TEXT DEFAULT '',
        msg_timestamp INTEGER DEFAULT 0,
        created_at TEXT
    );
    CREATE INDEX IF NOT EXISTS idx_wa_msg_domain ON wa_messages(ngnc_domain);
    CREATE INDEX IF NOT EXISTS idx_wa_msg_chat ON wa_messages(chat_jid);
    CREATE INDEX IF NOT EXISTS idx_wa_msg_ts ON wa_messages(msg_timestamp DESC);
    CREATE INDEX IF NOT EXISTS idx_wa_msg_created ON wa_messages(created_at DESC);

    CREATE TABLE IF NOT EXISTS wa_message_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        target_msg_id INTEGER DEFAULT 0,
        target_wa_message_id TEXT NOT NULL,
        chat_jid TEXT DEFAULT '',
        event_type TEXT DEFAULT 'reaction',
        actor_is_staff INTEGER DEFAULT 0,
        actor_staff_id INTEGER DEFAULT 0,
        actor_name TEXT DEFAULT '',
        actor_phone TEXT DEFAULT '',
        emoji TEXT DEFAULT '',
        note TEXT DEFAULT '',
        event_timestamp INTEGER DEFAULT 0,
        created_at TEXT DEFAULT '',
        UNIQUE(event_type, target_wa_message_id, actor_phone, emoji, event_timestamp)
    );
    CREATE INDEX IF NOT EXISTS idx_wa_evt_target ON wa_message_events(target_msg_id);
    CREATE INDEX IF NOT EXISTS idx_wa_evt_waid ON wa_message_events(target_wa_message_id);

    CREATE TABLE IF NOT EXISTS wa_settings (
        key TEXT PRIMARY KEY,
        value TEXT
    );

    CREATE TABLE IF NOT EXISTS wa_staff_teams (
        slug TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        sort_order INTEGER DEFAULT 100
    );

    CREATE TABLE IF NOT EXISTS wa_staff (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        designation TEXT DEFAULT '',
        phone TEXT NOT NULL,
        phone_digits TEXT UNIQUE NOT NULL,
        wa_jid TEXT DEFAULT '',
        employee_code TEXT DEFAULT '',
        team_slug TEXT DEFAULT 'ngnc_engineer',
        is_active INTEGER DEFAULT 1,
        notes TEXT DEFAULT '',
        updated_at TEXT DEFAULT ''
    );
    CREATE INDEX IF NOT EXISTS idx_wa_staff_team ON wa_staff(team_slug);
    """)
    _ensure_wa_column(conn, "wa_staff", "wa_lid", "TEXT DEFAULT ''")
    _ensure_wa_column(conn, "wa_messages", "quoted_wa_message_id", "TEXT DEFAULT ''")
    _ensure_wa_column(conn, "wa_messages", "is_staff_sender", "INTEGER DEFAULT 0")
    _ensure_wa_column(conn, "wa_messages", "staff_sender_id", "INTEGER DEFAULT 0")
    _ensure_wa_column(conn, "wa_messages", "ack_status", "TEXT DEFAULT 'unread'")
    _ensure_wa_column(conn, "wa_messages", "acked_by", "TEXT DEFAULT ''")
    _ensure_wa_column(conn, "wa_messages", "acked_at", "TEXT DEFAULT ''")
    _ensure_wa_column(conn, "wa_messages", "ack_type", "TEXT DEFAULT ''")
    _ensure_wa_column(conn, "wa_messages", "ack_note", "TEXT DEFAULT ''")
    _ensure_wa_column(conn, "wa_messages", "solved_by", "TEXT DEFAULT ''")
    _ensure_wa_column(conn, "wa_messages", "solved_at", "TEXT DEFAULT ''")
    _ensure_wa_column(conn, "wa_messages", "solve_note", "TEXT DEFAULT ''")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_wa_msg_ack ON wa_messages(ack_status)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_wa_msg_staff ON wa_messages(is_staff_sender)")
    _seed_default_ngnc_wa_groups_conn(conn)
    _prune_to_core_wa_groups_conn(conn)
    _migrate_sat_group_domain_conn(conn)
    _seed_default_ngnc_wa_staff_conn(conn)
    _backfill_staff_ack_tracking_conn(conn)


def db_upsert_wa_groups(groups_list, allow_new=False):
    if not groups_list:
        return 0
    now_str = get_local_now().strftime("%Y-%m-%d %H:%M:%S")
    conn = get_whatsapp_db()
    updated = 0
    try:
        with conn:
            _ensure_whatsapp_tables(conn)
            for g in groups_list:
                jid = str(g.get("jid") or "").strip()
                if not jid:
                    continue
                title = str(g.get("title") or jid).strip()
                cnt = int(g.get("participants_count") or 0)
                cur = conn.execute("SELECT jid FROM wa_groups WHERE jid = ?", (jid,)).fetchone()
                if cur:
                    conn.execute(
                        "UPDATE wa_groups SET title = ?, participants_count = ?, updated_at = ? WHERE jid = ?",
                        (title, cnt, now_str, jid),
                    )
                    updated += 1
                elif allow_new:
                    conn.execute(
                        """INSERT INTO wa_groups (jid, title, group_tag, auto_track, participants_count, updated_at)
                           VALUES (?, ?, 'unassigned', 1, ?, ?)""",
                        (jid, title, cnt, now_str),
                    )
                    updated += 1
    finally:
        conn.close()
    return updated


def db_prune_wa_groups_to_tagged():
    """Remove all groups that are unassigned/ignored (keep only tagged NGNC groups and their messages)."""
    conn = get_whatsapp_db()
    try:
        with conn:
            _ensure_whatsapp_tables(conn)
            cur = conn.execute(
                "DELETE FROM wa_groups WHERE group_tag NOT IN ('installation', 'troubleshoot', 'both', 'sat')"
            )
            conn.execute("DELETE FROM wa_messages WHERE chat_jid NOT IN (SELECT jid FROM wa_groups)")
            return int(cur.rowcount or 0)
    finally:
        conn.close()


def db_get_wa_groups():
    conn = get_whatsapp_db()
    try:
        _ensure_whatsapp_tables(conn)
        rows = conn.execute(
            """SELECT g.*, COALESCE(m.msg_cnt, 0) AS total_messages,
                      COALESCE(m.rel_cnt, 0) AS relevant_messages
               FROM wa_groups g
               LEFT JOIN (
                   SELECT chat_jid,
                          COUNT(*) AS msg_cnt,
                          SUM(CASE WHEN ngnc_domain IN ('installation','troubleshoot','sat') THEN 1 ELSE 0 END) AS rel_cnt
                   FROM wa_messages
                   GROUP BY chat_jid
               ) m ON m.chat_jid = g.jid
               ORDER BY CASE g.group_tag
                          WHEN 'both' THEN 0
                          WHEN 'sat' THEN 1
                          WHEN 'installation' THEN 2
                          WHEN 'troubleshoot' THEN 3
                          WHEN 'unassigned' THEN 4
                          ELSE 5
                        END,
                        g.last_message_at DESC,
                        g.title ASC"""
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def db_set_wa_group_tag(jid, group_tag, title=None):
    allowed = ("installation", "troubleshoot", "both", "sat", "ignored", "unassigned")
    tag = group_tag if group_tag in allowed else "unassigned"
    now_str = get_local_now().strftime("%Y-%m-%d %H:%M:%S")
    conn = get_whatsapp_db()
    try:
        with conn:
            _ensure_whatsapp_tables(conn)
            cur = conn.execute("SELECT jid, title FROM wa_groups WHERE jid = ?", (jid,)).fetchone()
            if cur:
                clean_title = title.strip() if isinstance(title, str) and title.strip() else None
                conn.execute(
                    "UPDATE wa_groups SET group_tag = ?, title = COALESCE(?, title), updated_at = ? WHERE jid = ?",
                    (tag, clean_title, now_str, jid),
                )
            else:
                clean_title = title.strip() if isinstance(title, str) and title.strip() else jid
                conn.execute(
                    "INSERT INTO wa_groups (jid, title, group_tag, auto_track, updated_at) VALUES (?, ?, ?, 1, ?)",
                    (jid, clean_title, tag, now_str),
                )
    finally:
        conn.close()
    return {"jid": jid, "group_tag": tag}


def db_delete_wa_group(jid):
    jid = (jid or "").strip()
    if not jid:
        return False
    conn = get_whatsapp_db()
    try:
        with conn:
            _ensure_whatsapp_tables(conn)
            cur = conn.execute("DELETE FROM wa_groups WHERE jid = ?", (jid,))
            return cur.rowcount > 0
    finally:
        conn.close()


def db_ingest_wa_messages(items, classifier_fn, allow_untracked=False):
    import json as _json
    if not items:
        return 0
    tz_bd = datetime.timezone(datetime.timedelta(hours=6))
    ordered_items = sorted(items, key=lambda x: int(x.get("msg_timestamp") or 0))
    conn = get_whatsapp_db()
    inserted = 0
    try:
        with conn:
            _ensure_whatsapp_tables(conn)
            group_tags = {
                r["jid"]: r["group_tag"]
                for r in conn.execute("SELECT jid, group_tag FROM wa_groups").fetchall()
            }
            staff_lookup = _load_active_staff_lookup(conn)
            for item in ordered_items:
                wa_id = str(item.get("wa_message_id") or "").strip()
                chat_jid = str(item.get("chat_jid") or "").strip()
                body = str(item.get("body") or "").strip()
                msg_type = str(item.get("msg_type") or "text").strip()
                if not wa_id or not chat_jid or not body:
                    continue
                if msg_type == "reaction" or body == "[reaction attachment]":
                    continue
                if not allow_untracked and chat_jid not in group_tags:
                    continue
                chat_title = str(item.get("chat_title") or chat_jid).strip()
                is_group = 1 if item.get("is_group", chat_jid.endswith("@g.us")) else 0
                direction = "out" if item.get("direction") == "out" else "in"
                sender_jid = str(item.get("sender_jid") or "").strip()
                sender_phone = str(item.get("sender_phone") or "").strip()
                sender_name = str(item.get("sender_name") or "").strip()
                quoted_id = str(item.get("quoted_wa_message_id") or "").strip()
                ts = int(item.get("msg_timestamp") or 0)
                if ts > 0:
                    dt = datetime.datetime.fromtimestamp(ts, tz=tz_bd)
                else:
                    dt = get_local_now()
                    ts = int(dt.timestamp())
                created_str = dt.strftime("%Y-%m-%d %H:%M:%S")

                if is_group and chat_jid not in group_tags:
                    conn.execute(
                        """INSERT OR IGNORE INTO wa_groups (jid, title, group_tag, auto_track, last_message_at, updated_at)
                           VALUES (?, ?, 'unassigned', 1, ?, ?)""",
                        (chat_jid, chat_title, created_str, created_str),
                    )
                    group_tags[chat_jid] = "unassigned"
                elif is_group:
                    conn.execute(
                        "UPDATE wa_groups SET title = COALESCE(NULLIF(?, ''), title), last_message_at = MAX(COALESCE(last_message_at, ''), ?) WHERE jid = ?",
                        (chat_title, created_str, chat_jid),
                    )

                gtag = group_tags.get(chat_jid, "unassigned")
                if gtag == "ignored":
                    domain, cat, cat_lbl, is_res, ids, meta = ("ignored", "ignored", "Ignored Group", False, [], {})
                else:
                    cls = classifier_fn(body, group_tag=gtag, direction=direction)
                    domain = cls["ngnc_domain"]
                    cat = cls["category"]
                    cat_lbl = cls["category_label"]
                    is_res = bool(cls["is_resolution"])
                    ids = cls["extracted_ids"]
                    meta = cls["meta"]

                matched_staff = _match_active_staff(sender_phone, sender_jid, sender_name, staff_lookup, conn=conn)
                is_staff = 1 if (matched_staff is not None or direction == "out") else 0
                staff_id = int(matched_staff["id"]) if matched_staff else 0
                if gtag == "ignored" or domain == "ignored":
                    initial_ack = "ignored"
                elif is_staff:
                    initial_ack = "staff_msg"
                else:
                    initial_ack = "unread"

                cur = conn.execute(
                    """INSERT OR IGNORE INTO wa_messages (
                           wa_message_id, chat_jid, chat_title, is_group,
                           sender_jid, sender_phone, sender_name, direction,
                           msg_type, body, ngnc_domain, issue_category, category_label,
                           extracted_ids, extracted_meta, is_resolution,
                           quoted_wa_message_id, is_staff_sender, staff_sender_id, ack_status,
                           msg_timestamp, created_at
                       ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        wa_id,
                        chat_jid,
                        chat_title,
                        is_group,
                        sender_jid,
                        sender_phone,
                        sender_name,
                        direction,
                        msg_type,
                        body,
                        domain,
                        cat,
                        cat_lbl,
                        _json.dumps(ids, ensure_ascii=False),
                        _json.dumps(meta, ensure_ascii=False),
                        1 if is_res else 0,
                        quoted_id,
                        is_staff,
                        staff_id,
                        initial_ack,
                        ts,
                        created_str,
                    ),
                )
                if cur.rowcount > 0:
                    inserted += 1
                    if is_staff and gtag != "ignored" and domain != "ignored":
                        is_solve = _is_staff_solve_text(body) or is_res
                        target = _find_target_outside_msg(
                            conn,
                            chat_jid,
                            quoted_wa_id=quoted_id,
                            extracted_ids=ids,
                            ref_ts=ts,
                            is_solve=is_solve,
                            body=body,
                        )
                        if target:
                            actor_disp = (
                                matched_staff["name"]
                                if matched_staff
                                else (sender_name or "NGNC Desk")
                            )
                            _apply_staff_response_conn(
                                conn,
                                target,
                                actor_name=actor_disp,
                                actor_phone=sender_phone,
                                actor_staff_id=staff_id,
                                event_type="solve" if is_solve else "reply",
                                note=body,
                                event_ts=ts,
                                event_dt_str=created_str,
                                is_solve=is_solve,
                            )
    finally:
        conn.close()
    return inserted


def db_process_wa_events(events):
    """Process Baileys reaction events to move outside-staff unread messages -> acknowledged."""
    if not events:
        return {"processed": 0, "acked": 0}
    tz_bd = datetime.timezone(datetime.timedelta(hours=6))
    conn = get_whatsapp_db()
    processed = 0
    acked = 0
    try:
        with conn:
            _ensure_whatsapp_tables(conn)
            staff_lookup = _load_active_staff_lookup(conn)
            for ev in events:
                if str(ev.get("event_type") or "reaction") != "reaction":
                    continue
                target_wa_id = str(ev.get("target_wa_message_id") or "").strip()
                emoji = str(ev.get("emoji") or "").strip()
                chat_jid = str(ev.get("chat_jid") or "").strip()
                if not target_wa_id or not emoji:
                    continue
                target_row = conn.execute(
                    "SELECT * FROM wa_messages WHERE wa_message_id = ? LIMIT 1",
                    (target_wa_id,),
                ).fetchone()
                if not target_row:
                    continue
                target_dict = dict(target_row)
                if int(target_dict.get("is_staff_sender") or 0) == 1:
                    continue

                reactor_jid = str(ev.get("reactor_jid") or "").strip()
                reactor_phone = str(ev.get("reactor_phone") or "").strip()
                reactor_name = str(ev.get("reactor_name") or "").strip()
                ts = int(ev.get("event_timestamp") or 0)
                dt = datetime.datetime.fromtimestamp(ts, tz=tz_bd) if ts > 0 else get_local_now()
                if ts <= 0:
                    ts = int(dt.timestamp())
                dt_str = dt.strftime("%Y-%m-%d %H:%M:%S")

                matched_staff = _match_active_staff(reactor_phone, reactor_jid, reactor_name, staff_lookup, conn=conn)
                processed += 1
                if matched_staff:
                    updated = _apply_staff_response_conn(
                        conn,
                        target_dict,
                        actor_name=matched_staff["name"],
                        actor_phone=reactor_phone or matched_staff.get("phone_digits", ""),
                        actor_staff_id=matched_staff["id"],
                        event_type="reaction",
                        emoji=emoji,
                        note=f"Reacted {emoji}",
                        event_ts=ts,
                        event_dt_str=dt_str,
                        is_solve=False,
                    )
                    if updated:
                        acked += 1
                else:
                    # Log external reaction without changing unread SLA
                    conn.execute(
                        """INSERT OR IGNORE INTO wa_message_events (
                               target_msg_id, target_wa_message_id, chat_jid, event_type,
                               actor_is_staff, actor_staff_id, actor_name, actor_phone,
                               emoji, note, event_timestamp, created_at
                           ) VALUES (?, ?, ?, 'reaction', 0, 0, ?, ?, ?, ?, ?, ?)""",
                        (
                            int(target_dict["id"]),
                            target_wa_id,
                            chat_jid or str(target_dict.get("chat_jid") or ""),
                            reactor_name or reactor_phone or "Member",
                            reactor_phone,
                            emoji,
                            f"External reaction {emoji}",
                            ts,
                            dt_str,
                        ),
                    )
    finally:
        conn.close()
    return {"processed": processed, "acked": acked}


def db_set_wa_message_ack_status(msg_id, status, actor_name="NGNC Operator", note=""):
    allowed = ("unread", "acknowledged", "solved")
    status = str(status or "").strip().lower()
    if status not in allowed:
        raise ValueError(f"Invalid status '{status}'")
    now_dt = get_local_now()
    now_str = now_dt.strftime("%Y-%m-%d %H:%M:%S")
    now_ts = int(now_dt.timestamp())
    actor = str(actor_name or "NGNC Operator").strip()
    clean_note = str(note or "").strip()[:280]
    conn = get_whatsapp_db()
    try:
        with conn:
            _ensure_whatsapp_tables(conn)
            row = conn.execute("SELECT * FROM wa_messages WHERE id = ?", (int(msg_id),)).fetchone()
            if not row:
                return None
            d = dict(row)
            if status == "unread":
                conn.execute(
                    """UPDATE wa_messages
                       SET ack_status = 'unread', acked_by = '', acked_at = '', ack_type = '', ack_note = '',
                           solved_by = '', solved_at = '', solve_note = ''
                       WHERE id = ?""",
                    (int(msg_id),),
                )
            elif status == "acknowledged":
                acked_by = str(d.get("acked_by") or "").strip() or actor
                acked_at = str(d.get("acked_at") or "").strip() or now_str
                ack_type = str(d.get("ack_type") or "").strip() or "manual"
                ack_note = clean_note or str(d.get("ack_note") or "").strip() or "Acknowledged manually"
                conn.execute(
                    """UPDATE wa_messages
                       SET ack_status = 'acknowledged',
                           acked_by = ?, acked_at = ?, ack_type = ?, ack_note = ?,
                           solved_by = '', solved_at = '', solve_note = ''
                       WHERE id = ?""",
                    (acked_by, acked_at, ack_type, ack_note, int(msg_id)),
                )
                conn.execute(
                    """INSERT OR IGNORE INTO wa_message_events (
                           target_msg_id, target_wa_message_id, chat_jid, event_type,
                           actor_is_staff, actor_staff_id, actor_name, actor_phone,
                           emoji, note, event_timestamp, created_at
                       ) VALUES (?, ?, ?, 'manual_ack', 1, 0, ?, '', '', ?, ?, ?)""",
                    (int(msg_id), str(d.get("wa_message_id") or ""), str(d.get("chat_jid") or ""), actor, ack_note, now_ts, now_str),
                )
            else:
                _apply_staff_response_conn(
                    conn,
                    d,
                    actor_name=actor,
                    actor_phone="",
                    actor_staff_id=0,
                    event_type="manual_solve",
                    note=clean_note or "Solved manually from dashboard",
                    event_ts=now_ts,
                    event_dt_str=now_str,
                    is_solve=True,
                )
            updated = conn.execute("SELECT * FROM wa_messages WHERE id = ?", (int(msg_id),)).fetchone()
            return dict(updated) if updated else None
    finally:
        conn.close()


def db_get_wa_messages(
    domain="relevant",
    category="",
    chat_jid="",
    search="",
    hours=72,
    only_unlinked=False,
    tagged_only=False,
    only_outside=False,
    ack_status="",
    limit=150,
):
    import json as _json
    conn = get_whatsapp_db()
    try:
        _ensure_whatsapp_tables(conn)
        where = ["COALESCE(g.group_tag, 'unassigned') != 'ignored'", "m.ngnc_domain != 'ignored'"]
        params = []

        if tagged_only:
            where.append("COALESCE(g.group_tag, 'unassigned') IN ('installation', 'troubleshoot', 'both', 'sat')")

        if only_outside:
            where.append("COALESCE(m.is_staff_sender, 0) = 0")

        ack_val = str(ack_status or "").strip().lower()
        if ack_val in ("unread", "acknowledged", "solved", "staff_msg"):
            where.append("COALESCE(m.ack_status, 'unread') = ?")
            params.append(ack_val)
            if ack_val != "staff_msg":
                where.append("COALESCE(m.is_staff_sender, 0) = 0")
        elif ack_val == "open":
            where.append("COALESCE(m.is_staff_sender, 0) = 0 AND COALESCE(m.ack_status, 'unread') IN ('unread', 'acknowledged')")

        if hours and int(hours) > 0:
            cutoff_ts = int((get_local_now() - datetime.timedelta(hours=int(hours))).timestamp())
            where.append("m.msg_timestamp >= ?")
            params.append(cutoff_ts)

        if domain == "relevant":
            if only_outside:
                where.append("(m.ngnc_domain IN ('installation', 'troubleshoot', 'sat') OR COALESCE(g.group_tag, '') IN ('installation', 'troubleshoot', 'sat', 'both'))")
            else:
                where.append("m.ngnc_domain IN ('installation', 'troubleshoot', 'sat')")
        elif domain == "sat":
            where.append("(m.ngnc_domain = 'sat' OR COALESCE(g.group_tag, '') = 'sat')")
            if not only_outside:
                where.append("m.ngnc_domain IN ('installation', 'troubleshoot', 'sat')")
        elif domain == "installation":
            if only_outside:
                where.append("(m.ngnc_domain = 'installation' OR COALESCE(g.group_tag, '') = 'installation')")
            else:
                where.append("m.ngnc_domain = 'installation'")
        elif domain == "troubleshoot":
            if only_outside:
                where.append("(m.ngnc_domain = 'troubleshoot' OR COALESCE(g.group_tag, '') = 'troubleshoot')")
            else:
                where.append("m.ngnc_domain = 'troubleshoot'")
        elif domain == "general":
            where.append("m.ngnc_domain = 'general'")

        if category:
            where.append("m.issue_category = ?")
            params.append(category)
        if chat_jid:
            where.append("m.chat_jid = ?")
            params.append(chat_jid)
        if only_unlinked:
            where.append("(m.linked_task_id IS NULL OR m.linked_task_id = '')")
        if search:
            q = f"%{search.strip()}%"
            where.append("(m.body LIKE ? OR m.chat_title LIKE ? OR m.sender_name LIKE ? OR m.sender_phone LIKE ? OR m.extracted_ids LIKE ? OR COALESCE(m.acked_by, '') LIKE ? OR COALESCE(m.solved_by, '') LIKE ?)")
            params.extend([q, q, q, q, q, q, q])

        lim = max(1, min(500, int(limit or 150)))
        params.append(lim)
        sql = f"""
            SELECT m.*,
                   COALESCE(g.group_tag, 'unassigned') AS group_tag,
                   COALESCE(s.name, '') AS staff_name,
                   COALESCE(s.designation, '') AS staff_designation,
                   COALESCE(s.employee_code, '') AS staff_emp_code
            FROM wa_messages m
            LEFT JOIN wa_groups g ON g.jid = m.chat_jid
            LEFT JOIN wa_staff s ON (
                (COALESCE(m.staff_sender_id, 0) > 0 AND s.id = m.staff_sender_id)
                OR (COALESCE(m.staff_sender_id, 0) = 0 AND m.sender_phone != '' AND s.phone_digits = CASE
                    WHEN m.sender_phone LIKE '0%' THEN '88' || m.sender_phone
                    ELSE m.sender_phone
                END)
                OR (COALESCE(m.staff_sender_id, 0) = 0 AND m.sender_jid != '' AND LOWER(COALESCE(s.wa_lid, '')) = LOWER(m.sender_jid))
            )
            WHERE {' AND '.join(where)}
            ORDER BY m.msg_timestamp DESC, m.id DESC
            LIMIT ?
        """
        rows = conn.execute(sql, params).fetchall()
        msg_ids = [int(r["id"]) for r in rows]
        events_by_msg = {}
        if msg_ids:
            ep = ",".join("?" for _ in msg_ids)
            ev_rows = conn.execute(
                f"""SELECT * FROM wa_message_events
                    WHERE target_msg_id IN ({ep})
                    ORDER BY event_timestamp ASC, id ASC""",
                msg_ids,
            ).fetchall()
            for er in ev_rows:
                events_by_msg.setdefault(int(er["target_msg_id"]), []).append(dict(er))

        out = []
        for r in rows:
            d = dict(r)
            try:
                d["extracted_ids"] = _json.loads(d.get("extracted_ids") or "[]")
            except Exception:
                d["extracted_ids"] = []
            try:
                d["extracted_meta"] = _json.loads(d.get("extracted_meta") or "{}")
            except Exception:
                d["extracted_meta"] = {}
            d["events"] = events_by_msg.get(int(d["id"]), [])
            out.append(d)
        return out
    finally:
        conn.close()


def db_get_wa_message_by_id(msg_id):
    import json as _json
    conn = get_whatsapp_db()
    try:
        _ensure_whatsapp_tables(conn)
        r = conn.execute("SELECT * FROM wa_messages WHERE id = ?", (int(msg_id),)).fetchone()
        if not r:
            return None
        d = dict(r)
        try:
            d["extracted_ids"] = _json.loads(d.get("extracted_ids") or "[]")
        except Exception:
            d["extracted_ids"] = []
        try:
            d["extracted_meta"] = _json.loads(d.get("extracted_meta") or "{}")
        except Exception:
            d["extracted_meta"] = {}
        return d
    finally:
        conn.close()


def db_link_wa_message_task(msg_id, task_id):
    conn = get_whatsapp_db()
    try:
        with conn:
            _ensure_whatsapp_tables(conn)
            conn.execute("UPDATE wa_messages SET linked_task_id = ? WHERE id = ?", (str(task_id), int(msg_id)))
    finally:
        conn.close()


def db_get_wa_stats():
    today_prefix = get_local_now().strftime("%Y-%m-%d")
    conn = get_whatsapp_db()
    try:
        _ensure_whatsapp_tables(conn)
        tracked_cond = "(m.ngnc_domain IN ('installation','troubleshoot','sat') OR COALESCE(g.group_tag, '') IN ('installation','troubleshoot','sat','both'))"
        outside_unread = f"COALESCE(m.is_staff_sender, 0) = 0 AND COALESCE(m.ack_status, 'unread') = 'unread' AND {tracked_cond}"
        row = conn.execute(
            f"""SELECT
                   COUNT(*) AS total_all,
                   SUM(CASE WHEN m.created_at LIKE ? AND m.ngnc_domain IN ('installation','troubleshoot','sat') THEN 1 ELSE 0 END) AS today_relevant,
                   SUM(CASE WHEN m.created_at LIKE ? AND m.ngnc_domain = 'installation' THEN 1 ELSE 0 END) AS today_installation,
                   SUM(CASE WHEN m.created_at LIKE ? AND m.ngnc_domain = 'troubleshoot' THEN 1 ELSE 0 END) AS today_troubleshoot,
                   SUM(CASE WHEN m.created_at LIKE ? AND (m.ngnc_domain = 'sat' OR COALESCE(g.group_tag, '') = 'sat') AND m.ngnc_domain IN ('installation','troubleshoot','sat') THEN 1 ELSE 0 END) AS today_sat,
                   SUM(CASE WHEN COALESCE(m.is_staff_sender, 0) = 0 AND m.ngnc_domain IN ('installation','troubleshoot','sat') AND (m.linked_task_id IS NULL OR m.linked_task_id = '') AND m.is_resolution = 0 THEN 1 ELSE 0 END) AS unlinked_actionable,
                   SUM(CASE WHEN COALESCE(m.is_staff_sender, 0) = 0 AND {tracked_cond} THEN 1 ELSE 0 END) AS outside_total,
                   SUM(CASE WHEN {outside_unread} THEN 1 ELSE 0 END) AS unread_count,
                   SUM(CASE WHEN COALESCE(m.is_staff_sender, 0) = 0 AND COALESCE(m.ack_status, 'unread') = 'acknowledged' AND {tracked_cond} THEN 1 ELSE 0 END) AS acknowledged_count,
                   SUM(CASE WHEN COALESCE(m.is_staff_sender, 0) = 0 AND COALESCE(m.ack_status, 'unread') = 'solved' AND {tracked_cond} THEN 1 ELSE 0 END) AS solved_count,
                   SUM(CASE WHEN COALESCE(m.is_staff_sender, 0) = 0 AND COALESCE(m.ack_status, 'unread') = 'unread' AND (m.ngnc_domain = 'installation' OR COALESCE(g.group_tag, '') = 'installation') THEN 1 ELSE 0 END) AS unread_installation,
                   SUM(CASE WHEN COALESCE(m.is_staff_sender, 0) = 0 AND COALESCE(m.ack_status, 'unread') = 'unread' AND (m.ngnc_domain = 'troubleshoot' OR COALESCE(g.group_tag, '') = 'troubleshoot') THEN 1 ELSE 0 END) AS unread_troubleshoot,
                   SUM(CASE WHEN COALESCE(m.is_staff_sender, 0) = 0 AND COALESCE(m.ack_status, 'unread') = 'unread' AND (m.ngnc_domain = 'sat' OR COALESCE(g.group_tag, '') = 'sat') THEN 1 ELSE 0 END) AS unread_sat
               FROM wa_messages m
               LEFT JOIN wa_groups g ON g.jid = m.chat_jid
               WHERE m.ngnc_domain != 'ignored' AND COALESCE(g.group_tag, 'unassigned') != 'ignored'""",
            (f"{today_prefix}%", f"{today_prefix}%", f"{today_prefix}%", f"{today_prefix}%"),
        ).fetchone()
        g_row = conn.execute(
            """SELECT
                   COUNT(*) AS total_groups,
                   SUM(CASE WHEN group_tag IN ('installation','troubleshoot','both','sat') THEN 1 ELSE 0 END) AS tagged_groups
               FROM wa_groups"""
        ).fetchone()
        s_row = conn.execute(
            """SELECT
                   COUNT(*) AS total_staff,
                   SUM(CASE WHEN is_active = 1 THEN 1 ELSE 0 END) AS active_staff,
                   SUM(CASE WHEN team_slug = 'ngnc_engineer' AND is_active = 1 THEN 1 ELSE 0 END) AS ngnc_engineers
               FROM wa_staff"""
        ).fetchone()
        return {
            "total_all": int(row["total_all"] or 0),
            "today_relevant": int(row["today_relevant"] or 0),
            "today_installation": int(row["today_installation"] or 0),
            "today_troubleshoot": int(row["today_troubleshoot"] or 0),
            "today_sat": int(row["today_sat"] or 0),
            "unlinked_actionable": int(row["unlinked_actionable"] or 0),
            "outside_total": int(row["outside_total"] or 0),
            "unread_count": int(row["unread_count"] or 0),
            "acknowledged_count": int(row["acknowledged_count"] or 0),
            "solved_count": int(row["solved_count"] or 0),
            "unread_installation": int(row["unread_installation"] or 0),
            "unread_troubleshoot": int(row["unread_troubleshoot"] or 0),
            "unread_sat": int(row["unread_sat"] or 0),
            "total_groups": int(g_row["total_groups"] or 0),
            "tagged_groups": int(g_row["tagged_groups"] or 0),
            "total_staff": int(s_row["total_staff"] or 0),
            "active_staff": int(s_row["active_staff"] or 0),
            "ngnc_engineers": int(s_row["ngnc_engineers"] or 0),
        }
    finally:
        conn.close()


def db_reclassify_wa_group_messages(chat_jid, classifier_fn):
    import json as _json
    conn = get_whatsapp_db()
    try:
        with conn:
            _ensure_whatsapp_tables(conn)
            g_row = conn.execute("SELECT group_tag FROM wa_groups WHERE jid = ?", (chat_jid,)).fetchone()
            gtag = g_row["group_tag"] if g_row else "unassigned"
            rows = conn.execute(
                "SELECT id, body, direction FROM wa_messages WHERE chat_jid = ?", (chat_jid,)
            ).fetchall()
            for r in rows:
                if gtag == "ignored":
                    domain, cat, cat_lbl, is_res, ids, meta = ("ignored", "ignored", "Ignored Group", False, [], {})
                else:
                    cls = classifier_fn(r["body"], group_tag=gtag, direction=r["direction"])
                    domain = cls["ngnc_domain"]
                    cat = cls["category"]
                    cat_lbl = cls["category_label"]
                    is_res = bool(cls["is_resolution"])
                    ids = cls["extracted_ids"]
                    meta = cls["meta"]
                conn.execute(
                    """UPDATE wa_messages
                       SET ngnc_domain = ?, issue_category = ?, category_label = ?,
                           extracted_ids = ?, extracted_meta = ?, is_resolution = ?
                       WHERE id = ?""",
                    (
                        domain,
                        cat,
                        cat_lbl,
                        _json.dumps(ids, ensure_ascii=False),
                        _json.dumps(meta, ensure_ascii=False),
                        1 if is_res else 0,
                        r["id"],
                    ),
                )
    finally:
        conn.close()


def db_get_wa_teams():
    conn = get_whatsapp_db()
    try:
        _ensure_whatsapp_tables(conn)
        rows = conn.execute(
            """SELECT t.slug, t.name, t.sort_order,
                      COUNT(s.id) AS total_count,
                      SUM(CASE WHEN s.is_active = 1 THEN 1 ELSE 0 END) AS active_count
               FROM wa_staff_teams t
               LEFT JOIN wa_staff s ON s.team_slug = t.slug
               GROUP BY t.slug, t.name, t.sort_order
               ORDER BY t.sort_order ASC, t.name ASC"""
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["total_count"] = int(d.get("total_count") or 0)
            d["active_count"] = int(d.get("active_count") or 0)
            out.append(d)
        return out
    finally:
        conn.close()


def db_get_wa_staff(team_slug="", active_only=False, search=""):
    conn = get_whatsapp_db()
    try:
        _ensure_whatsapp_tables(conn)
        where = []
        params = []
        if team_slug:
            where.append("s.team_slug = ?")
            params.append(team_slug.strip())
        if active_only:
            where.append("s.is_active = 1")
        if search and search.strip():
            q = f"%{search.strip()}%"
            where.append("(s.name LIKE ? OR s.designation LIKE ? OR s.employee_code LIKE ? OR s.phone LIKE ? OR s.phone_digits LIKE ?)")
            params.extend([q, q, q, q, q])
        clause = ("WHERE " + " AND ".join(where)) if where else ""
        rows = conn.execute(
            f"""SELECT s.*, COALESCE(t.name, s.team_slug) AS team_name, COALESCE(t.sort_order, 999) AS team_sort
                FROM wa_staff s
                LEFT JOIN wa_staff_teams t ON t.slug = s.team_slug
                {clause}
                ORDER BY team_sort ASC, s.name COLLATE NOCASE ASC""",
            params,
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["is_active"] = bool(d.get("is_active"))
            out.append(d)
        return out
    finally:
        conn.close()


def db_create_wa_staff(name, phone, designation="", employee_code="", team_slug="ngnc_engineer", notes=""):
    name = str(name or "").strip()
    if not name:
        raise ValueError("Full name is required.")
    digits, wa_jid = normalize_wa_phone(phone)
    if not digits:
        raise ValueError("Valid WhatsApp phone number is required.")
    now_str = get_local_now().strftime("%Y-%m-%d %H:%M:%S")
    team_slug = (team_slug or "ngnc_engineer").strip() or "ngnc_engineer"
    conn = get_whatsapp_db()
    try:
        with conn:
            _ensure_whatsapp_tables(conn)
            dup = conn.execute("SELECT id FROM wa_staff WHERE phone_digits = ?", (digits,)).fetchone()
            if dup:
                raise KeyError("phone_already_registered")
            cur = conn.execute(
                """INSERT INTO wa_staff
                   (name, designation, phone, phone_digits, wa_jid, employee_code, team_slug, is_active, notes, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?)""",
                (
                    name,
                    str(designation or "").strip(),
                    str(phone or "").strip(),
                    digits,
                    wa_jid,
                    str(employee_code or "").strip().upper(),
                    team_slug,
                    str(notes or "").strip(),
                    now_str,
                ),
            )
            new_id = cur.lastrowid
            row = conn.execute(
                """SELECT s.*, COALESCE(t.name, s.team_slug) AS team_name
                   FROM wa_staff s LEFT JOIN wa_staff_teams t ON t.slug = s.team_slug WHERE s.id = ?""",
                (new_id,),
            ).fetchone()
            res = dict(row)
            res["is_active"] = bool(res["is_active"])
            return res
    finally:
        conn.close()


def db_update_wa_staff(staff_id, data):
    now_str = get_local_now().strftime("%Y-%m-%d %H:%M:%S")
    conn = get_whatsapp_db()
    try:
        with conn:
            _ensure_whatsapp_tables(conn)
            cur = conn.execute("SELECT * FROM wa_staff WHERE id = ?", (int(staff_id),)).fetchone()
            if not cur:
                return None
            name = str(data["name"]).strip() if "name" in data and str(data["name"]).strip() else cur["name"]
            desig = str(data["designation"]).strip() if "designation" in data else cur["designation"]
            emp = str(data["employee_code"]).strip().upper() if "employee_code" in data else cur["employee_code"]
            team_slug = (str(data["team_slug"]).strip() or cur["team_slug"]) if "team_slug" in data else cur["team_slug"]
            notes = str(data["notes"]).strip() if "notes" in data else cur["notes"]
            is_active = (1 if bool(data["is_active"]) else 0) if "is_active" in data else cur["is_active"]
            phone = cur["phone"]
            digits = cur["phone_digits"]
            wa_jid = cur["wa_jid"]
            if "phone" in data and str(data["phone"]).strip():
                new_digits, new_jid = normalize_wa_phone(data["phone"])
                if not new_digits:
                    raise ValueError("Valid WhatsApp phone number is required.")
                dup = conn.execute(
                    "SELECT id FROM wa_staff WHERE phone_digits = ? AND id != ?", (new_digits, int(staff_id))
                ).fetchone()
                if dup:
                    raise KeyError("phone_already_registered")
                phone = str(data["phone"]).strip()
                digits = new_digits
                wa_jid = new_jid
            conn.execute(
                """UPDATE wa_staff
                   SET name = ?, designation = ?, phone = ?, phone_digits = ?, wa_jid = ?,
                       employee_code = ?, team_slug = ?, is_active = ?, notes = ?, updated_at = ?
                   WHERE id = ?""",
                (name, desig, phone, digits, wa_jid, emp, team_slug, is_active, notes, now_str, int(staff_id)),
            )
            row = conn.execute(
                """SELECT s.*, COALESCE(t.name, s.team_slug) AS team_name
                   FROM wa_staff s LEFT JOIN wa_staff_teams t ON t.slug = s.team_slug WHERE s.id = ?""",
                (int(staff_id),),
            ).fetchone()
            res = dict(row)
            res["is_active"] = bool(res["is_active"])
            return res
    finally:
        conn.close()


def db_delete_wa_staff(staff_id):
    conn = get_whatsapp_db()
    try:
        with conn:
            _ensure_whatsapp_tables(conn)
            cur = conn.execute("DELETE FROM wa_staff WHERE id = ?", (int(staff_id),))
            return cur.rowcount > 0
    finally:
        conn.close()


def db_get_wa_staff_report(days=7):
    days = max(1, min(90, int(days or 7)))
    cutoff_ts = int((get_local_now() - datetime.timedelta(days=days)).timestamp())
    conn = get_whatsapp_db()
    try:
        _ensure_whatsapp_tables(conn)
        norm_expr = "CASE WHEN m.sender_phone LIKE '0%' THEN '88' || m.sender_phone ELSE m.sender_phone END"
        activity_rows = conn.execute(
            f"""SELECT s.id, s.name, s.designation, s.employee_code, s.phone_digits,
                       COALESCE(t.name, s.team_slug) AS team_name,
                       COUNT(*) AS messages,
                       COUNT(DISTINCT m.chat_jid) AS groups_active_in,
                       MAX(m.created_at) AS last_message_at
                FROM wa_messages m
                JOIN wa_staff s ON s.phone_digits = ({norm_expr})
                LEFT JOIN wa_staff_teams t ON t.slug = s.team_slug
                WHERE m.direction = 'in' AND m.msg_timestamp >= ? AND m.ngnc_domain != 'ignored'
                GROUP BY s.id, s.name, s.designation, s.employee_code, s.phone_digits, team_name
                ORDER BY messages DESC, s.name ASC""",
            (cutoff_ts,),
        ).fetchall()

        unmatched_rows = conn.execute(
            f"""SELECT COALESCE(NULLIF(m.sender_phone, ''), m.sender_jid) AS sender_id,
                       MAX(m.sender_name) AS sender_name,
                       COUNT(*) AS messages,
                       MAX(m.created_at) AS last_seen
                FROM wa_messages m
                LEFT JOIN wa_staff s ON s.phone_digits = ({norm_expr})
                WHERE m.direction = 'in'
                  AND m.msg_timestamp >= ?
                  AND m.ngnc_domain != 'ignored'
                  AND s.id IS NULL
                  AND COALESCE(NULLIF(m.sender_phone, ''), m.sender_jid, '') != ''
                GROUP BY sender_id
                ORDER BY messages DESC
                LIMIT 30""",
            (cutoff_ts,),
        ).fetchall()

        return {
            "days": days,
            "activity": [dict(r) for r in activity_rows],
            "unmatched": [dict(r) for r in unmatched_rows],
        }
    finally:
        conn.close()





