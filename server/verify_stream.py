# # server/verify_stream.py
# import io, os, time, threading, asyncio
# from dataclasses import dataclass
# from datetime import datetime, date
# from pathlib import Path
# from typing import Optional, Tuple

# import cv2
# import numpy as np
# from PIL import Image
# from flask import Flask, Response, request, jsonify

# from config.settings import DEFAULT_CONFIG, PHOTOS_DIR
# from core.fsm_verify import VerifyFSM
# from core.compress import compress_jpeg_to_kb
# from core.notifications import notify_verification_failed
# from services.attendance import verify_shot_path, save_bytes
# from core.qr_rfid import read_qr_from_frame

# # Optional hooks
# try:
#     from core.face_id import identify_face
# except Exception:
#     identify_face = None
# try:
#     from core.registry import resolve_emp_from_token
# except Exception:
#     resolve_emp_from_token = None

# # ---------- helpers ----------
# def jpeg_bytes_from_bgr(frame_bgr: np.ndarray, quality=85) -> bytes:
#     ok, buf = cv2.imencode(".jpg", frame_bgr, [int(cv2.IMWRITE_JPEG_QUALITY), quality])
#     return buf.tobytes() if ok else b""

# def pil_verify(b: bytes) -> bool:
#     try:
#         Image.open(io.BytesIO(b)).verify(); return True
#     except Exception:
#         return False

# def fallback_from_token(token: str) -> Tuple[str, str]:
#     t = (token or "").strip().replace(" ", "_")
#     return (t if t else "Emp_Unknown", t if t else "Unknown")

# def month_dirname(dt: datetime) -> str: return dt.strftime("%Y-%m")
# def pretty_day_dir(dt: datetime) -> str: return dt.strftime("%d-%b-%Y")

# def save_uv_failed_photo(jpg: bytes) -> str:
#     now = datetime.now()
#     base = Path(PHOTOS_DIR) / "verification_failed_persons" / month_dirname(now) / pretty_day_dir(now)
#     base.mkdir(parents=True, exist_ok=True)
#     fname = f"uv_no-{int(now.timestamp())}_{now:%H-%M-%S}.jpg"
#     path = str(base / fname)
#     save_bytes(path, compress_jpeg_to_kb(jpg, 300))
#     return path

# def compute_status_entry(now: datetime) -> str:
#     on_start = datetime.strptime(DEFAULT_CONFIG["verify"]["on_time_start"], "%H:%M").time()
#     on_end   = datetime.strptime(DEFAULT_CONFIG["verify"]["on_time_end"],   "%H:%M").time()
#     if on_start <= now.time() <= on_end: return "On-time"
#     return "Early" if now.time() < on_start else "Late"

# # ---------- shared state ----------
# @dataclass
# class Shared:
#     running: bool = False
#     cam_index: int = 0
#     method: Optional[str] = None              # face|qr|rfid
#     action: str = "Entry"                     # Entry|Leave
#     phase: str = "idle"                       # idle|prep|countdown|success|blocked
#     attempts: int = 0
#     prep_end: float = 0.0
#     countdown_end: float = 0.0
#     ui_msg: str = ""
#     rfid_token: str = ""
#     qr_verified: bool = False
#     rfid_verified: bool = False
#     emp_id: str = "Emp_Unknown"
#     name: str = "Unknown"
#     first_seen_ts: Optional[float] = None
#     last_seen_ts: Optional[float] = None
#     evidence_jpg: Optional[bytes] = None
#     faces_count: int = 0
#     cap_backend: Optional[int] = None
#     # --- LATCH (NEW) ---
#     ui_latched: bool = False
#     latched_since: Optional[float] = None

# S = Shared()

# # ---------- camera open (Windows-safe) ----------
# def safe_set(cap, prop, value):
#     try:
#         ok = cap.set(prop, value); return bool(ok)
#     except Exception:
#         return False

# frame_lock = threading.Lock()
# latest_frame = None  # BGR

# def capture_loop():
#     global latest_frame
#     # open camera: MSMF -> DSHOW -> ANY
#     cap, used_be = None, None
#     for be in (cv2.CAP_MSMF, cv2.CAP_DSHOW, cv2.CAP_ANY):
#         try:
#             tmp = cv2.VideoCapture(S.cam_index, be)
#             if tmp is not None and tmp.isOpened():
#                 cap, used_be = tmp, be
#                 break
#             if tmp is not None: tmp.release()
#         except Exception:
#             pass
#     if cap is None or not cap.isOpened():
#         S.running = False
#         return

