#services\security.py

from datetime import datetime
from core.database import conn_security
def log_security_event(person_label, category, duration_sec, snapshot_path, event_type, emailed=False, email_msg_id=None):
    row=(datetime.now().isoformat(), person_label, category, duration_sec, snapshot_path, event_type, int(emailed), email_msg_id)
    with conn_security() as c:
        c.execute("""INSERT INTO security_events (event_time_iso, person_label, category, duration_sec, snapshot_path, event_type, emailed, email_msg_id)
                     VALUES (?, ?, ?, ?, ?, ?, ?, ?)""", row)
        c.commit()
