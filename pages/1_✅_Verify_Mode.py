# pages/1_✅_Verify_Mode.py

import streamlit as st
import cv2
import time
import numpy as np
from datetime import datetime, timedelta 
import asyncio 
import threading 
from collections import Counter

from core.fsm_verify import VerificationFlow
from core.detector import detect_faces
from config.settings import DEFAULT_CONFIG
from core.face_id import identify_face 
from core.notifications import (
    notify_verification_failed, 
    notify_suspicious, 
    _save_suspicious_snapshot 
)
from core.emailer import cooled_down
from core.database import should_log_event_with_cooldown, log_attendance, get_next_id

st.set_page_config(page_title="Verify Mode", layout="wide")
st.title("✅ Verify Mode")

# ----------------- HELPER FUNCTIONS -----------------
def _get_current_config() -> dict:
    try:
        if "config" in st.session_state: return st.session_state.config
    except Exception: pass 
    return DEFAULT_CONFIG

# 🔥 FIXED: Robust async wrapper for Emailing
def _run_async_notification(func, *args, **kwargs):
    def wrapper():
        try:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            loop.run_until_complete(func(*args, **kwargs))
            loop.close()
        except Exception as e:
            print(f"📧 Notification Error: {e}")
    
    t = threading.Thread(target=wrapper)
    t.start()

class _FaceStartDebouncer:
    def __init__(self, need_frames=8, max_gap_sec=0.4):
        self.set_params(need_frames, max_gap_sec)
        self.count = 0; self.last_hit = 0.0
    def set_params(self, need_frames, max_gap_sec):
        self.need = int(max(1, need_frames)); self.max_gap = float(max_gap_sec)
    def tick(self, ok: bool) -> bool:
        now = time.time()
        if ok:
            if now - self.last_hit > self.max_gap: self.count = 0
            self.count += 1; self.last_hit = now
        else: self.count = 0
        return self.count >= self.need

def _iou(a, b):
    ax1, ay1, ax2, ay2 = a; bx1, by1, bx2, by2 = b
    ix1, iy1 = max(ax1, bx1), max(ay1, by1)
    ix2, iy2 = min(ax2, bx2), min(ay2, by2)
    iw, ih = max(0, ix2 - ix1), max(0, iy2 - iy1)
    inter = iw * ih
    union = (max(0, ax2 - ax1) * max(0, ay2 - ay1)) + (max(0, bx2 - bx1) * max(0, by2 - by1)) - inter
    return inter / union if union > 0 else 0.0

def _update_tracks(tracks, faces, iou_enter=0.45, iou_stay=0.35, hits_enter=4, hits_stay=2, ttl=10, max_tracks=5): 
    used_faces = [False] * len(faces); used_tracks = [False] * len(tracks)
    for tr in tracks:
        tr["ttl"] -= 1
        if not tr.get("matched", False) and tr.get("hits", 0) > 0: tr["hits"] -= 1
        tr["matched"] = False
    for i, box in enumerate(faces):
        best_j, best_iou = -1, 0.0
        for j, tr in enumerate(tracks):
            if used_tracks[j]: continue
            iou = _iou(box, tr["box"])
            if iou > best_iou: best_iou, best_j = iou, j
        if best_j >= 0:
            tr = tracks[best_j]
            need_iou = iou_enter if tr.get("hits", 0) < hits_enter else iou_stay
            if best_iou >= need_iou:
                tr["box"] = box; tr["hits"] = tr.get("hits", 0) + 1; tr["ttl"] = ttl; tr["matched"] = True
                used_faces[i] = True; used_tracks[best_j] = True
    for i, box in enumerate(faces):
        if not used_faces[i] and len(tracks) < max_tracks:
            tracks.append({"box": box, "hits": 1, "ttl": ttl, "matched": True})
    tracks = [t for t in tracks if t["ttl"] > 0]
    if len(tracks) > max_tracks: tracks = sorted(tracks, key=lambda x: x.get("hits", 0), reverse=True)[:max_tracks]
    stable = [t["box"] for t in tracks if t.get("hits", 0) >= hits_enter]
    return stable, tracks

