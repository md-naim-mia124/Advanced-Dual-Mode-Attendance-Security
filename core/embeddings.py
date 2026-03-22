# core/embeddings.py

import numpy as np
import pickle

def face_to_vec(face_image_bgr) -> np.ndarray:
    """
    Generates a 128-dimensional feature vector. 
    Note: Replace with actual embedding model inference (e.g., FaceNet/InsightFace).
    Currently implemented as a deterministic placeholder based on image sum.
    """
    rng = np.random.default_rng(abs(int(np.sum(face_image_bgr)) % (2**31-1)) if face_image_bgr is not None else 42)
    v = rng.random(128).astype("float32")
    v /= (np.linalg.norm(v) + 1e-8) 
    return v

def serialize_vec(v): 
    """Serializes a numpy array to bytes for database storage."""
    return pickle.dumps(v)

def deserialize_vec(b): 
    """Reconstructs a numpy array from binary database blob."""
    return pickle.loads(b)

def cosine_distance(a, b):
    """Calculates the cosine distance between two high-dimensional vectors."""
    return 1.0 - float(np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b) + 1e-8))