# scripts/insert_image_as_embedding.py

"""
Biometric Injection Utility
Facilitates the manual extraction and database insertion of facial embeddings from static images using InsightFace.

Usage:
  python scripts/insert_image_as_embedding.py --image path/to/photo.jpg --label "Alice"

Dependencies:
- insightface, opencv-python, numpy.
- Requires corresponding model files to be present in the designated 'models/' directory.
"""

import argparse
import sqlite3
import pickle
import os
from datetime import datetime

# Attempt conditional imports to ensure script fails gracefully if dependencies are missing
try:
    import cv2
    from insightface.app import FaceAnalysis
    import numpy as np
except ImportError:
    cv2 = None
    FaceAnalysis = None
    np = None

DB_PATH = os.path.join('data', 'faces_registry.db')

def insert_embedding(label: str, emb_blob: bytes):
    """
    Inserts a serialized facial embedding into the SQLite registry database.
    Dynamically identifies available columns to ensure compatibility.
    """
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    now = datetime.now().isoformat()

    cur.execute("PRAGMA table_info(faces_registry)")
    cols = [r[1] for r in cur.fetchall()]
    
    to_insert = {}
    if 'label' in cols:
        to_insert['label'] = label
    if 'embedding' in cols:
        to_insert['embedding'] = emb_blob
    if 'created_at' in cols:
        to_insert['created_at'] = now
    if 'deleted_at' in cols:
        to_insert['deleted_at'] = None

    if not to_insert:
        raise RuntimeError(f"Database Error: No insertable columns found in faces_registry. Discovered columns: {cols}")

    keys = ','.join(to_insert.keys())
    placeholders = ','.join(['?'] * len(to_insert))
    sql = f"INSERT INTO faces_registry ({keys}) VALUES ({placeholders})"
    
    cur.execute(sql, list(to_insert.values()))
    conn.commit()
    conn.close()

def compute_embedding_from_image(image_path: str, model_root: str = 'models'):
    """
    Processes an image through the InsightFace pipeline to extract a normalized 512-dimensional feature vector.
    """
    if FaceAnalysis is None or cv2 is None or np is None:
        raise RuntimeError("Dependency Error: Missing required packages. Execute: pip install insightface opencv-python numpy")

    if not os.path.exists(image_path):
        raise FileNotFoundError(f"Image not found at path: {image_path}")

    app = FaceAnalysis(name='buffalo_l', root=model_root)
    app.prepare(ctx_id=-1)

    img_bgr = cv2.imread(image_path)
    if img_bgr is None:
        raise RuntimeError("I/O Error: OpenCV failed to decode the provided image.")

    img_rgb = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2RGB)
    faces = app.get(img_rgb)
    
    if not faces:
        raise RuntimeError("Inference Error: No facial structures detected within the image.")

    # Isolate the primary facial embedding and normalize the vector
    emb = faces[0].embedding
    emb = np.asarray(emb, dtype=np.float32)
    emb /= np.linalg.norm(emb) + 1e-6
    emb_blob = pickle.dumps(emb)
    
    return emb_blob

def main():
    """Main execution routine for command-line arguments."""
    parser = argparse.ArgumentParser(description="Inject facial embeddings directly into the system registry.")
    parser.add_argument('--image', required=True, help="Path to the source image.")
    parser.add_argument('--label', required=True, help="Identity label to associate with the embedding.")
    parser.add_argument('--model-root', default='models', help="Directory containing the InsightFace model weights.")
    args = parser.parse_args()

    if not os.path.exists(DB_PATH):
        print(f"Error: Target database not located at {DB_PATH}")
        return 2

    try:
        emb_blob = compute_embedding_from_image(args.image, args.model_root)
    except Exception as e:
        print(f"Error computing embedding: {e}")
        return 3

    try:
        insert_embedding(args.label, emb_blob)
        print(f"Successfully inserted embedding for identity: {args.label}")
    except Exception as e:
        print(f"Error executing database insertion: {e}")
        return 4

    return 0

if __name__ == '__main__':
    raise SystemExit(main())