# -------------- Session State --------------
ss = st.session_state
ss.setdefault("verification_flow", None)
ss.setdefault("camera_active", False)
ss.setdefault("camera_object", None)
perf_cfg = DEFAULT_CONFIG.get("performance", {})
ss.setdefault("face_start_debouncer", _FaceStartDebouncer(perf_cfg.get("start_debounce_frames", 4), perf_cfg.get("start_debounce_gap_sec", 0.5)))
ss.setdefault("last_ui_update", 0.0)
ss.setdefault("face_tracks", [])
ss.setdefault("cooldown_until", 0.0)
ss.setdefault("_last_flow_state", None)
ss.setdefault("linger_active", False)
ss.setdefault("linger_last_id", None)
ss.setdefault("linger_started_at", 0.0)
ss.setdefault("linger_no_face_streak", 0)
ss.setdefault("ui_epoch", 0)
ss.setdefault("_choice_rendered_this_run", False)
ss.setdefault("rfid_input", "")
ss.setdefault("frame_skip_counter", 0)
ss.setdefault("scanning_active", False)
ss.setdefault("scan_start_time", 0.0)
ss.setdefault("scan_buffer", []) 
ss.setdefault("camera_fps", 0.0)
ss.setdefault("camera_status", "Idle")

SCAN_DURATION_SEC = 1.5 

def _throttled_rerun(min_interval_sec: float = 1.0 / 8.0):
    now = time.time()
    if now - ss.last_ui_update >= min_interval_sec:
        ss.last_ui_update = now; st.rerun()

def _camera_warmup(cap, warmup_frames=12):
    for _ in range(warmup_frames): cap.read(); time.sleep(0.03)

def _apply_camera_props(cap):
    try: cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280); cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720); cap.set(cv2.CAP_PROP_AUTO_EXPOSURE, 0.75)
    except: pass

def _adaptive_gamma_for_preview(img_rgb, v_thresh=150, gamma_dark=1.6):
    hsv = cv2.cvtColor(img_rgb, cv2.COLOR_RGB2HSV); v = hsv[:, :, 2]
    if float(np.mean(v)) < v_thresh:
        inv = 1.0 / max(gamma_dark, 1e-6)
        lut = np.array([((i/255.0)**inv)*255 for i in range(256)], dtype=np.uint8)
        img_rgb = cv2.LUT(img_rgb, lut)
    return img_rgb

def _open_camera_with_fallback():
    for api in (cv2.CAP_ANY, cv2.CAP_DSHOW, cv2.CAP_MSMF, cv2.CAP_VFW):
        try:
            cap = cv2.VideoCapture(0, api)
            if cap and cap.isOpened(): return cap
        except: continue
    cap = cv2.VideoCapture(0); return cap if cap and cap.isOpened() else None

def release_camera():
    if ss.camera_object is not None:
        try: ss.camera_object.release()
        except: pass
        ss.camera_object = None
    ss.camera_active = False; ss.verification_flow = None; ss.face_tracks = []; ss.linger_active = False
    ss.linger_last_id = None; ss.linger_no_face_streak = 0; ss.cooldown_until = 0.0; ss.scanning_active = False; ss.scan_buffer = []
    ss.camera_status = "Idle"
    ss.camera_fps = 0.0

def _compute_mode_and_timing(now_dt: datetime, policy: dict):
    office_start_str = policy.get("office_start_time", "09:00")
    try: sh, sm = map(int, office_start_str.split(':')); office_start_dt = now_dt.replace(hour=sh, minute=sm, second=0, microsecond=0)
    except: office_start_dt = now_dt.replace(hour=9, minute=0, second=0, microsecond=0)
    exit_start_dt = now_dt.replace(hour=17, minute=0, second=0, microsecond=0)
    
    if now_dt < exit_start_dt: mode = "Entry"
    else: mode = "Exit"
    time_str = now_dt.strftime("%I:%M:%S %p"); timing = "N/A"
    
    if mode == "Entry":
        if now_dt < office_start_dt: timing = "Early"
        elif now_dt == office_start_dt: timing = "On-time"
        else: timing = "Late"
    elif mode == "Exit": timing = "Within Exit Window" 
    else: timing = "Outside Policy"
    return mode, timing, time_str

# -------------- Layout --------------
col1, col2 = st.columns([3, 2])
with col1:
    st.header("Live Camera Feed")
    run_camera_toggle = st.toggle("Start/Stop Camera", value=ss.camera_active, key="camera_toggle")
    frame_placeholder = st.image([])
    controls_container = st.container(border=True)
    with controls_container:
        status_placeholder = st.empty()
        progress_placeholder = st.empty()
        method_placeholder = st.empty()
        startbtn_placeholder = st.empty()
        policy_warning_placeholder = st.empty()

