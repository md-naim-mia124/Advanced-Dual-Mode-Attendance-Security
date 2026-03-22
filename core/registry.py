# core/registry.py

"""
Resolves (emp_id, name) from hardware tokens (QR/RFID).
Implemented as an ultra-light mapping layer. Engineered to be easily 
swapped with asynchronous database lookups in future enterprise iterations.
"""

from typing import Optional, Tuple

# Structure pattern: token -> (emp_id, name)
TOKEN_MAP = {}

def resolve_emp_from_token(token: str) -> Optional[Tuple[str, str]]:
    """Fetches the corresponding employee identifier and display name for a given token string."""
    if not token:
        return None
    t = token.strip()
    return TOKEN_MAP.get(t)