#     S.cap_backend = used_be
#     safe_set(cap, cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*'MJPG'))
#     safe_set(cap, cv2.CAP_PROP_FRAME_WIDTH, 1280)
#     safe_set(cap, cv2.CAP_PROP_FRAME_HEIGHT, 720)

#     face_cascade = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")

#     while S.running:
#         ok, frame = cap.read()
#         if not ok or frame is None:
#             time.sleep(0.03); continue

#         gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
#         faces = face_cascade.detectMultiScale(gray, 1.2, 5, minSize=(80, 80))
#         for (x,y,w,h) in faces:
#             cv2.rectangle(frame, (x, y), (x+w, y+h), (80,220,80), 2)
#         S.faces_count = len(faces)

#         # presence bookkeeping + LATCH
#         now_ts = time.time()
#         if len(faces) > 0:
#             S.last_seen_ts = now_ts
#             if S.first_seen_ts is None:
#                 S.first_seen_ts = now_ts
#             # Latch UI once face is seen in idle
#             if S.phase == "idle" and not S.ui_latched:
#                 S.ui_latched = True
#                 S.latched_since = now_ts

#         # FSM
#         if S.phase == "prep":
#             if time.time() >= S.prep_end:
#                 S.phase = "countdown"
#                 S.countdown_end = time.time() + 25
#                 S.ui_msg = "Verification started. Complete within 25 seconds."

#         elif S.phase == "countdown":
#             left = int(S.countdown_end - time.time())
#             if left <= 0:
#                 S.attempts += 1
#                 if S.attempts >= DEFAULT_CONFIG["verify"]["max_attempts"]:
#                     snap = jpeg_bytes_from_bgr(frame, 90)
#                     if pil_verify(snap): S.evidence_jpg = snap
#                     S.phase = "blocked"; S.ui_msg = "Failed 3x. Blocked for today."
#                 else:
#                     S.phase = "idle"; S.ui_msg = f"Not verified in time (attempt {S.attempts})."
#                     S.qr_verified = False; S.rfid_verified = False; S.evidence_jpg = None
#             else:
#                 if S.method == "face":
#                     if S.faces_count > 0 and S.evidence_jpg is None:
#                         emp_id, name = ("Emp_Unknown","Unknown")
#                         if identify_face is not None:
#                             try:
#                                 out = identify_face(frame)
#                                 if out and len(out)==2: emp_id, name = out[0] or emp_id, out[1] or name
#                             except Exception:
#                                 pass
#                         S.emp_id, S.name = emp_id, name
#                         jpg = jpeg_bytes_from_bgr(frame, 92)
#                         if pil_verify(jpg):
#                             S.evidence_jpg = jpg; S.ui_msg=f"Face captured ({emp_id})."; S.phase="success"

#                 elif S.method == "qr":
#                     if not S.qr_verified:
#                         try: qr_text = read_qr_from_frame(frame)
#                         except TypeError: qr_text = None
#                         if qr_text:
#                             S.qr_verified = True
#                             try: out = resolve_emp_from_token(qr_text) if resolve_emp_from_token else None
#                             except Exception: out = None
#                             eid, nm = (out if (out and len(out)==2) else fallback_from_token(qr_text))
#                             S.emp_id, S.name = eid, nm
#                             S.ui_msg = f"QR OK ({eid}). Look at the camera."
#                     else:
#                         if S.faces_count > 0 and S.evidence_jpg is None:
#                             jpg = jpeg_bytes_from_bgr(frame, 92)
#                             if pil_verify(jpg):
#                                 S.evidence_jpg = jpg; S.ui_msg="Photo captured after QR."; S.phase="success"

#                 elif S.method == "rfid":
#                     if S.rfid_token and not S.rfid_verified:
#                         try: out = resolve_emp_from_token(S.rfid_token) if resolve_emp_from_token else None
#                         except Exception: out=None
#                         eid, nm = (out if (out and len(out)==2) else fallback_from_token(S.rfid_token))
#                         S.emp_id, S.name = eid, nm
#                         S.rfid_verified = True; S.ui_msg = f"RFID OK ({eid}). Look at the camera."
#                     else:
#                         if S.rfid_verified and S.faces_count > 0 and S.evidence_jpg is None:
#                             jpg = jpeg_bytes_from_bgr(frame, 92)
#                             if pil_verify(jpg):
#                                 S.evidence_jpg = jpg; S.ui_msg="Photo captured after RFID."; S.phase="success"

