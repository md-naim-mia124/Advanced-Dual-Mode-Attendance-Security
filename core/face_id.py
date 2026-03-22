# core/face_id.py
# Description: This module uses InsightFace to read face encodings from the database and perform identification.
# Note: The system currently uses 512-dim feature vectors.

import numpy as np
import time
from typing import Tuple, Optional, List, Dict
import streamlit as st
from config.settings import DEFAULT_CONFIG
from insightface.app import FaceAnalysis
import cv2 # cv2 is used for color conversion

# --- InsightFace Model Initializer ---
@st.cache_resource
def get_face_app():
    """
    Initializes the InsightFace FaceAnalysis model.
    """
    print("[core.face_id] Initializing InsightFace model...")
    # Using 'buffalo_l' for 512-dim embedding
    app = FaceAnalysis(name='buffalo_l', root='.')
    app.prepare(ctx_id=-1)
    print("[core.face_id] InsightFace model loaded (buffalo_l, 512-dim).")
    return app


# --- Config Helper ---
def _get_current_config() -> dict:
    """Helper to safely get config from session state or default."""
    try:
        if "config" in st.session_state:
            return st.session_state.config
    except Exception:
        pass
    return DEFAULT_CONFIG


# --- Database Encoding Loader ---
@st.cache_data(ttl=300)
def _load_all_encodings_from_db(force_reload=False) -> Tuple[List[Dict], Optional[np.ndarray]]:
    """
    Loads all face encodings from the database and returns a normalized NumPy array.
    """
    # Import inside function to prevent circular dependency with core.database
    from core.database import get_all_encodings 

    if force_reload:
        print("[core.face_id] Force reloading face encodings from database (cache bypassed)...")
    else:
        print("[core.face_id] Reloading face encodings from database (cached)...")

    loaded_data = get_all_encodings()

    valid_embs, valid_data = [], []
    for data in loaded_data:
        emb = data.get('encoding')
        # Check if the encoding is a 512-dim NumPy array
        if isinstance(emb, np.ndarray) and emb.size == 512:
            valid_embs.append(emb)
            valid_data.append(data)
        else:
            pid = data.get('person_id')
            size_info = emb.size if isinstance(emb, np.ndarray) else "N/A"
            print(f"[core.face_id] Skipping invalid embedding for {pid} (size: {size_info})")

    if not valid_embs:
        print("[core.face_id] No valid 512-dim encodings loaded from DB.")
        return [], None

    embs_np = np.stack(valid_embs).astype('float32')
    # Normalize row-wise (L2 normalization)
    embs_np /= (np.linalg.norm(embs_np, axis=1, keepdims=True) + 1e-6)  

    print(f"[core.face_id] Loaded and normalized {len(valid_data)} face encodings (512-dim).")
    return valid_data, embs_np


# --- Face Encoding Extractor ---
def get_face_encodings(frame_rgb: np.ndarray, face_location_boxes: List[Tuple]) -> List[np.ndarray]:
    """
    Extracts face encodings from the frame using InsightFace.
    """
    if frame_rgb is None or not face_location_boxes:
        return []

    face_app = get_face_app()
    encodings = []
    frame_h, frame_w = frame_rgb.shape[:2]

    for box in face_location_boxes:
        try:
            x1, y1, x2, y2 = box
            
            # Add padding to the detected face box
            pad_w = (x2 - x1) // 4
            pad_h = (y2 - y1) // 4
            
            cx1 = max(0, x1 - pad_w)
            cy1 = max(0, y1 - pad_h)
            cx2 = min(frame_w, x2 + pad_w)
            cy2 = min(frame_h, y2 + pad_h)

            cropped_rgb = frame_rgb[cy1:cy2, cx1:cx2]

            if cropped_rgb.size == 0:
                continue
                
            # InsightFace expects BGR format
            frame_bgr = cv2.cvtColor(cropped_rgb, cv2.COLOR_RGB2BGR)
            
            faces = face_app.get(frame_bgr) 

            if faces:
                # Get the embedding from the largest detected face within the cropped area
                best_face = sorted(faces, key=lambda f: f.bbox[2] * f.bbox[3], reverse=True)[0]
                if best_face.embedding is not None:
                    encodings.append(best_face.embedding)
                    
        except Exception as e:
            print(f"[core.face_id] Error extracting encoding from cropped face: {e}")

    return encodings


# --- Face Identifier ---
def identify_face(frame_rgb: np.ndarray, face_location_box: Tuple) -> Tuple[Optional[str], Optional[float]]:
    """
    Identifies the face in the input frame by comparing it with the database.
    """
    # Import inside function to prevent circular dependency with core.database
    from core.database import update_last_seen 
    
    config = _get_current_config()
    verify_cfg = config.get("verify", {})
    tolerance_cosine = verify_cfg.get("faceid_tolerance", 0.53)

    if frame_rgb is None or face_location_box is None:
        return None, None

    all_encodings_data, known_embs_np = _load_all_encodings_from_db()
    
    if not all_encodings_data or known_embs_np is None:
        return None, None

    unknown_encodings_list = get_face_encodings(frame_rgb, [face_location_box])
    
    if not unknown_encodings_list:
        return None, None

    q = unknown_encodings_list[0].astype('float32')
    # Normalize the query vector
    q /= (np.linalg.norm(q) + 1e-6)  

    try:
        # Calculate Cosine similarity
        scores = known_embs_np @ q  
        best_idx = int(np.argmax(scores))
        best_score = float(scores[best_idx])

        if best_score >= tolerance_cosine:
            matched_person_data = all_encodings_data[best_idx]
            matched_person_id = matched_person_data.get('person_id')
            matched_category = matched_person_data.get('category')

            # Only update last seen for "suspicious" categories, allowing them to be tracked.
            if matched_category == 'suspicious':
                update_last_seen(matched_person_id)

            return matched_person_id, best_score

    except Exception as e:
        print(f"[core.face_id] Error during face comparison: {e}")

    return None, None

