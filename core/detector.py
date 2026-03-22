# core/detector.py

import cv2  # OpenCV for image processing and face detection
import numpy as np
import os
from pathlib import Path  # For robust cross-platform file path handling
import streamlit as st  # Used to access session state for dynamic config updates
from config.settings import DEFAULT_CONFIG 

# Define paths relative to this file location to ensure portability
model_dir = Path(__file__).resolve().parent.parent / "models"
yunet_model_path = model_dir / "face_detection_yunet_2023mar.onnx"
_yunet_detector = None
_haar_cascade = None
_yunet_input_size = (320, 320)

def _get_current_config() -> dict:
    """Helper to safely get config from session state or fallback to default."""
    try:
        # Attempt to fetch live configuration from the active Streamlit session
        if "config" in st.session_state:
            return st.session_state.config
    except Exception:
        pass
    return DEFAULT_CONFIG

def _initialize_haar():
    """Initializes the legacy Haar Cascade detector as a fallback mechanism."""
    global _haar_cascade
    if _haar_cascade is None:
        try:
            # Load standard frontal face XML from OpenCV data
            haar_path = cv2.data.haarcascades + 'haarcascade_frontalface_default.xml'
            if os.path.exists(haar_path): 
                _haar_cascade = cv2.CascadeClassifier(haar_path)
            else: 
                print(f"Error: Haar file not found: {haar_path}"); _haar_cascade = "error"
        except Exception as e: 
            print(f"Error loading Haar: {e}"); _haar_cascade = "error"

def _initialize_yunet():
    """Lazy initialization of the YuNet deep learning face detection model."""
    global _yunet_detector
    if _yunet_detector is None:
        if yunet_model_path.exists():
            try:
                # Retrieve default threshold from config to set initial state
                default_thresh = DEFAULT_CONFIG.get("backend", {}).get("detector_threshold", 0.35)
                
                _yunet_detector = cv2.FaceDetectorYN.create(
                    model=str(yunet_model_path), config="", input_size=_yunet_input_size,
                    score_threshold=default_thresh, 
                    nms_threshold=0.3, top_k=5000 
                )
                print(f"YuNet detector initialized successfully (default_threshold={default_thresh}).")
            except Exception as e: 
                print(f"Error loading YuNet model: {e}"); _yunet_detector = "error"
        else: 
            print(f"Error: YuNet model file not found: {yunet_model_path}"); _yunet_detector = "error"

def detect_faces(frame_bgr):
    """
    Main detection function that routes the frame to either YuNet (primary) 
    or Haar Cascade (fallback) based on system configuration and availability.
    Returns a list of bounding boxes [(x1, y1, x2, y2), ...].
    """
    boxes = []
    if frame_bgr is None or frame_bgr.size == 0: return boxes
    
    # Get latest configuration to determine which detector to use
    config = _get_current_config()
    back_cfg = config.get("backend", DEFAULT_CONFIG["backend"].copy())
    detector_choice = back_cfg.get("detector", "yunet")
    
    # --- YuNet Detection Block ---
    if detector_choice == "yunet":
        _initialize_yunet()
        if _yunet_detector is not None and _yunet_detector != "error":
            try:
                # Explicitly update the score threshold from live settings
                # This ensures sensitivity sliders in the UI apply immediately without restart
                live_threshold = float(back_cfg.get("detector_threshold", 0.35))
                _yunet_detector.setScoreThreshold(live_threshold)

                # Update input size to match the current frame dimensions for accurate detection
                height, width, _ = frame_bgr.shape
                _yunet_detector.setInputSize((width, height))
                _, faces = _yunet_detector.detect(frame_bgr)
                
                if faces is not None:
                    for face in faces:
                        # Convert YuNet output (x, y, w, h) to standard box format (x1, y1, x2, y2)
                        box = list(map(int, face[:4])); x1, y1, w, h = box
                        if w > 10 and h > 10:
                            boxes.append((x1, y1, x1 + w, y1 + h))
                return boxes
            except Exception as e:
                print(f"Error during YuNet detection: {e}. Falling back to Haar.")
                # Failover to Haar if YuNet crashes during inference
                detector_choice = "haar"
        else:
            if _yunet_detector == "error": print("YuNet failed load/init. Fallback Haar.")
            else: print("YuNet not initialized. Fallback Haar.")
            detector_choice = "haar"
             
    # --- Haar Cascade Detection Block (Fallback) ---
    if detector_choice == "haar":
        _initialize_haar()
        if _haar_cascade is not None and _haar_cascade != "error":
            try:
                # Haar requires grayscale images
                gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
                detected_boxes = _haar_cascade.detectMultiScale(gray, 1.1, 5, minSize=(50, 50))
                boxes = [(x, y, x + w, y + h) for (x, y, w, h) in detected_boxes]
            except Exception as e: 
                print(f"Error during Haar detection: {e}"); boxes = []
        else:
            print("Haar Cascade detector unavailable.")
            boxes = []
            
    return boxes