#         with frame_lock:
#             latest_frame = frame

#         time.sleep(0.01)

#     cap.release()

# # ---------- Flask ----------
# app = Flask(__name__)

# @app.after_request
# def add_headers(resp):
#     resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
#     resp.headers["Pragma"] = "no-cache"
#     resp.headers["Expires"] = "0"
#     resp.headers["Access-Control-Allow-Origin"] = "*"
#     resp.headers["Access-Control-Allow-Headers"] = "Content-Type"
#     resp.headers["Access-Control-Allow-Methods"] = "GET,POST,OPTIONS"
#     return resp

# @app.get("/healthz")
# def healthz():
#     return jsonify({"ok": True, "running": S.running})

# @app.route("/video")
# def video():
#     def gen():
#         while True:
#             with frame_lock:
#                 frame = latest_frame.copy() if latest_frame is not None else None
#             if frame is None:
#                 time.sleep(0.03); continue
#             jpg = jpeg_bytes_from_bgr(frame, 80)
#             yield (b"--frame\r\n"
#                    b"Content-Type: image/jpeg\r\n\r\n" + jpg + b"\r\n")
#     return Response(gen(), mimetype="multipart/x-mixed-replace; boundary=frame")

# @app.post("/start")
# def api_start():
#     data = request.get_json(force=True, silent=True) or {}
#     S.cam_index = int(data.get("cam_index", 0))
#     if not S.running:
#         S.running = True
#         threading.Thread(target=capture_loop, daemon=True).start()
#         return jsonify({"ok": True, "msg":"camera started"})
#     return jsonify({"ok": True, "msg":"already running"})

# @app.post("/stop")
# def api_stop():
#     S.running = False
#     return jsonify({"ok": True})

# @app.post("/choose")
# def api_choose():
#     data = request.get_json(force=True, silent=True) or {}
#     S.method = data.get("method")
#     S.rfid_token = data.get("rfid_token","").strip() if S.method=="rfid" else ""
#     S.phase = "prep"; S.prep_end = time.time() + 5
#     S.ui_msg = "Get ready. Starting in 5 seconds."
#     S.qr_verified = False; S.rfid_verified = False; S.evidence_jpg = None
#     return jsonify({"ok": True})

# @app.post("/action")
# def api_action():
#     data = request.get_json(force=True, silent=True) or {}
#     S.action = data.get("action","Entry")
#     return jsonify({"ok": True})

# @app.get("/state")
# def api_state():
#     left_prep = int(max(0, S.prep_end - time.time())) if S.phase=="prep" else 0
#     left_cd   = int(max(0, S.countdown_end - time.time())) if S.phase=="countdown" else 0
#     return jsonify({
#         "running": S.running,
#         "faces": S.faces_count,
#         "person_present": S.faces_count>0,
#         "phase": S.phase,
#         "attempts": S.attempts,
#         "method": S.method,
#         "action": S.action,
#         "prep_left": left_prep,
#         "countdown_left": left_cd,
#         "ui_msg": S.ui_msg,
#         "emp_id": S.emp_id, "name": S.name,
#         "ui_latched": S.ui_latched,            # NEW
#     })

# @app.post("/finalize")
# def api_finalize():
#     # SUCCESS → log + reset + unlatch
#     if S.phase == "success" and S.evidence_jpg:
#         comp = compress_jpeg_to_kb(S.evidence_jpg, 300)
#         emp_id = S.emp_id or "Emp_Unknown"
#         name   = S.name   or "Unknown"
#         inout  = "IN" if S.action == "Entry" else "OUT"
#         path = verify_shot_path(emp_id, name, inout)
#         save_bytes(path, comp)
#         try:
#             VerifyFSM(emp_id, max_attempts=DEFAULT_CONFIG["verify"]["max_attempts"]).log_success(name, inout, S.method, path)
#         except Exception:
#             pass
#         S.phase="idle"; S.ui_msg=""; S.evidence_jpg=None; S.qr_verified=False; S.rfid_verified=False
#         S.first_seen_ts=None; S.last_seen_ts=None
#         S.ui_latched=False; S.latched_since=None       # UNLATCH
#         return jsonify({"ok": True, "status":"success_logged", "emp_id": emp_id, "name": name})

