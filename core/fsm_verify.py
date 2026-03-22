# core/fsm_verify.py

import time
from datetime import datetime, timedelta 
import cv2
import asyncio
import os
import re
from collections import deque, Counter
from pathlib import Path
import glob
import numpy as np
from typing import List, Tuple
import streamlit as st 

from core.database import (
    log_attendance, block_user_today, is_user_blocked_today,
    has_user_logged_action_today, add_face_encoding, get_next_id
)
from core.notifications import notify_verification_failed
try: 
    from core.detector import detect_faces 
except ImportError: 
    detect_faces = None 
from core.face_id import identify_face, get_face_encodings
from config.settings import PHOTOS_DIR, DEFAULT_CONFIG 
from core.policies import on_time_status
from core.mappings import load_mappings
from core.utils import now_local_str_12h 

try: 
    from core.qr import scan_qr_from_frame
except Exception: 
    scan_qr_from_frame = None


# --- Helper Utilities ---

def _get_current_config() -> dict:
    """Retrieves active configuration from session state, falling back to defaults."""
    try:
        if "config" in st.session_state: 
            return st.session_state.config
    except Exception:
        pass 
    return DEFAULT_CONFIG

def _get_ordinal_day(day: int) -> str:
    if 10 <= day % 100 <= 20: suffix = 'th'
    else: suffix = {1: 'st', 2: 'nd', 3: 'rd'}.get(day % 10, 'th')
    return f"{day}{suffix}"

def _extract_emp_name(emp_id_str: str) -> str:
    """Extracts the display name from a formatted employee ID string (e.g., EMP001_John)."""
    if not emp_id_str or not str(emp_id_str).startswith("EMP"): return str(emp_id_str)
    match = re.search(r'EMP\d+[-_](.*)', emp_id_str)
    return match.group(1).strip() if match and match.group(1) else emp_id_str
    
def get_face_box_from_frame(frame_rgb):
    """Detects and returns the bounding box of the largest face in the given frame."""
    if detect_faces:
        try:
            faces_raw = detect_faces(frame_rgb)
            if faces_raw:
                return max(faces_raw, key=lambda b: (b[2]-b[0])*(b[3]-b[1]))
        except Exception:
            return None
    return None

def _extract_emp_identifier(emp_id_str: str) -> str:
    """Isolates the numeric identifier from standardized ID strings."""
    if not emp_id_str: return "unknown"
    match_emp = re.match(r"EMP0+(\d+)", emp_id_str);
    if match_emp: return match_emp.group(1)
    match_sp = re.match(r"Suspicious_(\d+)", emp_id_str);
    if match_sp: return match_sp.group(1)
    return emp_id_str


# --- Core Verification FSM (Finite State Machine) ---

