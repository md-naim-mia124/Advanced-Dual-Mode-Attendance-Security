# core/rfid.py

from typing import Optional
import re

try:
    import serial
    _HAS_SERIAL = True
except Exception:
    _HAS_SERIAL = False

RFID_MIN_LEN = 4
RFID_MAX_LEN = 64
_ALLOWED_CHARS = re.compile(r"^[A-Za-z0-9\-\:_\.]+$")

def normalize_rfid(uid_text: Optional[str]) -> str:
    """Sanitizes raw RFID input by removing whitespace and ensuring uppercase consistency."""
    if not uid_text: return ""
    import re as _re
    s = str(uid_text).strip()
    s = _re.sub(r"\s+", "", s)
    return s.upper()

def is_valid_rfid(uid_text: Optional[str]) -> bool:
    """Validates structural integrity of the RFID string against system limits."""
    if not uid_text: return False
    if not (RFID_MIN_LEN <= len(uid_text) <= RFID_MAX_LEN): return False
    if not _ALLOWED_CHARS.match(uid_text): return False
    return True

def read_serial_uid(port: str, baudrate: int = 9600, timeout_s: float = 1.0) -> Optional[str]:
    """Interfaces with the hardware serial port to retrieve the raw scanned UID."""
    if not _HAS_SERIAL: return None
    try:
        with serial.Serial(port=port, baudrate=baudrate, timeout=timeout_s) as ser:
            raw = ser.readline().decode("utf-8", errors="ignore")
            uid = normalize_rfid(raw)
            return uid if is_valid_rfid(uid) else None
    except Exception:
        return None

def read_rfid_input(typed_text: Optional[str] = None, serial_port: Optional[str] = None, timeout_s: float = 1.0) -> Optional[str]:
    """
    Coordinates hardware extraction or manual text input to acquire and return 
    the validated, raw UID string suitable for mapping resolution.
    """
    raw_uid = None 
    
    if typed_text:
        normalized_uid = normalize_rfid(typed_text)
        if is_valid_rfid(normalized_uid):
            raw_uid = normalized_uid
    
    # Prioritize serial hardware extraction if explicit text parameter was unresolvable
    if not raw_uid and serial_port:
        serial_uid = read_serial_uid(serial_port, timeout_s=timeout_s)
        if serial_uid:
            raw_uid = serial_uid
    
    if not raw_uid:
        return None 

    return raw_uid