#     # BLOCKED → email + reset + unlatch
#     if S.phase == "blocked":
#         dur_secs = int(max(0, (S.last_seen_ts or 0) - (S.first_seen_ts or (S.last_seen_ts or 0))))
#         uv_path = ""
#         if S.evidence_jpg:
#             uv_path = save_uv_failed_photo(S.evidence_jpg)
#         try:
#             asyncio.run(
#                 notify_verification_failed(
#                     S.emp_id or "unknown", dur_secs, S.method or "unknown",
#                     "Main Entry", os.path.basename(uv_path) if uv_path else "uv_snapshot.jpg",
#                     compress_jpeg_to_kb(S.evidence_jpg, 300) if S.evidence_jpg else b""
#                 )
#             )
#         except Exception:
#             pass
#         try:
#             VerifyFSM(S.emp_id or "unknown", max_attempts=DEFAULT_CONFIG["verify"]["max_attempts"]).record_block_today("fail_3x")
#         except Exception:
#             pass
#         S.phase="idle"; S.attempts=0; S.ui_msg=""; S.evidence_jpg=None
#         S.qr_verified=False; S.rfid_verified=False
#         S.first_seen_ts=None; S.last_seen_ts=None
#         S.ui_latched=False; S.latched_since=None       # UNLATCH
#         return jsonify({"ok": True, "status":"blocked_logged"})

#     return jsonify({"ok": True, "status":"noop"})

# def run(host="0.0.0.0", port=8765):
#     app.run(host=host, port=port, debug=False, threaded=True, use_reloader=False)














# server/verify_stream.py
import io, os, time, threading, asyncio
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Optional, Tuple

import cv2
import numpy as np
from PIL import Image
from flask import Flask, Response, request, jsonify

from config.settings import DEFAULT_CONFIG, PHOTOS_DIR
from core.fsm_verify import VerifyFSM
from core.compress import compress_jpeg_to_kb
from core.notifications import notify_verification_failed
from services.attendance import verify_shot_path, save_bytes
from core.qr_rfid import read_qr_from_frame

# Optional hooks
try:
    from core.face_id import identify_face
except Exception:
    identify_face = None
try:
    from core.registry import resolve_emp_from_token
except Exception:
    resolve_emp_from_token = None

# ----------------- helpers -----------------
def jpeg_bytes_from_bgr(frame_bgr: np.ndarray, quality=85) -> bytes:
    ok, buf = cv2.imencode(".jpg", frame_bgr, [int(cv2.IMWRITE_JPEG_QUALITY), quality])
    return buf.tobytes() if ok else b""

def pil_verify(b: bytes) -> bool:
    try:
        Image.open(io.BytesIO(b)).verify()
        return True
    except Exception:
        return False

def fallback_from_token(token: str) -> Tuple[str, str]:
    t = (token or "").strip().replace(" ", "_")
    return (t if t else "Emp_Unknown", t if t else "Unknown")

def month_dirname(dt: datetime) -> str: return dt.strftime("%Y-%m")
def pretty_day_dir(dt: datetime) -> str: return dt.strftime("%d-%b-%Y")

def save_uv_failed_photo(jpg: bytes) -> str:
    now = datetime.now()
    base = Path(PHOTOS_DIR) / "verification_failed_persons" / month_dirname(now) / pretty_day_dir(now)
    base.mkdir(parents=True, exist_ok=True)
    fname = f"uv_no-{int(now.timestamp())}_{now:%H-%M-%S}.jpg"
    path = str(base / fname)
    save_bytes(path, compress_jpeg_to_kb(jpg, 300))
    return path

# ----------------- shared state -----------------
@dataclass
class Shared:
    running: bool = False
    cam_index: int = 0
    method: Optional[str] = None                 # face|qr|rfid
    action: str = "Entry"                        # Entry|Leave
    phase: str = "idle"                          # idle|prep|countdown|success|blocked
    attempts: int = 0
    prep_end: float = 0.0
    countdown_end: float = 0.0
    ui_msg: str = ""
    rfid_token: str = ""
    qr_verified: bool = False
    rfid_verified: bool = False
    emp_id: str = "Emp_Unknown"
    name: str = "Unknown"
    first_seen_ts: Optional[float] = None
    last_seen_ts: Optional[float] = None
    evidence_jpg: Optional[bytes] = None
    faces_count: int = 0
    cap_backend: Optional[int] = None
    # UI latch
    ui_latched: bool = False
    latched_since: Optional[float] = None
    # diagnostics
    tick: int = 0                                 # increments each frame

