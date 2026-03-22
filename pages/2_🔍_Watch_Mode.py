"""
Watch Mode Application Module
Provides continuous, non-intrusive surveillance processing. Integrates YOLOv8 for 
robust body detection and DeepSORT for temporal tracking. Extracts facial features 
opportunistically to identify known subjects, log unknown individuals, and dispatch 
automated alerts for detected suspicious behavior.
"""

import os
import time
from pathlib import Path
from datetime import datetime
import numpy as np
import cv2
import streamlit as st
import threading
import asyncio

# ----------------- SYSTEM INITIALIZATION -----------------

st.set_page_config(page_title="Watch Mode", page_icon="🔍", layout="wide")

from config.settings import (
    DEFAULT_CONFIG, PHOTOS_DIR, 
    UNKNOWN_PHOTOS_DIR
)
from core.face_id import _load_all_encodings_from_db, get_face_app, get_face_encodings
from core.database import add_face_encoding, get_next_id, should_log_event_with_cooldown, log_attendance
from core.emailer import send_email, cooled_down
from core.email_templates import unknown_person_alert_subject, unknown_person_alert_body
from core.notifications import (
    notify_unknown_person_saved, 
    notify_suspicious, 
    _save_suspicious_snapshot 
)

def load_deps():
    """
    Dynamically imports heavy machine learning dependencies. 
    Reduces initial application startup latency and prevents memory 
    overhead on unrelated application pages.
    """
    try:
        from ultralytics import YOLO
        from deep_sort_realtime.deepsort_tracker import DeepSort
        return YOLO, DeepSort
    except ImportError as e:
        st.error(f"System Configuration Error: Required AI libraries missing. Detail: {e}")
        st.stop()

def _get_ordinal_day(day: int) -> str:
    """Computes the appropriate English ordinal suffix for chronological directory routing."""
    if 10 <= day % 100 <= 20: suffix = 'th'
    else: suffix = {1: 'st', 2: 'nd', 3: 'rd'}.get(day % 10, 'th')
    return f"{day}{suffix}"

def _run_async_notification(func, *args, **kwargs):
    """Encapsulates asynchronous network tasks (like SMTP alerts) within an isolated thread pool."""
    def wrapper():
        try:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            loop.run_until_complete(func(*args, **kwargs))
            loop.close()
        except Exception as e:
            print(f"Notification Pipeline Error: {e}")
            
    t = threading.Thread(target=wrapper)
    t.start()

# ----------------- SESSION STATE & GLOBALS -----------------

cfg = st.session_state.setdefault('config', DEFAULT_CONFIG)
site_location = cfg.get("site", {}).get("location", "Main Entrance")
st.session_state.setdefault('auth', {'role':'admin','user':'admin'})

# Enforce access control restrictions
if st.session_state['auth']['role'] not in ['admin', 'security']:
    st.error('Access Denied: Insufficient authorization privileges for this module.')
    st.stop()

st.title('🔍 Watch Mode (Continuous Surveillance Engine)')

if "watch_running" not in st.session_state: 
    st.session_state.watch_running = False
    
st.session_state.setdefault('tracker_identities', {})
st.session_state.setdefault('suspicious_cooldown_map', {})
st.session_state.setdefault("face_cache_token", 0)
st.session_state.setdefault("local_watch_token", -1)
st.session_state.setdefault("camera_fps", 0.0)
st.session_state.setdefault("camera_status", "Idle")

loading_status_placeholder = st.empty()
watch_cfg = cfg.get("watch", DEFAULT_CONFIG["watch"].copy()) 
cam_source = st.text_input('Camera Interface Resource (0 or Valid RTSP Stream)', watch_cfg.get('camera_source', '0'))

should_run = st.toggle("Engage Surveillance Protocol", value=st.session_state.watch_running, key="watch_toggle_widget")

# ----------------- UI LAYOUT -----------------

main_cols = st.columns([2,1])
with main_cols[0]:
    st.subheader("Live Operations Feed")
    frame_placeholder = st.empty()
with main_cols[1]:
    st.subheader("Telemetry & Metrics")
    tracked_placeholder = st.empty()
    detected_placeholder = st.empty()
    unknown_placeholder = st.empty()
    known_placeholder = st.empty()
    shape_placeholder = st.empty()
    rules_placeholder = st.empty()
    alert_placeholder = st.empty()

# ----------------- CORE DATA OPERATIONS -----------------

