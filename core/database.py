# core/database.py

import os
import re
import sqlite3
import json
import pickle
import cv2
import numpy as np
from datetime import datetime, timedelta
from contextlib import contextmanager
from config.settings import (
    ATTENDANCE_DB, REGISTRY_DB, SECURITY_DB, AUDIT_DB, 
    DEFAULT_CONFIG, PHOTOS_DIR
)

# --- SQLite Custom Type Adapters ---
# SQLite does not natively support numpy arrays (which we use for face embeddings).
# This adapter tells SQLite to serialize (pickle) numpy arrays into binary data (BLOB) before saving.
def _adapt_array(arr): return pickle.dumps(arr)
sqlite3.register_adapter(np.ndarray, _adapt_array)

# --- Database Query Execution Helper ---
# A simple utility to execute a raw SQL command and immediately commit the transaction.
def _mk(conn, sql): conn.execute(sql); conn.commit()

# --- Connection Management ---
def get_db_connection(db_path):
    """
    Creates and configures a robust SQLite connection.
    - timeout=30.0: Prevents "database is locked" errors during heavy concurrent reads/writes by waiting.
    - check_same_thread=False: Allows different threads (like the camera loop and UI) to share the connection.
    - WAL Mode: Write-Ahead Logging is enabled for significantly better concurrency and performance.
    """
    conn = sqlite3.connect(db_path, timeout=30.0, check_same_thread=False)
    conn.execute("PRAGMA journal_mode=WAL;")
    return conn

# --- Context Managers for Safe Database Access ---
# These ensure that database connections are properly acquired and automatically closed 
# after the block of code executes, preventing resource leaks.

@contextmanager
def conn_registry():
    conn = get_db_connection(REGISTRY_DB)
    try: yield conn
    finally: conn.close()

@contextmanager
def conn_attendance():
    conn = get_db_connection(ATTENDANCE_DB)
    try: yield conn
    finally: conn.close()

@contextmanager
def conn_security():
    conn = get_db_connection(SECURITY_DB)
    try: yield conn
    finally: conn.close()

@contextmanager
def conn_audit():
    conn = get_db_connection(AUDIT_DB)
    try: yield conn
    finally: conn.close()

# --- Database Initialization ---
def init_all():
    """
    Initializes the database schema. It creates the necessary tables and indexes 
    for the face registry, attendance logs, and security events if they do not exist.
    """
    # 1. Initialize Faces Registry DB (Stores user profiles and face embeddings)
    with get_db_connection(REGISTRY_DB) as c:
        _mk(c, '''CREATE TABLE IF NOT EXISTS faces_registry (
                    person_id TEXT PRIMARY KEY,
                    label TEXT,
                    category TEXT,
                    embedding BLOB,
                    sample_paths TEXT,
                    created_at TEXT,
                    last_seen_at TEXT,
                    updated_at TEXT,
                    deleted_at TEXT)''')
        # Index on category for faster filtering (e.g., fetching only 'known' faces)
        _mk(c, 'CREATE INDEX IF NOT EXISTS idx_category ON faces_registry (category)')
        c.execute("PRAGMA journal_mode=WAL;")
    
    # 2. Initialize Attendance DB (Stores daily entry/exit logs)
    with get_db_connection(ATTENDANCE_DB) as c:
        _mk(c, '''CREATE TABLE IF NOT EXISTS attendance (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT,
                    date TEXT,
                    action TEXT,
                    status TEXT,
                    emp_id TEXT,
                    name TEXT,
                    method TEXT,
                    attempts INTEGER,
                    photo_path TEXT,
                    notes TEXT)''')
        c.execute("PRAGMA journal_mode=WAL;")
    
    # 3. Initialize Security DB (Stores restricted/blocked users for the day)
    with get_db_connection(SECURITY_DB) as c:
        _mk(c, '''CREATE TABLE IF NOT EXISTS daily_blocks (
                    date TEXT,
                    emp_id TEXT,
                    blocked_at TEXT,
                    PRIMARY KEY (date, emp_id))''')
        c.execute("PRAGMA journal_mode=WAL;")

    # Attempt to run initial sync functions if available in the services module
    try:
        from services.face_registry import sync_known_faces_to_db, sync_suspicious_faces_to_db, sync_unknown_faces_to_db
    except Exception: pass

# --- Helper: Lazy Load Face App ---
# Imports the main face app logic only when needed to prevent circular import issues on startup.
def _get_face_app_lazy():
    try:
        from core.face_id import get_face_app
        return get_face_app()
    except ImportError:
        return None