S = Shared()

# ----------------- camera loop -----------------
def safe_set(cap, prop, value):
    try:
        return bool(cap.set(prop, value))
    except Exception:
        return False

frame_lock = threading.Lock()
latest_frame = None  # BGR

def _reset_session():
    S.phase = "idle"
    S.ui_msg = ""
    S.evidence_jpg = None
    S.qr_verified = False
    S.rfid_verified = False
    S.first_seen_ts = None
    S.last_seen_ts = None
    S.ui_latched = False
    S.latched_since = None
    S.attempts = 0
    S.method = None
    S.emp_id = "Emp_Unknown"
    S.name = "Unknown"

def _finalize_success_now():
    if not S.evidence_jpg:
        return
    comp = compress_jpeg_to_kb(S.evidence_jpg, 300)
    emp_id = S.emp_id or "Emp_Unknown"
    name   = S.name or "Unknown"
    inout  = "IN" if S.action == "Entry" else "OUT"
    path = verify_shot_path(emp_id, name, inout)
    save_bytes(path, comp)
    try:
        VerifyFSM(emp_id, max_attempts=DEFAULT_CONFIG["verify"]["max_attempts"])\
            .log_success(name, inout, S.method, path)
    except Exception:
        pass
    _reset_session()

def _finalize_blocked_now():
    dur_secs = int(max(0, (S.last_seen_ts or 0) - (S.first_seen_ts or (S.last_seen_ts or 0))))
    if S.evidence_jpg:
        save_uv_failed_photo(S.evidence_jpg)
    try:
        VerifyFSM(S.emp_id or "unknown", max_attempts=DEFAULT_CONFIG["verify"]["max_attempts"])\
            .record_block_today("fail_3x")
    except Exception:
        pass
    # (optional) email notify
    try:
        asyncio.run(
            notify_verification_failed(
                S.emp_id or "unknown", dur_secs, S.method or "unknown",
                "Main Entry", "uv_snapshot.jpg",
                compress_jpeg_to_kb(S.evidence_jpg, 300) if S.evidence_jpg else b""
            )
        )
    except Exception:
        pass
    _reset_session()