with col2:
    st.header("System Status & Policy")
    config = _get_current_config()
    policy = config.get("verify", DEFAULT_CONFIG["verify"].copy()) 
    max_attempts = policy.get("max_attempts", 3) 
    site_location = config.get("site", {}).get("location", "Verify Mode Camera") 
    now_dt = datetime.now()
    sidebar_mode, sidebar_timing, _ = _compute_mode_and_timing(now_dt, policy) 
    st.subheader("Current Time Windows")
    st.write(f"**Current Mode:** `{sidebar_mode}` (Status: `{sidebar_timing}`)")
    st.subheader("Office Timings")
    st.text(f"Office Start Time: {policy.get('office_start_time', '09:00')}")
    st.text(f"Standard Work Hours: {policy.get('standard_work_hours', 8.0)} hrs")
    st.markdown(f"**Max Attempts Allowed:** `{max_attempts}`") 

ss._choice_rendered_this_run = False

# -------------- Toggle camera --------------
if run_camera_toggle and not ss.camera_active:
    cap = _open_camera_with_fallback()
    if not cap: st.error("Could not open camera.")
    else:
        ss.camera_object = cap; _apply_camera_props(ss.camera_object); _camera_warmup(ss.camera_object, warmup_frames=12)
        ss.camera_active = True; ss.camera_status = "Active"; _throttled_rerun()
elif not run_camera_toggle and ss.camera_active:
    release_camera(); _throttled_rerun()

# -------------- STATUS & UI RENDERING --------------
def _render_status_message(txt, kind="info"):
    if kind == "warn": status_placeholder.warning(txt)
    elif kind == "err": status_placeholder.error(txt)
    elif kind == "ok": status_placeholder.success(txt)
    else: status_placeholder.info(txt)

if ss.verification_flow:
    flow = ss.verification_flow
    status = flow.get_status()
    
    if status["state"] in ["pre_blocked", "already_logged"]: _render_status_message(status["message"], "warn")
    elif status["state"] == "blocked": _render_status_message(status["message"], "err")
    else: _render_status_message(status["message"], "info")

    progress_placeholder.empty(); method_placeholder.empty(); startbtn_placeholder.empty(); policy_warning_placeholder.empty()

    if status["state"] in ("awaiting_choice", "fail_temporary"):
        if not ss._choice_rendered_this_run:
            method = method_placeholder.radio("Choose Method", ["face", "qr", "rfid"], horizontal=True, key=f"verify_method_radio_{flow.attempts}_{ss.ui_epoch}")
            if method == "rfid": ss.rfid_input = st.text_input("Type RFID/ID", value=ss.rfid_input, key=f"rfid_input_{ss.ui_epoch}")
            if startbtn_placeholder.button(f"Start {flow.action.capitalize()} Verification", type="primary", key=f"verify_start_button_{flow.attempts}_{ss.ui_epoch}"):
                flow.choose_method(method)
                if method == "rfid" and ss.rfid_input.strip(): flow.submit_rfid(ss.rfid_input.strip(), frame_rgb_for_shot=None) 
                st.rerun()
            ss._choice_rendered_this_run = True

    elif status["state"] == "verifying":
        timeout = getattr(flow, "VERIFICATION_TIMEOUT_SEC", 30)
        progress_placeholder.progress(status["remaining_time"] / max(1, timeout), text=f"Time remaining: {status['remaining_time']}s")
        if flow.method == "rfid":
            ss.rfid_input = st.text_input("Type RFID/ID", value=ss.rfid_input, key=f"rfid_input_live_{ss.ui_epoch}")
            if st.button("Submit RFID", key=f"rfid_submit_{ss.ui_epoch}"): flow.submit_rfid(ss.rfid_input.strip(), frame_rgb_for_shot=None)
        else: method_placeholder.empty(); startbtn_placeholder.empty()

    elif status["state"] == "blocked":
        if status.get('should_send_email', True): 
            image_bgr = flow.photo_on_fail 
            image_rgb_bytes = cv2.imencode('.jpg', image_bgr)[1].tobytes() if image_bgr is not None else None
            _run_async_notification(notify_verification_failed, user_label=flow.emp_id or "Unrecognized", image_bytes=image_rgb_bytes, methods_tried=flow.attempt_methods, duration_s=flow._now_duration_s(), last_method=flow.method, location=config.get("site", {}).get("location", "Verify Mode Camera"), max_attempts=max_attempts)
            flow.status['should_send_email'] = False 

