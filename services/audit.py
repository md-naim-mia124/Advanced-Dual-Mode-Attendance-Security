# services/audit.py

"""
Audit Logging Subsystem
Maintains a cryptographically signed, append-only ledger of critical administrative 
actions (e.g., identity merging, deletions, metadata overrides) to ensure operational accountability.
"""

import hmac
import hashlib
import json
import os
from datetime import datetime
from core.database import conn_audit

def _init_audit_table():
    """Initializes the secure audit log table schema if it does not already exist."""
    try:
        with conn_audit() as c:
            c.execute("""
                CREATE TABLE IF NOT EXISTS audit_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    who TEXT,
                    role TEXT,
                    action TEXT,
                    from_label TEXT,
                    to_label TEXT,
                    time_iso TEXT,
                    signature TEXT
                )
            """)
            c.commit()
    except Exception as e:
        print(f"Audit Database Initialization Error: {e}")

def sign_log(payload: dict, secret: str) -> str:
    """Generates an HMAC-SHA256 signature for a specific JSON payload using the application secret."""
    msg = json.dumps(payload, sort_keys=True).encode()
    return hmac.new(secret.encode(), msg, hashlib.sha256).hexdigest()

def write_audit(who: str, role: str, action: str, from_label: str, to_label: str, secret: str) -> str:
    """Constructs a payload of an administrative action, signs it, and writes the record to the database."""
    _init_audit_table()

    payload = {
        "who": who,
        "role": role,
        "action": action,
        "from_label": from_label,
        "to_label": to_label,
        "time_iso": datetime.now().isoformat()
    }
    
    sig = sign_log(payload, secret)
    
    with conn_audit() as c:
        c.execute("""INSERT INTO audit_log (who, role, action, from_label, to_label, time_iso, signature) 
                     VALUES (?,?,?,?,?,?,?)""",
                  (payload["who"], payload["role"], payload["action"],
                   payload["from_label"], payload["to_label"], payload["time_iso"], sig))
        c.commit()
        
    return sig