def capture_loop():
    global latest_frame

    # Prefer Windows-friendly backends
    cap, used_be = None, None
    for be in (cv2.CAP_MSMF, cv2.CAP_DSHOW, cv2.CAP_ANY):
        try:
            tmp = cv2.VideoCapture(S.cam_index, be)
            if tmp is not None and tmp.isOpened():
                cap, used_be = tmp, be
                break
            if tmp is not None: tmp.release()
        except Exception:
            pass

    if cap is None or not cap.isOpened():
        S.running = False
        return

    S.cap_backend = used_be
    safe_set(cap, cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
    safe_set(cap, cv2.CAP_PROP_FRAME_WIDTH, 1280)
    safe_set(cap, cv2.CAP_PROP_FRAME_HEIGHT, 720)

    face_cascade = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")

    while S.running:
        ok, frame = cap.read()
        if not ok or frame is None:
            time.sleep(0.03)
            continue

        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        cv2.equalizeHist(gray, gray)  # low-light boost

        faces = face_cascade.detectMultiScale(
            gray, scaleFactor=1.05, minNeighbors=3, minSize=(40, 40)
        )
        for (x, y, w, h) in faces:
            cv2.rectangle(frame, (x, y), (x + w, y + h), (80, 220, 80), 2)
        S.faces_count = len(faces)

        now_ts = time.time()
        if len(faces) > 0:
            S.last_seen_ts = now_ts
            if S.first_seen_ts is None:
                S.first_seen_ts = now_ts
            if S.phase == "idle" and not S.ui_latched:
                S.ui_latched = True
                S.latched_since = now_ts

        # -------- FSM --------
        if S.phase == "prep":
            if time.time() >= S.prep_end:
                S.phase = "countdown"
                S.countdown_end = time.time() + 25
                S.ui_msg = "Verification started. Complete within 25 seconds."

        elif S.phase == "countdown":
            left = int(S.countdown_end - time.time())
            # tolerate 2s flicker in presence
            recent_presence = (time.time() - (S.last_seen_ts or 0)) < 2.0

            if left <= 0:
                S.attempts += 1
                if S.attempts >= DEFAULT_CONFIG["verify"]["max_attempts"]:
                    snap = jpeg_bytes_from_bgr(frame, 90)
                    if pil_verify(snap): S.evidence_jpg = snap
                    S.phase = "blocked"; S.ui_msg = "Failed 3x. Blocked for today."
                    _finalize_blocked_now()  # auto-finalize
                else:
                    S.phase = "idle"
                    S.ui_msg = f"Not verified in time (attempt {S.attempts})."
                    S.qr_verified = False; S.rfid_verified = False; S.evidence_jpg = None
                    # keep latched; user can choose again

            else:
                if S.method == "face":
                    if (S.faces_count > 0 or recent_presence) and S.evidence_jpg is None:
                        emp_id, name = ("Emp_Unknown", "Unknown")
                        if identify_face:
                            try:
                                out = identify_face(frame)
                                if out and len(out) == 2:
                                    emp_id, name = out[0] or emp_id, out[1] or name
                            except Exception:
                                pass
                        S.emp_id, S.name = emp_id, name
                        jpg = jpeg_bytes_from_bgr(frame, 92)
                        if pil_verify(jpg):
                            S.evidence_jpg = jpg; S.ui_msg = f"Face captured ({emp_id})."
                            S.phase = "success"
                            _finalize_success_now()  # auto-finalize

                elif S.method == "qr":
                    if not S.qr_verified:
                        try: qr_text = read_qr_from_frame(frame)
                        except TypeError: qr_text = None
                        if qr_text:
                            S.qr_verified = True
                            try: out = resolve_emp_from_token(qr_text) if resolve_emp_from_token else None
                            except Exception: out = None
                            eid, nm = (out if (out and len(out) == 2) else fallback_from_token(qr_text))
                            S.emp_id, S.name = eid, nm
                            S.ui_msg = f"QR OK ({eid}). Look at the camera."
                    else:
                        if (S.faces_count > 0 or recent_presence) and S.evidence_jpg is None:
                            jpg = jpeg_bytes_from_bgr(frame, 92)
                            if pil_verify(jpg):
                                S.evidence_jpg = jpg; S.ui_msg = "Photo captured after QR."
                                S.phase = "success"
                                _finalize_success_now()
                        # fallback if no face after ~8s (5s prep + ~3s slack)
                        elif (time.time() - (S.latched_since or time.time())) > 8 and S.evidence_jpg is None:
                            jpg = jpeg_bytes_from_bgr(frame, 90)
                            if pil_verify(jpg):
                                S.evidence_jpg = jpg; S.ui_msg = "Photo captured (no-face fallback)."
                                S.phase = "success"
                                _finalize_success_now()

                elif S.method == "rfid":
                    if S.rfid_token and not S.rfid_verified:
                        try: out = resolve_emp_from_token(S.rfid_token) if resolve_emp_from_token else None
                        except Exception: out = None
                        eid, nm = (out if (out and len(out) == 2) else fallback_from_token(S.rfid_token))
                        S.emp_id, S.name = eid, nm
                        S.rfid_verified = True; S.ui_msg = f"RFID OK ({eid}). Look at the camera."
                    else:
                        if S.rfid_verified and (S.faces_count > 0 or recent_presence) and S.evidence_jpg is None:
                            jpg = jpeg_bytes_from_bgr(frame, 92)
                            if pil_verify(jpg):
                                S.evidence_jpg = jpg; S.ui_msg = "Photo captured after RFID."
                                S.phase = "success"
                                _finalize_success_now()
                        elif S.rfid_verified and (time.time() - (S.latched_since or time.time())) > 8 and S.evidence_jpg is None:
                            jpg = jpeg_bytes_from_bgr(frame, 90)
                            if pil_verify(jpg):
                                S.evidence_jpg = jpg; S.ui_msg = "Photo captured (no-face fallback)."
                                S.phase = "success"
                                _finalize_success_now()

        # diagnostics overlay
        S.tick += 1
        overlay = f"T:{S.tick} PID:{os.getpid()} P:{S.phase[:3]} M:{(S.method or '-')[:3]}"
        if S.phase == "prep":
            overlay += f" L{int(max(0, S.prep_end - time.time()))}s"
        elif S.phase == "countdown":
            overlay += f" L{int(max(0, S.countdown_end - time.time()))}s"
        cv2.putText(frame, overlay, (8, 24),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 255), 2, cv2.LINE_AA)

        with frame_lock:
            latest_frame = frame

        time.sleep(0.01)

    cap.release()