# --- Auto ID Generation Logic ---
def get_next_clean_id(category: str) -> str:
    """
    Automatically generates the next sequential ID for a new person based on their category.
    It scans the database for existing IDs, extracts the highest number using Regex, and increments it.
    Example output: EMP001_, EMP002_ for knowns, or Unknown_1, Unknown_2 for unknowns.
    """
    prefix_map = {'known': 'EMP', 'suspicious': 'Suspicious', 'unknown': 'Unknown'}
    prefix = prefix_map.get(category, 'User')
    max_id = 0
    
    try:
        with conn_registry() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT label FROM faces_registry WHERE category=? AND deleted_at IS NULL", (category,))
            rows = cursor.fetchall()
            
            # Parse existing labels to find the highest numerical value
            for r in rows:
                label = r[0]
                match = re.search(rf'{prefix}[_|-]?(\d+)', label, re.IGNORECASE)
                if match:
                    try:
                        num = int(match.group(1))
                        if num > max_id: max_id = num
                    except: pass
    except: pass
    
    next_num = max_id + 1
    # Format the ID with leading zeros for employees
    if category == 'known': return f"EMP{next_num:03d}_"
    else: return f"{prefix}_{next_num}"

def get_next_id(category: str) -> str: return get_next_clean_id(category)

# --- Core Database Operations ---

def add_face_encoding(person_id: str, label: str, category: str, encoding: np.ndarray, sample_path: str = None):
    """
    Saves or updates a person's profile and their facial embedding in the registry.
    The embedding (numpy array) is pickled into binary format before insertion.
    Uses INSERT OR REPLACE to handle both new registrations and updates.
    """
    now_iso = datetime.now().isoformat()
    if not isinstance(encoding, np.ndarray) or encoding.shape[-1] != 512: return
    
    try:
        pickled_emb = pickle.dumps(encoding)
        sample_paths_json = json.dumps([sample_path] if sample_path else [])
        
        with conn_registry() as conn:
            conn.execute("""INSERT OR REPLACE INTO faces_registry 
                            (person_id, label, category, embedding, sample_paths, created_at, updated_at, deleted_at) 
                            VALUES (?, ?, ?, ?, ?, ?, ?, NULL)""", 
                            (person_id, label, category, pickled_emb, sample_paths_json, now_iso, now_iso))
            conn.commit()
    except Exception as e: print(f"DB Error: {e}")

def get_all_encodings() -> list:
    """
    Retrieves all active (non-deleted) face embeddings from the database.
    It unpacks the binary BLOB data back into 512-dimensional numpy arrays 
    so the face recognition system (FAISS/Indexer) can process them.
    """
    encs = []
    try:
        with conn_registry() as conn:
            cursor = conn.cursor() 
            cursor.execute("""SELECT person_id, label, embedding, category FROM faces_registry WHERE deleted_at IS NULL""")
            
            for pid, label, blob, cat in cursor.fetchall(): 
                if not blob: continue
                try:
                    # Deserialize binary blob to numpy array
                    emb = pickle.loads(blob)
                    if isinstance(emb, np.ndarray) and emb.shape[-1] == 512:
                        encs.append({"person_id": pid, "label": label, "encoding": emb, "category": cat})
                except: pass
    except: pass
    return encs

# --- Event Cooldown and Logging ---

def should_log_event_with_cooldown(emp_id: str, minutes: int = 60) -> bool:
    """
    Anti-spam mechanism for database logs.
    If an unknown/suspicious person is continuously lingering in front of the camera,
    this prevents writing redundant entries to the DB within the specified cooldown period.
    """
    if not emp_id: return True
    target = str(emp_id).strip()
    target_lower = target.lower()
    
    # Cooldown only applies to unknown or suspicious categories
    if not (target_lower.startswith("unknown") or target_lower.startswith("suspicious")):
        return True

    try:
        with conn_attendance() as conn:
            # Fetch the most recent log for this person
            cursor = conn.execute(
                "SELECT timestamp FROM attendance WHERE emp_id = ? ORDER BY id DESC LIMIT 1", 
                (target,)
            )
            row = cursor.fetchone()
            if row is None: return True # First time seeing them
            
            # Check if the time difference exceeds the cooldown limit
            last_log_str = row[0]
            try:
                last_log_dt = datetime.fromisoformat(last_log_str)
                time_diff = datetime.now() - last_log_dt
                if time_diff < timedelta(minutes=minutes): return False
            except ValueError: return True
            return True
    except Exception as e:
        print(f"Cooldown Check Error: {e}")
        return True

