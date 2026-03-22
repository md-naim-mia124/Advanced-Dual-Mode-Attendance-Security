# scripts/insert_test_face.py

"""
Diagnostic Identity Injection Utility
Facilitates the generation and insertion of randomized, synthetic biometric embeddings 
into the primary registry database. Designed for load testing, indexing validation, 
and system diagnostics without requiring actual camera hardware or physical subjects.

Usage:
  python scripts/insert_test_face.py --label "Test_User_01" --dim 512

Implementation Details:
- The script dynamically inspects the `faces_registry` schema to ensure forward compatibility.
- Embeddings are generated as 32-bit float NumPy arrays and serialized via Pickle, 
  adhering to the standard InsightFace vector format expected by the FAISS indexer.
- Includes a fallback generation method if NumPy is unavailable in the execution environment.
"""

import sqlite3
import pickle
import argparse
from datetime import datetime
import os

try:
    import numpy as np
except ImportError:
    np = None
    import random

DB_PATH = os.path.join('data', 'faces_registry.db')

def main(label='TEST_USER', dim=512):
    """
    Executes the synthetic biometric generation and database insertion sequence.
    """
    if not os.path.exists(DB_PATH):
        print(f"System Error: Target database not found at expected path: {DB_PATH}")
        return 1

    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()

    cur.execute("PRAGMA table_info(faces_registry)")
    cols = [r[1] for r in cur.fetchall()]
    
    if not cols:
        print("Schema Error: The 'faces_registry' table is missing or uninitialized.")
        return 1

    # Generate synthetic high-dimensional vector
    if np is not None:
        emb = np.random.randn(dim).astype('float32')
        # Normalize the vector to mimic true cosine-distance comparative arrays
        emb /= np.linalg.norm(emb) + 1e-8
    else:
        # Fallback generation using standard Python libraries
        emb = [random.gauss(0, 1) for _ in range(dim)]
        
    emb_blob = pickle.dumps(emb)
    now = datetime.now().isoformat()

    to_insert = {}
    
    if 'person_id' in cols:
        pass 
        
    if 'label' in cols:
        to_insert['label'] = label
        
    if 'category' in cols:
        to_insert['category'] = 'known'
        
    if 'embedding' in cols:
        to_insert['embedding'] = emb_blob
        
    if 'created_at' in cols:
        to_insert['created_at'] = now
        
    if 'updated_at' in cols:
        to_insert['updated_at'] = now
        
    if 'deleted_at' in cols:
        to_insert['deleted_at'] = None

    if not to_insert:
        print(f"Schema Mismatch: No compatible insertable columns identified. Found: {cols}")
        return 1

    keys = ','.join(to_insert.keys())
    placeholders = ','.join(['?'] * len(to_insert))
    sql = f"INSERT INTO faces_registry ({keys}) VALUES ({placeholders})"
    
    try:
        cur.execute(sql, list(to_insert.values()))
        conn.commit()
        print(f"Diagnostic Execution Complete: Inserted synthetic identity '{label}' [{dim}-dim vector].")
    except Exception as e:
        print(f"Database Insertion Fault: {e}")
        return 1
    finally:
        conn.close()
        
    return 0

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description="Inject a synthetic biometric profile into the system registry.")
    parser.add_argument('--label', default='TEST_USER', help="Identifier label for the synthetic profile.")
    parser.add_argument('--dim', type=int, default=512, help="Dimensionality of the generated vector (Default: 512 for InsightFace).")
    args = parser.parse_args()
    
    raise SystemExit(main(args.label, args.dim))