def save_unknown_snapshot(frame_bgr, label: str) -> str:
    """
    Persists captured frames of unidentified individuals to the file system.
    Utilizes a chronologically structured directory hierarchy to support efficient log auditing.
    """
    try:
        now = datetime.now()
        reg_folder = UNKNOWN_PHOTOS_DIR / label
        reg_folder.mkdir(parents=True, exist_ok=True)
        main_filename = f"{label}.jpg" 
        main_save_path = reg_folder / main_filename
        cv2.imwrite(str(main_save_path), frame_bgr)
        
        year_str = now.strftime("%Y")
        month_str = now.strftime("%B")
        day_ordinal_str = _get_ordinal_day(now.day)
        day_folder_str = f"{day_ordinal_str} {month_str}"
        action_folder = "WatchZone" 
        
        deep_dir = UNKNOWN_PHOTOS_DIR / year_str / month_str / day_folder_str / action_folder
        deep_dir.mkdir(parents=True, exist_ok=True)
        
        timestamp = now.strftime("%I-%M-%S_%p") 
        deep_filename = f"{label}_{timestamp}.jpg"
        deep_save_path = deep_dir / deep_filename
        cv2.imwrite(str(deep_save_path), frame_bgr)
        return str(main_save_path) 
    except Exception as e:
        print(f"Data Write Operation Failed: {e}")
        return None

def ensure_resources_ready(status_container):
    """
    Verifies and initializes the machine learning infrastructure, database connections, 
    and hardware peripherals before entering the active surveillance loop.
    """
    if 'yolo' not in st.session_state or 'tracker' not in st.session_state:
        status_container.info('System Initialization: Loading AI Inference Models...')
        try:
            YOLO, DeepSort = load_deps()
            local_model_dir = Path('models')
            local_model_dir.mkdir(exist_ok=True)
            yolo_path = local_model_dir / 'yolov8m.pt'
            st.session_state.yolo = YOLO(str(yolo_path))
            
            current_watch_cfg = st.session_state.config.get("watch", DEFAULT_CONFIG["watch"].copy())
            st.session_state.tracker = DeepSort(
                max_age=current_watch_cfg.get("ds_max_age", 5), 
                n_init=current_watch_cfg.get("ds_n_init", 2), 
                nms_max_overlap=current_watch_cfg.get("ds_nms_overlap", 0.7)
            )
            st.session_state.face_app = get_face_app()
            
            current_token = st.session_state.get("face_cache_token", 0)
            known_data, known_embs = _load_all_encodings_from_db(current_token)
            st.session_state.known = known_data if known_data else []
            st.session_state.known_embs = known_embs
            st.session_state.local_watch_token = current_token
            
            status_container.success("System Ready: All dependencies established.")
        except Exception as e:
            status_container.error(f"Model Architecture Initialization Failure: {e}")
            st.stop()

    if 'cap' not in st.session_state or st.session_state.cap is None or not st.session_state.cap.isOpened():
        current_cam_source = cam_source 
        cap = cv2.VideoCapture(int(current_cam_source)) if current_cam_source.isdigit() else cv2.VideoCapture(current_cam_source)
        if cap.isOpened():
            st.session_state.cap = cap
            st.session_state.camera_status = "Active"
        else:
            st.error("Hardware Error: Unable to bind to requested video resource.")
            st.session_state.watch_running = False
            st.stop()

# ----------------- MAIN SURVEILLANCE LOOP -----------------

if should_run != st.session_state.watch_running:
    st.session_state.watch_running = should_run
    if not should_run:
        if 'cap' in st.session_state and st.session_state.cap:
            st.session_state.cap.release()
            st.session_state.cap = None
        st.session_state.camera_status = "Idle"
        st.session_state.camera_fps = 0.0
    st.rerun()