class VerificationFlow:
    """
    Manages the state transitions for the multi-modal authentication process (Face/QR/RFID).
    Handles attempt tracking, security lockouts, and event persistence.
    """
    STATE_AWAITING_CHOICE = "awaiting_choice"
    STATE_VERIFYING = "verifying"
    STATE_SUCCESS = "success"
    STATE_FAIL_TEMP = "fail_temporary"
    STATE_BLOCKED = "blocked"
    STATE_PRE_BLOCKED = "pre_blocked"
    STATE_ALREADY_LOGGED = "already_logged"

    def __init__(self, detected_emp_id=None, current_action="entry"):
        self.config = _get_current_config()
        self.VERIFY_CFG = self.config.get("verify", {})
        self.PERF_CFG = self.config.get("performance", {}) 
        
        self.QR_MAP, self.RFID_MAP = load_mappings()
        
        # System UI and processing timing configurations
        self.SUCCESS_DISPLAY_SEC = 5
        self.FAIL_DISPLAY_SEC = 3
        self.FAIL_COOLDOWN_SEC = 0.6
        self.MATCH_WIN_FRAMES = 20 
        self.VERIFY_WARMUP_FRAMES = 6 

        self.attempts = 0
        self.start_time = time.time()
        self.emp_id = detected_emp_id
        self.emp_name = None
        self.photo_on_fail = None
        self.temp_photo_path = None
        self.method = None
        self.action = current_action
        self._last_fail_timestamp = 0.0
        self.first_seen_ts = time.time()
        self.last_seen_ts = self.first_seen_ts
        self.attempt_methods = []
        
        # Frame observation buffer for temporal consistency
        self._obs = deque(maxlen=self.MATCH_WIN_FRAMES)
        self._seen_frames = 0
        self._first_match_time = None
        self._last_frame_rgb = None
        self._last_face_box = None
        
        initial_emp_id = detected_emp_id
        
        if initial_emp_id:
            self.emp_name = _extract_emp_name(initial_emp_id)
        
        self.state = self.STATE_AWAITING_CHOICE 
        self.message = ""

        clean_id = str(initial_emp_id).strip() if initial_emp_id else "unknown"
        is_known = clean_id.startswith("EMP")
        
        # Pre-verification eligibility checks
        if is_known:
            if is_user_blocked_today(initial_emp_id):
                self.state = self.STATE_PRE_BLOCKED
                self.message = f"User {self.emp_name} is blocked for today."
            
            elif has_user_logged_action_today(initial_emp_id, self.action, self.config):
                self.state = self.STATE_ALREADY_LOGGED
                self.emp_id = initial_emp_id
                self.message = f"Welcome back, {self.emp_name}! '{self.action}' already logged."
            
            elif self.action == "exit" and not has_user_logged_action_today(initial_emp_id, "entry", self.config):
                self.state = self.STATE_PRE_BLOCKED
                self.emp_id = initial_emp_id
                self.message = f"Access Denied: {self.emp_name} ({clean_id}) cannot Exit before Entry."
            
            else: 
                self.state = self.STATE_AWAITING_CHOICE
                self.emp_id = initial_emp_id 
                self.message = f"Welcome {self.emp_name}! Choose method."
        
        else:
            self.state = self.STATE_PRE_BLOCKED
            if clean_id.startswith("Suspicious"):
                 self.message = f"ALERT: Suspicious Individual Detected ({clean_id}). Access Denied."
            elif clean_id.startswith("Unknown"):
                 self.message = f"Access Denied: ID {clean_id} (Unregistered)."
            else:
                 self.message = "Access Denied: Unrecognized person. Verification closed."

    def _now_duration_s(self) -> int: 
        self.last_seen_ts = time.time()
        return int(max(0, self.last_seen_ts - self.first_seen_ts))

    def _save_shot(self, frame_rgb, status: str, emp_id_or_label: str, action: str, method: str, attempt_num: int = 0):
        """Processes the frame, extracts the face crop, and saves the snapshot to the structured directory."""
        if frame_rgb is None: return None
        if not isinstance(PHOTOS_DIR, Path): print("Error: PHOTOS_DIR is not configured as a Path object."); return None
        
        now = datetime.now()
        face_box = get_face_box_from_frame(frame_rgb)
        cropped_frame_rgb = frame_rgb 
        
        # Apply padding to the detected face region before cropping
        if face_box:
            x1, y1, x2, y2 = face_box
            h, w, _ = frame_rgb.shape
            pad_w = int((x2 - x1) * 0.2); pad_h = int((y2 - y1) * 0.2)
            cx1 = max(0, x1 - pad_w); cy1 = max(0, y1 - pad_h)
            cx2 = min(w, x2 + pad_w); cy2 = min(h, y2 + pad_h)
            cropped_frame_rgb = frame_rgb[cy1:cy2, cx1:cx2].copy()
            if cropped_frame_rgb.size == 0: cropped_frame_rgb = frame_rgb
        
        filename_base = ""; target_dir = None
        year_str = now.strftime("%Y"); month_str = now.strftime("%B")
        day_folder_str = now.strftime("%dth %B") 
        action_folder = action.capitalize() if action in ["entry", "exit", "fail"] else "UnknownAction"
        
        # Determine target directory based on verification outcome
        if status in ['verified', 'proof_shot']:
            base_folder = PHOTOS_DIR / "verify_shots" / "verified"
            policy = self.config.get("verify", {}) 
            office_start_time = policy.get("office_start_time", "09:00")
            now_time_str = now.strftime("%H:%M")
            timing_folder = "Late" if action == "entry" and now_time_str > office_start_time else "On-Time"
            if action == "exit": timing_folder = "Exit"
            
            target_dir = base_folder / year_str / month_str / day_folder_str / action_folder / timing_folder
            filename_base = emp_id_or_label
        
        elif status == 'suspicious':
            base_folder = PHOTOS_DIR / "suspicious"
            target_dir = base_folder / year_str / month_str / day_folder_str / action_folder
            filename_base = emp_id_or_label or "suspicious_unknown"

        elif status == 'fail_temp':
            base_folder = PHOTOS_DIR / "failed_attempts"
            target_dir = base_folder / year_str / month_str / day_folder_str
            filename_base = f"{emp_id_or_label}_Attempt{attempt_num}"

        else: 
            return None

        if target_dir is None: return None
        
        try: 
            target_dir.mkdir(parents=True, exist_ok=True)
        except Exception: 
            return None

        timestamp = now.strftime("%I-%M-%S_%p") 
        filename = f"{filename_base}_{method.upper()}_{action.upper()}_{timestamp}.jpg"
        filepath = target_dir / filename
        
        try:
            bgr_frame = cv2.cvtColor(cropped_frame_rgb, cv2.COLOR_RGB2BGR)
            success = cv2.imwrite(str(filepath), bgr_frame)
            return str(filepath) if success else None
        except Exception: 
            return None

    def _delete_temp_photo(self):
        """Cleans up temporary snapshot files to manage storage."""
        if self.temp_photo_path and os.path.exists(self.temp_photo_path):
            try: 
                os.remove(self.temp_photo_path)
                self.temp_photo_path = None
            except Exception: 
                pass

    def _eligibility_check_before_mark_success(self) -> bool:
        """Performs a final validation pass before registering a successful authentication."""
        if not self.emp_id: return False
        
        if str(self.emp_id).startswith("Suspicious_") or str(self.emp_id).startswith("Unknown"):
            self.message = f"Failed: User identified as {self.emp_id}. Access Denied."
            self.state = self.STATE_PRE_BLOCKED
            return False
            
        if self.action == "exit":
            if not has_user_logged_action_today(self.emp_id, "entry", self.config): 
                self.state = self.STATE_PRE_BLOCKED 
                self.message = "Access Denied: Cannot Exit before a successful Entry log."
                return False 
                
        if is_user_blocked_today(self.emp_id):
            self.state = self.STATE_PRE_BLOCKED
            self.message = f"User {self.emp_id} blocked."
            return False
            
        if not self.emp_name: 
            self.emp_name = self.emp_id
            
        return True

    def choose_method(self, method: str):
        """Registers the user's selected authentication method and transitions the FSM to verifying state."""
        if self.state == self.STATE_AWAITING_CHOICE:
            if (t := time.time()) - self._last_fail_timestamp < self.FAIL_COOLDOWN_SEC: return
            
            self.method = method.lower().strip()
            self.state = self.STATE_VERIFYING
            self.start_time = t
            self._obs.clear()
            self._seen_frames = 0
            self._first_match_time = None
            self.attempt_methods.append(self.method)
            
            clean_id = str(self.emp_id).strip()
            if self.emp_id and not (clean_id.startswith("Suspicious_") or clean_id.startswith("Unknown")):
                self.message = f"Welcome {self.emp_name}. Verifying '{self.action}' with {self.method.upper()}..."
            else:
                self.message = f"Verifying '{self.action}' with {self.method.upper()}..."

    def submit_rfid(self, uid: str, frame_rgb_for_shot=None):
        """Processes external RFID inputs against the loaded token mapping."""
        if self.state != self.STATE_VERIFYING or self.method != "rfid": return
        if not uid: return
        
        raw_uid = str(uid).strip().upper()
        resolved_emp_id = self.RFID_MAP.get(raw_uid)
        
        shot_src = frame_rgb_for_shot if frame_rgb_for_shot is not None else self._last_frame_rgb
        if shot_src is None: 
            shot_src = np.zeros((100,100,3),dtype=np.uint8)

        if resolved_emp_id:
            self.emp_id = resolved_emp_id
            self.emp_name = _extract_emp_name(resolved_emp_id) 
            if not self._eligibility_check_before_mark_success(): return
            self._handle_success(shot_src) 
        else:
            self.message = "Failed: Unknown RFID Token"
            self._handle_failure(shot_src)

    def process_frame(self, frame_rgb: np.ndarray, face_boxes: List[Tuple[int, int, int, int]]):
        """
        Main evaluation loop. Processes active frames for Face or QR data, 
        evaluates temporal consistency, and triggers state transitions.
        """
        if frame_rgb is None: return
        self._last_frame_rgb = frame_rgb.copy()
        self._last_face_box = face_boxes[0] if face_boxes else None
        self.last_seen_ts = time.time()
        
        if self.state != self.STATE_VERIFYING: return

        verify_timeout = self.config.get("verify", {}).get("verification_timeout_sec", 25)
        if time.time() - self.start_time > verify_timeout:
            self.message = "Failed verify: Timeout elapsed"
            self._handle_failure(frame_rgb)
            return

        m = self.method
        if m == "face":
            self._seen_frames += 1
            identified_id, dist = None, None
            
            if self._last_face_box:
                identified_id, dist = identify_face(frame_rgb, self._last_face_box)

            if self._seen_frames <= self.VERIFY_WARMUP_FRAMES: return
            
            current_best_id = identified_id
            clean_expected = str(self.emp_id).strip() if self.emp_id else ""
            
            if self.emp_id and not (clean_expected.startswith("Suspicious_") or clean_expected.startswith("Unknown")):
                if identified_id == self.emp_id: 
                    current_best_id = self.emp_id 
                else: 
                    current_best_id = None 
            
            if (self.emp_id is None or str(self.emp_id).startswith("Unknown")) and identified_id and str(identified_id).startswith("EMP"):
                self.emp_id = identified_id
                self.emp_name = _extract_emp_name(identified_id)
                current_best_id = identified_id

            self._obs.append((current_best_id, dist if dist is not None else 9.99))
            ids = [i for (i, d) in self._obs if i]
            if not ids: return

            # Evaluate temporal consensus using the observation buffer
            id_counts = Counter(ids)
            top_id, top_hits = id_counts.most_common(1)[0]
            
            match_hits_req = self.config.get("verify", {}).get("face_match_hits_req", 6)
            consistency_sec = self.config.get("verify", {}).get("face_consistency_sec", 0.7)

            if top_hits >= match_hits_req:
                if self._first_match_time is None: self._first_match_time = time.time()
                if (time.time() - self._first_match_time) >= consistency_sec:
                    self.emp_id = top_id 
                    self.emp_name = _extract_emp_name(top_id) 
                    
                    if not self._eligibility_check_before_mark_success(): 
                        self._handle_failure(frame_rgb)
                        return
                        
                    self._handle_success(frame_rgb)
            else: 
                self._first_match_time = None

        elif m == "qr":
            if scan_qr_from_frame is None:
                self.message = "QR Module Unavailable."
                self._handle_failure(frame_rgb)
                return
                
            data = scan_qr_from_frame(frame_rgb)
            if not data: return 
            
            raw_data = str(data).strip()
            resolved_emp_id = self.QR_MAP.get(raw_data)
            
            if resolved_emp_id:
                self.emp_id = resolved_emp_id
                self.emp_name = _extract_emp_name(resolved_emp_id) 
                if not self._eligibility_check_before_mark_success(): return
                self._handle_success(frame_rgb)
            else:
                self.message = "Failed: Unknown QR Code"
                self._handle_failure(frame_rgb)
                
        elif m == "rfid": 
            return 

    def _handle_success(self, frame_rgb):
        """Finalizes positive identification, triggers logging, and updates application state."""
        self.state = self.STATE_SUCCESS
        self.start_time = time.time()
        name = self.emp_name or self.emp_id or "User"
        self.message = f"'{self.action}' success! Welcome, {name}."
        duration_s = self._now_duration_s()
        
        time_status = ""
        policy = self.config.get("verify", {})
        office_start_time = policy.get("office_start_time", "09:00")
        
        if self.action == "entry":
            now_dt = datetime.now()
            current_time_str = now_dt.strftime("%H:%M")
            if current_time_str > office_start_time: time_status = "late"
            else: time_status = "on-time" 
        elif self.action == "exit": 
            time_status = "Exit Recorded" 
            
        photo_path = self._save_shot(frame_rgb, status='verified', emp_id_or_label=self.emp_id or "unknown", action=self.action, method=self.method or "face", attempt_num=0)
        self._delete_temp_photo() 
        
        notes = {"methods_tried": self.attempt_methods, "duration_s": duration_s, "time_status": time_status}
        log_attendance(action=self.action, status="success", emp_id=self.emp_id or "unknown", name=self.emp_name or "Unknown", method=self.method or "face", attempts=self.attempts + 1, photo_path=photo_path, notes=notes, config=self.config)

    def _handle_failure(self, frame_rgb):
        """Records failed attempts. Handles transitions to temporary failure or full security block."""
        frame_to_save = frame_rgb if frame_rgb is not None else self._last_frame_rgb
        box_to_save = self._last_face_box if frame_to_save is self._last_frame_rgb else None

        self.attempts += 1
        self._last_fail_timestamp = time.time()
        self._obs.clear()
        self._seen_frames = 0
        self._first_match_time = None
        
        current_max_attempts = self.config.get("verify", {}).get("max_attempts", 3)
        id_at_fail_time = self.emp_id or "unknown"
        
        # Attempt secondary identification on failure snapshot
        if (id_at_fail_time == "unknown" or str(id_at_fail_time).startswith("Unknown")) and frame_to_save is not None and box_to_save is not None:
            try:
                peek_id, _ = identify_face(frame_to_save, box_to_save)
                if peek_id and not (str(peek_id).startswith("Suspicious_") or str(peek_id).startswith("Unknown")):
                    id_at_fail_time = peek_id
                    self.emp_id = peek_id 
            except Exception: 
                pass 
        
        if self.attempts < current_max_attempts: 
            self.state = self.STATE_FAIL_TEMP
            self.start_time = time.time()
            self.message = f"Attempt {self.attempts} fail. {current_max_attempts - self.attempts} left."
            
            photo_path = self._save_shot(frame_to_save, status='fail_temp', emp_id_or_label=id_at_fail_time, action="fail", method=self.method or "N/A", attempt_num=self.attempts)
            
            if self.attempts == (current_max_attempts - 1): 
                self.photo_on_fail = frame_to_save.copy() if frame_to_save is not None else None
                
            log_attendance(action=self.action, status="fail_temp", emp_id=id_at_fail_time, name=id_at_fail_time, method=self.method or "N/A", attempts=self.attempts, photo_path=photo_path, notes={"methods_tried": self.attempt_methods}, config=self.config)
        else: 
            self.state = self.STATE_BLOCKED
            self.start_time = time.time()
            self.message = f"{self.attempts} attempts failed. Blocked today."
            
            photo_to_save = self.photo_on_fail if self.photo_on_fail is not None else frame_to_save
            final_id_for_log = id_at_fail_time
            photo_path = None
            new_id_generated = False
            
            if (id_at_fail_time == "unknown" or str(id_at_fail_time).startswith("Unknown")) and photo_to_save is not None:
                new_id = get_next_id('suspicious')
                final_id_for_log = new_id
                new_id_generated = True

            # Save suspicious payload strictly to the structured event directories
            photo_path = self._save_shot(photo_to_save, status='suspicious', emp_id_or_label=final_id_for_log, action="fail", method=self.method or "N/A", attempt_num=self.attempts)
            
            if new_id_generated and photo_path and photo_to_save is not None:
                current_box = box_to_save
                if current_box is None:
                    try:
                        bgr_frame = cv2.cvtColor(photo_to_save, cv2.COLOR_RGB2BGR)
                        boxes = detect_faces(bgr_frame)
                        if boxes: current_box = boxes[0]
                    except Exception: 
                        pass 
                        
                if current_box:
                    enc_list = get_face_encodings(photo_to_save, [current_box])
                    if enc_list: 
                        reg_folder = PHOTOS_DIR / "suspicious" / final_id_for_log
                        reg_folder.mkdir(parents=True, exist_ok=True)
                        reg_path = reg_folder / f"{final_id_for_log}.jpg"
                        try: 
                            cv2.imwrite(str(reg_path), cv2.cvtColor(photo_to_save, cv2.COLOR_RGB2BGR))
                        except: 
                            reg_path = photo_path 
                        
                        add_face_encoding(final_id_for_log, final_id_for_log, 'suspicious', enc_list[0], str(reg_path))
            
            block_target_id = final_id_for_log
            block_user_today(block_target_id)
            duration_s = self._now_duration_s()
            notes = {"methods_tried": self.attempt_methods, "duration_s": duration_s, "blocked_for": "day"}
            
            log_attendance(action=self.action, status="blocked", emp_id=block_target_id, name=block_target_id, method=self.method or "N/A", attempts=self.attempts, photo_path=photo_path, notes=notes, config=self.config)

    def update_state(self):
        """Evaluates duration conditions to manage UI transition and session timeout."""
        now = time.time()
        
        if self.state in [self.STATE_SUCCESS, self.STATE_BLOCKED, self.STATE_PRE_BLOCKED, self.STATE_ALREADY_LOGGED] and (now - self.start_time > self.SUCCESS_DISPLAY_SEC): 
            return "session_over"
            
        if self.state == self.STATE_FAIL_TEMP and (now - self.start_time > self.FAIL_DISPLAY_SEC):
            self.state = self.STATE_AWAITING_CHOICE
            self.start_time = now
            self.message = f"Attempt {self.attempts} failed. Choose method for next."
            
        if self.state == self.STATE_AWAITING_CHOICE:
            choice_timeout = self.config.get("verify", {}).get("choice_timeout_sec", 15)
            if (now - self.start_time > choice_timeout): 
                self.message = "Session timed out."
                return "session_over"
                
        return None

    def get_status(self):
        """Constructs the current state package for frontend rendering."""
        remaining_time = 0
        now = time.time()
        
        if self.state == self.STATE_VERIFYING:
            timeout = self.config.get("verify", {}).get("verification_timeout_sec", 25)
            remaining_time = max(0, int(timeout - (now - self.start_time)))
        elif self.state == self.STATE_AWAITING_CHOICE:
            timeout = self.config.get("verify", {}).get("choice_timeout_sec", 15)
            remaining_time = max(0, int(timeout - (now - self.start_time)))
            
        return {"state": self.state, "message": self.message, "attempts": self.attempts, "remaining_time": remaining_time}