# ----------------- Flask app -----------------
app = Flask(__name__)

@app.after_request
def add_headers(resp):
    resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    resp.headers["Pragma"] = "no-cache"
    resp.headers["Expires"] = "0"
    resp.headers["Access-Control-Allow-Origin"] = "*"
    resp.headers["Access-Control-Allow-Headers"] = "Content-Type"
    resp.headers["Access-Control-Allow-Methods"] = "GET,POST,OPTIONS"
    return resp

@app.get("/healthz")
def healthz():
    return jsonify({"ok": True, "running": S.running, "pid": os.getpid()})

@app.route("/video")
def video():
    def gen():
        while True:
            with frame_lock:
                frame = latest_frame.copy() if latest_frame is not None else None
            if frame is None:
                time.sleep(0.03); continue
            jpg = jpeg_bytes_from_bgr(frame, 80)
            yield (b"--frame\r\n"
                   b"Content-Type: image/jpeg\r\n"
                   b"Cache-Control: no-cache\r\n"
                   b"Pragma: no-cache\r\n\r\n" + jpg + b"\r\n")
    return Response(gen(), mimetype="multipart/x-mixed-replace; boundary=frame")

@app.post("/start")
def api_start():
    data = request.get_json(force=True, silent=True) or {}
    S.cam_index = int(data.get("cam_index", 0))
    if not S.running:
        S.running = True
        threading.Thread(target=capture_loop, daemon=True).start()
        return jsonify({"ok": True, "msg": "camera started"})
    return jsonify({"ok": True, "msg": "already running"})

@app.post("/stop")
def api_stop():
    S.running = False
    return jsonify({"ok": True})

@app.post("/choose")
def api_choose():
    data = request.get_json(force=True, silent=True) or {}
    S.method = data.get("method")
    S.rfid_token = data.get("rfid_token", "").strip() if S.method == "rfid" else ""
    S.phase = "prep"; S.prep_end = time.time() + 5
    S.ui_msg = "Get ready. Starting in 5 seconds."
    S.qr_verified = False; S.rfid_verified = False; S.evidence_jpg = None
    S.ui_latched = True
    if S.latched_since is None: S.latched_since = time.time()
    return jsonify({"ok": True})

@app.post("/action")
def api_action():
    data = request.get_json(force=True, silent=True) or {}
    S.action = data.get("action", "Entry")
    return jsonify({"ok": True})

@app.get("/state")
def api_state():
    left_prep = int(max(0, S.prep_end - time.time())) if S.phase == "prep" else 0
    left_cd   = int(max(0, S.countdown_end - time.time())) if S.phase == "countdown" else 0
    return jsonify({
        "running": S.running,
        "faces": S.faces_count,
        "person_present": S.faces_count > 0,
        "phase": S.phase,
        "attempts": S.attempts,
        "method": S.method,
        "action": S.action,
        "prep_left": left_prep,
        "countdown_left": left_cd,
        "ui_msg": S.ui_msg,
        "emp_id": S.emp_id,
        "name": S.name,
        "ui_latched": S.ui_latched,
        "tick": S.tick,
        "pid": os.getpid(),
    })

@app.post("/finalize")
def api_finalize():
    # Kept for compatibility; with auto-finalize this will usually be a noop.
    if S.phase in ("success","blocked"):
        # If someone hit this mid-flight, finalize accordingly.
        if S.phase == "success" and S.evidence_jpg:
            _finalize_success_now()
            return jsonify({"ok": True, "status":"success_logged"})
        if S.phase == "blocked":
            _finalize_blocked_now()
            return jsonify({"ok": True, "status":"blocked_logged"})
    return jsonify({"ok": True, "status":"noop"})

def run(host="127.0.0.1", port=8765):
    app.run(host=host, port=port, debug=False, threaded=True, use_reloader=False)

# entrypoint for subprocess
if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    run(host=args.host, port=args.port)