if st.session_state.watch_running:
    ensure_resources_ready(loading_status_placeholder)
    
    yolo = st.session_state.yolo
    tracker = st.session_state.tracker
    face_app = st.session_state.face_app
    known = st.session_state.known
    known_embs = st.session_state.known_embs
    cap = st.session_state.cap
    tracker_identities = st.session_state.tracker_identities
    suspicious_cooldown_map = st.session_state.suspicious_cooldown_map 
    
    verify_cfg = cfg.get("verify", DEFAULT_CONFIG["verify"].copy())
    watch_cfg = cfg.get("watch", DEFAULT_CONFIG["watch"].copy()) 
    alerts_cfg = cfg.get("alerts", DEFAULT_CONFIG["alerts"].copy())

    # Extract dynamic threshold and polling parameters
    AREA_MIN = watch_cfg.get("min_detection_area", 400)
    VOTE_THRESHOLD = watch_cfg.get("label_vote_threshold", 2)
    STALE_PRUNE_SEC = watch_cfg.get("stale_prune_sec", 3.0)
    FRAME_SKIP = watch_cfg.get("frame_skip", 1) 
    MATCH_THRESHOLD = verify_cfg.get("faceid_tolerance", 0.53)
    ALERT_THRESH_SEC = watch_cfg.get("unknown_cumulative_sec", 5)
    ALERT_COOLDOWN_MIN = alerts_cfg.get("cooldown_minutes", 30)
    SUSPICIOUS_EMAIL_CD_MIN = alerts_cfg.get("suspicious_email_cooldown_min", 5)
    RECHECK_UNKNOWN_SEC = watch_cfg.get("recheck_unknown_sec", 1.5)
    RECHECK_KNOWN_SEC = watch_cfg.get("recheck_known_sec", 25.0)
    ENABLE_UNKNOWN_SAVING = watch_cfg.get("enable_unknown_saving", True)
    UNKNOWN_SAVE_SEC = watch_cfg.get("unknown_save_sec", 20)

    with rules_placeholder.container():
        st.divider()
        st.write(f"**Operational Threshold:** `{MATCH_THRESHOLD}`")
        st.write(f"**Unregistered Entity Save Threshold:** `{UNKNOWN_SAVE_SEC}` sec")
        st.write(f"**Optimization Skip Interval:** `{FRAME_SKIP}` frames")

    last_tick = time.time()
    unknown_map = {}
    frame_count = 0
    yolo_detected_count = 0
    last_metrics_update = time.time()
    METRICS_UPDATE_INTERVAL = 0.5

    while st.session_state.watch_running:
        loop_start = time.time()
        
        # In-memory synchronization with active registry
        g_token = st.session_state.get("face_cache_token", 0)
        l_token = st.session_state.get("local_watch_token", -1)
        if g_token != l_token:
            known_data, known_embs = _load_all_encodings_from_db(g_token)
            st.session_state.known = known_data
            st.session_state.known_embs = known_embs
            known = known_data
            known_embs = known_embs
            st.session_state.tracker_identities.clear()
            tracker_identities = st.session_state.tracker_identities
            unknown_map.clear()
            st.session_state.local_watch_token = g_token
            st.toast("System Notification: Identity Registry Synchronized", icon="🔄")

        if cap is None or not cap.isOpened(): 
            st.session_state.cap = None
            st.rerun()
            
        ret, frame = cap.read()
        if not ret: 
            st.session_state.cap.release()
            st.session_state.cap = None
            st.rerun()
            
        frame_count += 1
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        bgr_frame_copy = frame.copy() 

        # Subsystem: YOLOv8 Object Detection
        detections = []
        if frame_count % FRAME_SKIP == 0: 
            results = yolo.predict(rgb, classes=[0], conf=0.25, device='cpu', verbose=False)
            raw_boxes = []
            try: 
                raw_boxes = [(*r.xyxy[0].cpu().numpy(), float(r.conf[0])) for r in results[0].boxes]
            except Exception: 
                raw_boxes = []
                
            filtered = []
            for x1, y1, x2, y2, conf in raw_boxes:
                if (x2-x1)<=0 or (y2-y1)<=0: continue
                if (x2-x1)*(y2-y1) < AREA_MIN: continue
                filtered.append(([x1, y1, x2, y2], conf))
            detections = filtered
            yolo_detected_count = len(detections)

        # Subsystem: DeepSORT Integration
        ds_input = [([int(x1), int(y1), int(x2-x1), int(y2-y1)], float(c), 'person') for (x1, y1, x2, y2), c in detections]
        tracks = tracker.update_tracks(ds_input, frame=rgb)

        unknown_cnt = 0
        now = time.time()
        dt = now - last_tick
        last_tick = now
        active_tids = set()

        for t in tracks:
            if not t.is_confirmed() or getattr(t, 'time_since_update', 1) > 0: continue
            
            tid = t.track_id
            active_tids.add(tid)
            x1, y1, x2, y2 = map(int, t.to_ltrb())
            if x2-x1 <= 0 or y2-y1 <= 0: continue

            # Extract identity metadata mapped to the active track
            identity_data = tracker_identities.get(tid, {
                'label': 'Unknown', 'last_check': 0.0, 'votes': {}, 
                'last_seen': now, 'first_seen': now, 'saved_as_unknown': False, 
                'emailed_as_unknown': False, 'person_id': None, 'saved_image_path': None
            })
            
            label = identity_data.get('label', 'Unknown')
            last_check_time = identity_data.get('last_check', 0.0)
            votes = identity_data.get('votes', {})
            identity_data['last_seen'] = now
            
            # Rate limit intensive facial feature extraction
            should_check_face = False
            if label == 'Unknown' and (now - last_check_time > RECHECK_UNKNOWN_SEC): 
                should_check_face = True
            elif 'Unknown' not in label and (now - last_check_time > RECHECK_KNOWN_SEC): 
                should_check_face = True
            
            current_embedding = None 
            if should_check_face:
                new_label = label
                track_crop = rgb[max(0,y1):y2, max(0,x1):x2]
                face_match = None
                
                if track_crop.size > 0:
                    try:
                        faces_in_crop = face_app.get(track_crop)
                        if faces_in_crop: 
                            face_match = faces_in_crop[0]
                            current_embedding = face_match.embedding 
                    except Exception: 
                        pass

                # Resolve extracted features against organizational registry
                if face_match is not None and current_embedding is not None and known_embs is not None:
                    q = np.asarray(current_embedding, dtype=np.float32)
                    q /= (np.linalg.norm(q) + 1e-6)
                    scores = known_embs @ q
                    best_idx = int(np.argmax(scores))
                    best_score = float(scores[best_idx])
                    candidate = 'Unknown'
                    
                    if best_score >= MATCH_THRESHOLD: 
                        candidate = known[best_idx].get('person_id', 'Unknown')
                    votes[candidate] = votes.get(candidate, 0) + 1
                    
                    if votes[candidate] >= VOTE_THRESHOLD and candidate != label: 
                        new_label = candidate
                        votes = {candidate: votes[candidate]}
                    elif votes.get('Unknown', 0) >= VOTE_THRESHOLD and 'Unknown' not in label: 
                        new_label = 'Unknown'
                else:
                    votes['Unknown'] = votes.get('Unknown', 0) + 1
                    if votes.get('Unknown', 0) >= VOTE_THRESHOLD and 'Unknown' not in label: 
                        new_label = 'Unknown'

                identity_data['last_check'] = now
                identity_data['votes'] = votes
                identity_data['label'] = new_label
                identity_data['current_embedding'] = current_embedding 
                tracker_identities[tid] = identity_data
                label = new_label

            final_label = f"{label}" 

            # Subsystem: Suspicious Activity Assessment Protocol
            if final_label.lower().startswith('suspicious_'):
                if now > suspicious_cooldown_map.get(tid, 0):
                    alert_placeholder.error(f"System Alert: Restricted entity **{final_label}** detected.")
                    suspicious_cooldown_map[tid] = now + (ALERT_COOLDOWN_MIN * 60)
                
                # Commit security incident to database
                if should_log_event_with_cooldown(final_label, minutes=60):
                    saved_path = _save_suspicious_snapshot(bgr_frame_copy, final_label, 'watch')
                    log_attendance(action="detected", status="suspicious", emp_id=final_label, name=final_label, method="face", attempts=0, photo_path=saved_path, notes={"source": "Watch Camera", "message": "Suspicious Activity Detected"}, config=cfg)
                    
                    # Dispatch real-time threat alert
                    if cooled_down(f"suspicious_email_{final_label}", kind="suspicious_email", minutes=SUSPICIOUS_EMAIL_CD_MIN):
                         _run_async_notification(notify_suspicious, label=final_label, first_seen=datetime.fromtimestamp(identity_data['first_seen']), last_seen=datetime.now(), total_s=0, zone=site_location, detection_mode="Watch Mode Camera", attach_path=saved_path)

            elif final_label.startswith('Unknown_'):
                if should_log_event_with_cooldown(final_label, minutes=60):
                    saved_path = _save_suspicious_snapshot(bgr_frame_copy, final_label, 'watch')
                    log_attendance(action="detected", status="unknown", emp_id=final_label, name=final_label, method="face", attempts=0, photo_path=saved_path, notes={"source": "Watch Camera", "message": "Unrecognized Person Detected"}, config=cfg)

            # Subsystem: Unregistered Individual Discovery & Enrollment Protocol
            elif label == 'Unknown':
                unknown_cnt += 1
                cumulative_time = unknown_map.get(tid, 0) + dt
                unknown_map[tid] = cumulative_time
                is_saved = identity_data.get('saved_as_unknown', False)
                
                if ENABLE_UNKNOWN_SAVING and not is_saved and cumulative_time > UNKNOWN_SAVE_SEC:
                    saved_embedding = identity_data.get('current_embedding')
                    if saved_embedding is not None:
                        new_person_id = get_next_id('unknown')
                        new_label = new_person_id 
                        h_img, w_img = bgr_frame_copy.shape[:2]
                        person_crop = bgr_frame_copy[max(0, y1):min(h_img, y2), max(0, x1):min(w_img, x2)]
                        saved_path = None
                        
                        if person_crop.size > 0: 
                            saved_path = save_unknown_snapshot(person_crop, new_label)
                        
                        if saved_path:
                            identity_data['saved_as_unknown'] = True
                            identity_data['label'] = new_label
                            identity_data['person_id'] = new_person_id
                            identity_data['saved_image_path'] = saved_path
                            label = new_label
                            final_label = new_label
                            
                            alert_placeholder.success(f"System Update: Captured profile for unidentified target {new_label}.")
                            try:
                                add_face_encoding(person_id=new_person_id, label=new_label, category='unknown', encoding=saved_embedding, sample_path=saved_path)
                                log_attendance(action="detected", status="unknown", emp_id=new_label, name=new_label, method="face", attempts=0, photo_path=saved_path, notes={"source": "Watch Camera", "message": "Unrecognized Person Detected"}, config=cfg)
                                
                                # Notify administrators of new identity enrollment
                                if not identity_data.get('emailed_as_unknown', False): 
                                    _run_async_notification(notify_unknown_person_saved, label=new_label, first_seen=datetime.fromtimestamp(identity_data['first_seen']), total_s=int(UNKNOWN_SAVE_SEC), zone=site_location, location=site_location, image_path=saved_path)
                                    identity_data['emailed_as_unknown'] = True 
                                    
                                st.session_state["face_cache_token"] = st.session_state.get("face_cache_token", 0) + 1
                            except Exception as e: 
                                print(f"Transaction Failure on Entity Enrollment: {e}")
            else:
                if tid in unknown_map: 
                    unknown_map.pop(tid, None)

            # Construct telemetry overlay
            color = (0, 255, 0)
            if 'Unknown' in final_label: 
                color = (0, 0, 255) if final_label == 'Unknown' else (255, 165, 0)
            elif final_label.lower().startswith('suspicious_'): 
                color = (0, 0, 255)
                
            cv2.rectangle(rgb, (x1, y1), (x2, y2), color, 2)
            cv2.putText(rgb, final_label, (x1, max(0, y1-6)), cv2.FONT_HERSHEY_SIMPLEX, 0.6, color, 2)

        # Track GC (Garbage Collection) for stale targets
        tids_to_delete = []
        for tid, meta in list(tracker_identities.items()):
            last_seen = meta.get('last_seen', 0)
            if tid not in active_tids and (now - last_seen) > STALE_PRUNE_SEC: 
                tids_to_delete.append(tid)
        for tid in tids_to_delete:
            tracker_identities.pop(tid, None)
            unknown_map.pop(tid, None)
            suspicious_cooldown_map.pop(tid, None)

        frame_placeholder.image(rgb, channels='RGB', use_column_width=True)
        
        loop_end = time.time()
        dt_fps = loop_end - loop_start
        if dt_fps > 0: 
            st.session_state.camera_fps = 1.0 / dt_fps

        if now - last_metrics_update > METRICS_UPDATE_INTERVAL:
            last_metrics_update = now
            tracked_placeholder.text(f"Tracked Entities (DeepSORT): {len(active_tids)}")
            detected_placeholder.text(f"Detected Subjects (YOLOv8): {yolo_detected_count}")
            unknown_placeholder.text(f"Current Unidentified Count: {unknown_cnt}")
            known_placeholder.text(f"Enrolled Faces in Memory: {len(known)}")
            
        time.sleep(1.0 / 30.0)
else:
    frame_placeholder.info('Surveillance stream inactive. Engage protocol above to initiate.')
    tracked_placeholder.empty()
    detected_placeholder.empty()
    unknown_placeholder.empty()
    known_placeholder.empty()
    shape_placeholder.empty()
    rules_placeholder.empty()
    alert_placeholder.empty()