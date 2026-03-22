# services/attendance.py

"""
Attendance Utilities
Provides file system path generation and direct data writing utilities for managing 
biometric verification snapshots during the attendance recording process.
"""

import os
from datetime import datetime
from core.database import conn_attendance
from core.utils import ensure_dir
from config.settings import PHOTOS_DIR

def verify_shot_path(emp_id: str, name: str, action: str) -> str:
    """Constructs a deterministic, timestamped file path for a verification snapshot within the day's directory."""
    day = datetime.now().strftime("%Y/%B/%d")
    fname = f"{emp_id}_{name}_{action}_{datetime.now().strftime('%I-%M-%S%p')}.jpg"
    return str(PHOTOS_DIR / "verify_shots" / day / fname)

def save_bytes(path: str, data: bytes):
    """Writes binary data to disk, ensuring all parent directories exist prior to the write operation."""
    ensure_dir(path)
    open(path, "wb").write(data)

def unblock_all_next_day():
    """Resets the daily security blocklist during nightly maintenance routines."""
    with conn_attendance() as c:
        c.execute("DELETE FROM blocked_today")
        c.commit()
