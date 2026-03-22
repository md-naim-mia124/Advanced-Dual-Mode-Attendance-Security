# core/camera_loop.py

import cv2, time, threading
import numpy as np
from dataclasses import dataclass
from typing import Callable, List, Tuple, Optional
from core.detector import detect_faces
from core.reid import color_signature, iou
from core.embeddings import face_to_vec
from core.indexer import INDEX

@dataclass
class LoopConfig:
    frame_skip: int = 3
    max_tracks: int = 5
    adaptive: bool = True
    motion_threshold: float = 8.0
    alpha: float = 0.6
    source: int = 0

class CameraHealth:
    fps: float = 0.0
    status: str = "Idle"
HEALTH = CameraHealth()

def _downscale(frame):
    """Dynamically scale down high-resolution frames to optimize processing speed."""
    h, w = frame.shape[:2]
    scale = 720.0 / h if h >= 900 else (480.0 / h if h >= 600 else 1.0)
    return cv2.resize(frame, (int(w * scale), int(h * scale))) if scale < 0.99 else frame

def _motion(prev_gray, gray):
    """Calculate the average pixel difference between two frames to detect motion."""
    if prev_gray is None: return 0.0
    diff = cv2.absdiff(prev_gray, gray)
    blur = cv2.GaussianBlur(diff, (9, 9), 0)
    return float(np.mean(blur))

# -------- Verify Loop: Live preview + presence detection + optional one-shot capture
def run_verify_loop(
    cfg: LoopConfig,
    on_capture: Callable[[np.ndarray], None],
    stop_flag: threading.Event,
    on_preview: Optional[Callable[[np.ndarray], None]] = None,
    presence_cb: Optional[Callable[[bool], None]] = None
):
    """
    Runs the camera stream for the verification (check-in/out) process.
    It handles motion detection and identifies if a person is consistently present 
    in front of the camera before triggering the verification logic.
    """
    cap = cv2.VideoCapture(cfg.source, cv2.CAP_MSMF)
    HEALTH.status = "Verify Running"
    prev_gray = None; t0 = time.time(); frames = 0; n = 0; present = False; still_count = 0
    
    try:
        while not stop_flag.is_set():
            ok, frame = cap.read()
            if not ok:
                HEALTH.status = "Camera Read Fail"
                time.sleep(0.15)
                continue

            frame = _downscale(frame)
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            m = _motion(prev_gray, gray); prev_gray = gray
            frames += 1; n += 1

            # Push preview every frame for a smooth UI stream
            if on_preview: 
                try: on_preview(frame)
                except: pass

            # Perform heavy processing (face detection) only on every Nth frame
            if n % max(1, cfg.frame_skip) == 0:
                boxes = detect_faces(frame)

                # Presence logic: Face detected + minimum motion implies someone is standing there
                new_present = len(boxes) > 0 and m >= (cfg.motion_threshold / 3.0)
                if new_present: still_count += 1
                else: still_count = max(0, still_count - 1)

                # Require 2 consecutive successful checks to confirm presence
                now_present = still_count >= 2  
                if now_present != present:
                    present = now_present
                    if presence_cb:
                        try: presence_cb(present)
                        except: pass

            # Calculate and update FPS every second
            if time.time() - t0 >= 1.0:
                HEALTH.fps = frames / (time.time() - t0); t0 = time.time(); frames = 0
    finally:
        cap.release(); HEALTH.status = "Idle"


# -------- Watch Loop: Stream-safe continuous tracking and Re-ID
def run_watch_loop(cfg: LoopConfig, on_event: Callable, draw_overlay: bool, stop_flag: threading.Event):
    """
    Runs the continuous security monitoring loop.
    It tracks individuals across frames using Intersection over Union (IoU), 
    color signatures, and facial embeddings to maintain consistent IDs (Re-ID).
    """
    cap = cv2.VideoCapture(cfg.source, cv2.CAP_MSMF)
    HEALTH.status = "Watch Running"; prev_gray = None; t0 = time.time(); frames = 0; n = 0
    tracks: List[Tuple[str, Tuple[int, int, int, int], np.ndarray]] = []
    
    try:
        while not stop_flag.is_set():
            ok, frame = cap.read()
            if not ok:
                HEALTH.status = "Camera Read Fail"; time.sleep(0.15); continue
                
            frame = _downscale(frame); gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            m = _motion(prev_gray, gray); prev_gray = gray; frames += 1; n += 1
            
            if n % max(1, cfg.frame_skip) == 0:
                boxes = detect_faces(frame); new_tracks = []
                
                # Process each detected face for tracking and identification
                for box in boxes:
                    x1, y1, x2, y2 = map(int, box); crop = frame[max(0, y1):y2, max(0, x1):x2]
                    vec = face_to_vec(crop); lbl, dist = INDEX.search(vec, 1)
                    
                    # Assign a temporary Unknown ID if face is not recognized
                    if not lbl or dist > 0.35: lbl = "UVP_No-" + str(int(time.time()) % 1000).zfill(3)
                    col = color_signature(frame, box)
                    
                    # Track continuity: Find the best matching track from the previous frame using IoU
                    best_i, best_u = -1, 0.0
                    for i, (pl, pb, pcol) in enumerate(tracks):
                        u = iou(pb, box)
                        if u > best_u: best_u, best_i = u, i
                        
                    # If a matching track is found, combine embedding distance and color signature for scoring
                    if best_i >= 0:
                        cont = float(np.dot(col, tracks[best_i][2]))
                        score = cfg.alpha * (1.0 - dist) + (1 - cfg.alpha) * cont
                        if score >= 0.3: lbl = tracks[best_i][0]
                        
                    new_tracks.append((lbl, box, col))
                
                tracks = new_tracks[:cfg.max_tracks]
                
                # Render tracking bounding boxes and labels on the frame
                if draw_overlay:
                    for lbl, (x1, y1, x2, y2), _ in tracks:
                        cv2.rectangle(frame, (x1, y1), (x2, y2), (0, 255, 0), 1)
                        cv2.putText(frame, lbl, (x1, max(0, y1 - 5)), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 255, 0), 1)
                        
                # Dispatch tracking events to the main system
                for lbl, _, __ in tracks: 
                    try: on_event(lbl, frame)
                    except: pass
                    
            if time.time() - t0 >= 1.0: HEALTH.fps = frames / (time.time() - t0); t0 = time.time(); frames = 0
    finally:
        cap.release(); HEALTH.status = "Idle"