elif ss.linger_active:
    policy_warning_placeholder.empty(); progress_placeholder.empty(); method_placeholder.empty(); startbtn_placeholder.empty()
    emp = ss.linger_last_id or "User"; mode, timing, time_str = _compute_mode_and_timing(datetime.now(), policy) 
    _render_status_message(f"✅ Success: {emp}\n\n- Mode: {mode}\n- Status: {timing}\n- Time: {time_str}\n\nPlease leave.", "ok")

elif ss.scanning_active:
    elapsed = time.time() - ss.scan_start_time; remaining = max(0.0, SCAN_DURATION_SEC - elapsed)
    _render_status_message(f"🔍 Analyzing Identity... Please hold still. ({remaining:.1f}s)", "info")

else:
    progress_placeholder.empty(); method_placeholder.empty(); startbtn_placeholder.empty()
    _render_status_message("Please stand in front of the camera to begin.", "info")

# -------------- Main Camera Loop --------------
if ss.camera_active:
    cap = ss.camera_object
    if cap is None or not cap.isOpened():
        _render_status_message("Camera not available.", "err"); release_camera(); _throttled_rerun()
    else:
        perf_cfg = config.get("performance", DEFAULT_CONFIG["performance"].copy())
        suspicious_email_cd_min = config.get("alerts", {}).get("suspicious_email_cooldown_min", 5)

        ss.face_start_debouncer.set_params(perf_cfg.get("start_debounce_frames", 4), perf_cfg.get("start_debounce_gap_sec", 0.5))
        
        FRAMES_THIS_RUN = 24
        for _ in range(FRAMES_THIS_RUN):
            loop_start = time.time()
            try: ok, frame_bgr = cap.read()
            except: ok, frame_bgr = False, None
            if not ok or frame_bgr is None:
                _render_status_message("Camera read failed. Reinitializing...", "err")
                try: cap.release()
                except: pass
                ss.camera_object = _open_camera_with_fallback()
                if not ss.camera_object: release_camera(); break
                cap = ss.camera_object; _apply_camera_props(cap); _camera_warmup(cap); continue

            ss.frame_skip_counter += 1
            if ss.frame_skip_counter % perf_cfg.get("frame_skip", 2) != 0: continue 

            rgb_frame = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
            rgb_for_det = _adaptive_gamma_for_preview(rgb_frame, 150, 1.6)
            faces_raw = detect_faces(cv2.cvtColor(rgb_frame, cv2.COLOR_BGR2RGB))

            H, W = rgb_frame.shape[:2]; min_area = 0.005 * (W * H); EDGE_PAD = int(0.05 * min(H, W))
            filtered_faces = []
            for (x1, y1, x2, y2) in faces_raw:
                if (x2-x1)*(y2-y1) < min_area: continue
                if x1 < EDGE_PAD or y1 < EDGE_PAD or x2 > (W - EDGE_PAD) or y2 > (H - EDGE_PAD): continue
                filtered_faces.append((x1, y1, x2, y2))

            stable_faces, ss.face_tracks = _update_tracks(ss.face_tracks, filtered_faces, ttl=15, max_tracks=5)

            if len(stable_faces) >= 2:
                policy_warning_placeholder.warning("⚠️ Multiple people detected."); ss.verification_flow = None; ss.linger_active = False; ss.scanning_active = False; ss.face_start_debouncer.count = 0 
                preview = rgb_for_det.copy()
                for (x1, y1, x2, y2) in stable_faces: cv2.rectangle(preview, (x1, y1), (x2, y2), (255, 0, 0), 2) 
                frame_placeholder.image(preview, channels="RGB"); continue 
            else: policy_warning_placeholder.empty()

            if len(stable_faces) == 1:
                if ss.verification_flow:
                    flow = ss.verification_flow
                    flow.process_frame(rgb_frame, stable_faces)
                    session_status = flow.update_state()
                    
                    if ss._last_flow_state != flow.state:
                        if flow.state == "blocked" and flow.photo_on_fail is not None: flow.status['should_send_email'] = True
                        if flow.state in ("awaiting_choice", "fail_temporary"): ss.ui_epoch += 1
                        ss._last_flow_state = flow.state
                    
                    if flow.state == "success":
                        ss.linger_active = True; ss.linger_last_id = flow.emp_name or flow.emp_id; ss.linger_started_at = time.time(); ss.linger_no_face_streak = 0
                    
                    if session_status == "session_over":
                        ss.verification_flow = None; ss.cooldown_until = time.time() + 1.2; st.rerun()

                elif ss.linger_active: ss.linger_no_face_streak = 0 

                else: # SCANNING PHASE
                    if not ss.scanning_active:
                          start_ok = (time.time() >= ss.cooldown_until)
                          if ss.face_start_debouncer.tick(start_ok):
                              ss.scanning_active = True; ss.scan_start_time = time.time(); ss.scan_buffer = []; ss.face_start_debouncer.count = 0; st.rerun()
                    else:
                        peek_id, _ = identify_face(rgb_frame, stable_faces[0])
                        ss.scan_buffer.append(peek_id)
                        
                        if (time.time() - ss.scan_start_time) >= SCAN_DURATION_SEC:
                            valid_ids = [x for x in ss.scan_buffer if x is not None]
                            final_id = Counter(valid_ids).most_common(1)[0][0] if valid_ids else "unknown"
                            
                            # 🔥 FIX GHOST ID: 
                            # We REMOVED the code that auto-generated 'Suspicious_14' if unknown.
                            # Now final_id stays 'unknown' (or detected id).
                            
                            fid_str = str(final_id).lower()

                            # Only trigger Suspicious Alert if it is ACTUALLY a suspicious ID
                            if final_id and (fid_str.startswith("suspicious") or fid_str.startswith("unknown")):
                                # Log Logic
                                is_loggable = should_log_event_with_cooldown(final_id, minutes=60)
                                saved_path = None
                                
                                if is_loggable:
                                    saved_path = _save_suspicious_snapshot(frame_bgr, final_id, 'verify')
                                    log_status = "suspicious" if fid_str.startswith("suspicious") else "unknown"
                                    log_msg = "Suspicious Activity" if log_status == "suspicious" else "Unrecognized Person"
                                    
                                    log_attendance(
                                        action="detected", status=log_status, emp_id=final_id, name=final_id, 
                                        method="face", attempts=1, photo_path=saved_path, 
                                        notes={"source": "Verify Camera", "message": log_msg}, config=config
                                    )
                                
                                # 🔥 EMAIL LOGIC
                                # Only email if it is a Suspicious ID.
                                if fid_str.startswith("suspicious"): 
                                    if cooled_down(f"suspicious_email_{final_id}", kind="suspicious_email", minutes=suspicious_email_cd_min):
                                        if not saved_path: saved_path = _save_suspicious_snapshot(frame_bgr, final_id, 'verify')
                                        _run_async_notification(notify_suspicious, label=final_id, first_seen=datetime.now(), last_seen=datetime.now(), total_s=0, zone=site_location, detection_mode="Verify Mode Camera", attach_path=saved_path)
                            
                            now_dt = datetime.now(); current_mode, _, _ = _compute_mode_and_timing(now_dt, policy)
                            ss.verification_flow = VerificationFlow(detected_emp_id=final_id, current_action=current_mode.lower())
                            ss.scanning_active = False; st.rerun()

            elif ss.linger_active:
                 if len(stable_faces) == 0: ss.linger_no_face_streak += 1
                 if ss.linger_no_face_streak >= 12: ss.linger_active = False; ss.linger_last_id = None; ss.linger_no_face_streak = 0
            elif len(stable_faces) == 0 and ss.scanning_active: ss.scanning_active = False; ss.scan_buffer = []; st.rerun()

            preview = rgb_for_det.copy()
            if not ss.linger_active and len(stable_faces) == 1:
                (x1, y1, x2, y2) = stable_faces[0]
                color = (0, 255, 255) if ss.scanning_active else (0, 255, 0)
                if ss.verification_flow and ss.verification_flow.state in ["pre_blocked", "blocked"]: color = (255, 0, 0)
                cv2.rectangle(preview, (x1, y1), (x2, y2), color, 2)
                if ss.scanning_active: cv2.putText(preview, "Scanning...", (x1, y1-10), cv2.FONT_HERSHEY_SIMPLEX, 0.6, color, 2)

            frame_placeholder.image(preview, channels="RGB")
            
            loop_end = time.time()
            dt = loop_end - loop_start
            if dt > 0: ss.camera_fps = 1.0 / dt
            
            time.sleep(1.0 / 12.0)
        _throttled_rerun()
else: frame_placeholder.empty()