def log_attendance(action, status, emp_id, name, method, attempts, photo_path, notes, config):
    """
    Records an attendance event (check-in, check-out, or access denied) into the database.
    Converts complex objects like 'notes' into JSON strings before saving.
    """
    now = datetime.now()
    photo_path_str = str(photo_path) if photo_path else None
    if isinstance(notes, dict): notes_str = json.dumps(notes)
    else: notes_str = str(notes)

    try:
        with conn_attendance() as conn:
            conn.execute("INSERT INTO attendance (timestamp, date, action, status, emp_id, name, method, attempts, photo_path, notes) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", 
                         (now.isoformat(), now.strftime("%Y-%m-%d"), action, status, emp_id, name, method, attempts, photo_path_str, notes_str))
            conn.commit()
    except Exception as e:
        print(f"Log Error: {e}")

# --- Admin Manual Overrides ---
# These functions are triggered via the Admin Dashboard to correct system mistakes.

def manual_add_exit_log(emp_id, date_str, time_str, note="Manual Exit"):
    """Manually creates an exit record if an employee forgot to punch out."""
    try:
        full_timestamp = f"{date_str}T{time_str}:00"
        with conn_attendance() as conn:
            conn.execute("""
                INSERT INTO attendance (timestamp, date, action, status, emp_id, name, method, attempts, photo_path, notes)
                VALUES (?, ?, 'exit', 'success', ?, ?, 'manual', 1, NULL, ?)
            """, (full_timestamp, date_str, emp_id, emp_id, json.dumps({"message": note, "source": "Admin Manual Fix"})))
            conn.commit()
        return True
    except Exception as e:
        print(f"Manual Exit Error: {e}"); return False

def manual_mark_absent(emp_id, date_str):
    """Manually revokes an attendance entry and marks it as unknown/absent."""
    try:
        with conn_attendance() as conn:
            conn.execute("""
                UPDATE attendance 
                SET status='unknown', notes=? 
                WHERE emp_id=? AND date=? AND action='entry'
            """, (json.dumps({"message": "Marked Absent by Admin", "source": "Manual Override"}), emp_id, date_str))
            conn.commit()
        return True
    except Exception as e:
        print(f"Manual Absent Error: {e}"); return False

# --- Data Privacy / PII Management ---

def delete_logs_by_id(emp_id):
    """
    Permanently deletes all attendance and security logs associated with a specific user.
    Useful for GDPR compliance or when an employee leaves the company.
    """
    deleted_count = 0
    try:
        with conn_attendance() as conn:
            cursor = conn.execute("DELETE FROM attendance WHERE emp_id=?", (emp_id,))
            deleted_count += cursor.rowcount
            conn.commit()
        with conn_security() as conn:
            conn.execute("DELETE FROM daily_blocks WHERE emp_id=?", (emp_id,))
            conn.commit()
        print(f"[PII] Deleted logs for {emp_id}")
    except Exception as e:
        print(f"Error deleting logs for {emp_id}: {e}")
    return deleted_count

# --- Utility and State Check Functions ---

def get_all_known_personnel() -> list:
    """Returns a list of all registered employees, formatting their IDs into clean names."""
    personnel = []
    try:
        with conn_registry() as conn:
            for r in conn.execute("SELECT label FROM faces_registry WHERE category='known' AND deleted_at IS NULL").fetchall():
                label = r[0]
                # Extract real name if the format is EMPXXX_Name
                match = re.search(r'EMP\d+[-_](.*)', label)
                clean_name = match.group(1).strip() if match and match.group(1) else label
                personnel.append({"ID": label, "Name": clean_name})
    except: pass
    return personnel

def block_user_today(emp_id):
    """Registers a user in the daily blocklist to prevent further access attempts today."""
    now = datetime.now()
    try:
        with conn_security() as conn:
            conn.execute("INSERT OR IGNORE INTO daily_blocks (date, emp_id, blocked_at) VALUES (?, ?, ?)", 
                         (now.strftime("%Y-%m-%d"), emp_id, now.isoformat()))
            conn.commit()
    except Exception as e: print(f"Block Error: {e}")

def is_user_blocked_today(emp_id):
    """Checks if a user is currently on the daily security blocklist."""
    try:
        with conn_security() as conn:
            return conn.execute("SELECT 1 FROM daily_blocks WHERE date = ? AND emp_id = ?", 
                                (datetime.now().strftime("%Y-%m-%d"), emp_id)).fetchone() is not None
    except: return False

def has_user_logged_action_today(emp_id, action, config):
    """Checks if an employee has already checked in or checked out today to prevent duplicates."""
    try:
        with conn_attendance() as conn:
            return conn.execute("SELECT 1 FROM attendance WHERE date = ? AND emp_id = ? AND action = ? AND status = 'success' LIMIT 1", 
                                (datetime.now().strftime("%Y-%m-%d"), emp_id, action)).fetchone() is not None
    except: return False

# Placeholder functions for future implementations or external service syncs
def update_last_seen(person_id): pass
def sync_known_faces_to_db(): pass 
def sync_suspicious_faces_to_db(): pass
def sync_unknown_faces_to_db(): pass