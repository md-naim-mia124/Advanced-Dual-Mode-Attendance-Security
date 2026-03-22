# core/utils.py

import os
import json
import glob
import shutil
from datetime import datetime
from pathlib import Path
import cv2 

def now_local_str_12h(): 
    """Returns the current operational time mapped to a standard 12-hour format string."""
    return datetime.now().strftime("%I:%M:%S %p") 
    
def now_iso(): 
    """Returns a standardized ISO representation of the current system time."""
    return datetime.now().isoformat()

def ensure_dir(p): 
    """Ensures parent directories exist for file creation operations."""
    os.makedirs(os.path.dirname(p), exist_ok=True)

def list_images_recursive(folder):
    """Recursively walks a target directory tree to yield specific image type paths."""
    files = []
    for e in ("*.jpg", "*.jpeg", "*.png"):
        files += glob.glob(os.path.join(folder, "**", e), recursive=True)
    return files

def move_file(src, dst): 
    """Safely transitions a file path with integrated directory generation handling."""
    ensure_dir(dst)
    shutil.move(src, dst)

def write_json(path, data): 
    """Writes standardized serialized dictionary data to target JSON payload."""
    ensure_dir(path)
    open(path, "w", encoding="utf-8").write(json.dumps(data, indent=2))


# --- Structural Logic Handlers ---

def save_security_snapshot(frame_bgr, person_id: str, action: str, target_dir: Path) -> str:
    """
    Processes and routes flagged events to the dedicated security volume.
    Automatically assigns temporal folder hierarchies to maintain forensic tracking accuracy.
    """
    try:
        now = datetime.now()
        day_folder = now.strftime("%Y-%m-%d")
        
        target_path = target_dir / day_folder
        target_path.mkdir(parents=True, exist_ok=True)
        
        timestamp = now.strftime("%H%M%S") 
        filename = f"{action}_{person_id}_{timestamp}.jpg"
        save_path = target_path / filename
        
        cv2.imwrite(str(save_path), frame_bgr)
        return str(save_path)
    except Exception as e:
        print(f"Failed to persist security snapshot: {e}")
        return None