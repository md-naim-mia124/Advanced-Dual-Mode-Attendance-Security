# services/face_registry.py

"""
Registry & Vault Director
Executes complex structural modifications to the biometric database. Handles identity 
splintering, unification (merges), safe archival (soft deletion), and enforces vector-matching 
thresholds to prevent accidental corruption during data transfers.
"""

import os
import json
import shutil
import sqlite3
import pickle
import numpy as np
from datetime import datetime
from typing import List, Tuple
from pathlib import Path
import streamlit as st 

from core.database import conn_registry, conn_attendance, get_next_id
from core.indexer import INDEX
from config.settings import PHOTOS_DIR
from core.face_id import _load_all_encodings_from_db
from core.mappings import (
    sync_mappings_on_label_rename, remove_mapping, 
    add_or_update_mapping, get_mappings_for_emp, migrate_mapping
)
from services.employee_info import (
    migrate_employee_metadata, remove_employee_metadata, 
    get_employee_info, update_employee_info
)

def clear_face_cache():
    """Flushes active in-memory biometric data, forcing a clean reload on the next query."""
    try:
        _load_all_encodings_from_db.clear()
        st.cache_data.clear()
    except Exception: 
        pass

def rebuild_index():
    """Signals the FAISS engine to rebuild the internal mapping matrices to reflect new configurations."""
    clear_face_cache()
    INDEX.rebuild()
    st.session_state["face_cache_token"] = st.session_state.get("face_cache_token", 0) + 1

def list_faces(category=None, force_reload_db=False):
    """Parses and returns a comprehensive index of entities within the specified category constraint."""
    if force_reload_db: clear_face_cache()
    
    q = "SELECT person_id, label, category, sample_paths, created_at FROM faces_registry WHERE deleted_at IS NULL"
    args = []
    
    if category: 
        q += " AND category=?"
        args = [category]
        
    with conn_registry() as c:
        return [{"person_id": p, "label": l, "category": cat, "samples": json.loads(s or "[]"), "created_at": ca} 
                for p, l, cat, s, ca in c.execute(q, args).fetchall()]

def _update_logs_history(old_id: str, new_id: str):
    """Propagates identifier modifications retroactively across the historical attendance logging table."""
    try:
        new_name = new_id.split("_")[1] if "_" in new_id and new_id.startswith("EMP") else new_id
        with conn_attendance() as conn:
            conn.execute("UPDATE attendance SET emp_id=?, name=? WHERE emp_id=?", (new_id, new_name, old_id))
            conn.commit()
    except Exception as e: 
        print(f"Log propagation failure: {e}")

def _auto_recover_vault_data(conn, current_emb_blob, target_category, new_id, threshold=0.60):
    """
    Automated historical data recovery utility. 
    Searches the isolated vault for deleted structures matching the newly supplied biometric vector, 
    and automatically restores associated metadata if the similarity score breaches the given threshold.
    """
    if not current_emb_blob: return
    try:
        curr_vec = pickle.loads(current_emb_blob)
        clean_name = new_id.split("_")[1].lower() if "_" in new_id and target_category == 'known' else None
        
        cursor = conn.execute("SELECT person_id, label, embedding FROM faces_registry WHERE category=? AND person_id != ?", (target_category, new_id))
        for old_id, old_label, old_blob in cursor.fetchall():
            match_found = False
            
            # Step 1: Geometric evaluation of the biometric array
            if old_blob:
                old_vec = pickle.loads(old_blob)
                sim = np.dot(curr_vec, old_vec) / (np.linalg.norm(curr_vec) * np.linalg.norm(old_vec) + 1e-8)
                if sim >= threshold: 
                    match_found = True
            
            # Step 2: String nomenclature heuristic as fallback execution
            if not match_found and clean_name and target_category == 'known':
                old_clean_name = old_label.split("_")[1].lower() if "_" in old_label else ""
                if clean_name == old_clean_name and old_clean_name: 
                    match_found = True
            
            if match_found:
                if target_category == 'known':
                    meta = get_employee_info(old_id)
                    update_employee_info(new_id, meta.get("email"), meta.get("hourly_rate"))
                    qr, rfid = get_mappings_for_emp(old_id)
                    if qr or rfid: 
                        add_or_update_mapping(new_id, qr, rfid)
                _update_logs_history(old_id, new_id)
                break 
    except Exception as e: 
        print(f"Vault Data Recovery Fault: {e}")

def smart_transfer_identity(old_label: str, new_label: str, target_category: str, threshold=0.60) -> Tuple[bool, str]:
    """
    Primary interface for mutating a registered entity's parameters or categorical classification.
    Manages filesystem alignment concurrently with SQL table alterations.
    """
    with conn_registry() as c:
        row = c.execute("SELECT category, embedding FROM faces_registry WHERE label=? AND deleted_at IS NULL", (old_label,)).fetchone()
    if not row: 
        return False, "Target identity is unresolvable or missing from the active registry."
        
    current_cat, emb_blob = row
    is_cross_tab = (current_cat != target_category)
    
    src_base = PHOTOS_DIR / ("known" if current_cat == 'known' else ("suspicious" if current_cat == 'suspicious' else "unknowns"))
    dst_base = PHOTOS_DIR / ("known" if target_category == 'known' else ("suspicious" if target_category == 'suspicious' else "unknowns"))
    src_folder, dst_folder = src_base / old_label, dst_base / new_label
    dst_base.mkdir(parents=True, exist_ok=True)

    try:
        # File System Level operations
        if src_folder.exists():
            if dst_folder.exists():
                for item in os.listdir(src_folder): 
                    shutil.move(str(src_folder/item), str(dst_folder/item))
                shutil.rmtree(src_folder)
            else: 
                shutil.move(str(src_folder), str(dst_folder))
        
        now = datetime.now().isoformat()
        with conn_registry() as c:
            c.execute("UPDATE faces_registry SET deleted_at=? WHERE label=?", (now, old_label))
            c.execute("INSERT OR REPLACE INTO faces_registry (person_id, label, category, embedding, created_at, updated_at, deleted_at) VALUES (?, ?, ?, ?, ?, ?, NULL)", 
                      (new_label, new_label, target_category, emb_blob, now, now))
            
            _auto_recover_vault_data(c, emb_blob, target_category, new_label, threshold=threshold)

            if is_cross_tab:
                remove_mapping(old_label)
                remove_employee_metadata(old_label)
            else:
                migrate_mapping(old_label, new_label)
                migrate_employee_metadata(old_label, new_label)
                _update_logs_history(old_label, new_label)
            c.commit()
            
        rebuild_index()
        return True, f"Operation completed successfully. Identity transitioned to {new_label}"
    except Exception as e: 
        return False, str(e)

def rename_label(old_label, new_label, new_category=None, threshold=0.60):
    """Facade helper for executing standard naming updates within the registry."""
    if not new_category:
        with conn_registry() as c:
            row = c.execute("SELECT category FROM faces_registry WHERE label=?", (old_label,)).fetchone()
            new_category = row[0] if row else "unknown"
    return smart_transfer_identity(old_label, new_label, new_category, threshold=threshold)

def merge_labels(src_labels: List[str], dst_label: str, threshold=0.75):
    """
    Unifies disparate identities. Confirms structural safety by validating the cosine similarity 
    between source and destination vectors before executing the transition payload.
    """
    with conn_registry() as c:
        dst_row = c.execute("SELECT category, embedding FROM faces_registry WHERE label=? AND deleted_at IS NULL", (dst_label,)).fetchone()
        if not dst_row: return
        dst_cat, dst_blob = dst_row
        dst_vec = pickle.loads(dst_blob)
        
    for src in src_labels:
        if src == dst_label: continue
        with conn_registry() as c:
            src_row = c.execute("SELECT category, embedding FROM faces_registry WHERE label=? AND deleted_at IS NULL", (src,)).fetchone()
            if not src_row or src_row[0] != dst_cat: continue
            
            # Security Gate: Ensures we don't merge completely unrelated faces
            if src_row[1]:
                sim = np.dot(pickle.loads(src_row[1]), dst_vec) / (np.linalg.norm(pickle.loads(src_row[1])) * np.linalg.norm(dst_vec) + 1e-8)
                if sim < threshold: 
                    continue
                    
        smart_transfer_identity(src, dst_label, dst_cat, threshold=threshold)
        
    rebuild_index()

def split_identity(src_label: str, new_label: str, target_category: str, sample_subset_paths: List[str], threshold=0.60):
    """
    Resolves categorization collision by partitioning distinct snapshots from a mixed folder 
    and forging an entirely new operational identity matrix.
    """
    dst_base = PHOTOS_DIR / ("known" if target_category == 'known' else ("suspicious" if target_category == 'suspicious' else "unknowns"))
    new_folder = dst_base / new_label
    new_folder.mkdir(parents=True, exist_ok=True)
    
    moved_paths = []
    for p in sample_subset_paths:
        if os.path.exists(p):
            dst = new_folder / os.path.basename(p)
            shutil.move(p, dst)
            moved_paths.append(str(dst))
            
    if not moved_paths: 
        return False, "System Error: No valid image assets were transferred."

    # Compute a distinct biometric embedding for the newly isolated identity
    new_emb = None
    try:
        from core.face_id import get_face_app
        import cv2
        app = get_face_app()
        img = cv2.imread(moved_paths[0])
        res = app.get(img)
        if res:
            new_emb = sorted(res, key=lambda x: x.bbox[2]*x.bbox[3], reverse=True)[0].embedding
    except Exception as e: 
        print(f"Feature Extraction Fault during Split: {e}")

    now = datetime.now().isoformat()
    with conn_registry() as c:
        c.execute("""INSERT OR REPLACE INTO faces_registry 
                   (person_id, label, category, embedding, sample_paths, created_at, updated_at, deleted_at) 
                   VALUES (?, ?, ?, ?, ?, ?, ?, NULL)""", 
                  (new_label, new_label, target_category, pickle.dumps(new_emb) if new_emb is not None else None, json.dumps(moved_paths), now, now))
        
        _auto_recover_vault_data(c, pickle.dumps(new_emb) if new_emb is not None else None, target_category, new_label, threshold=threshold)
        
        old_row = c.execute("SELECT sample_paths FROM faces_registry WHERE label=?", (src_label,)).fetchone()
        if old_row:
            old_paths = [p for p in json.loads(old_row[0]) if p not in sample_subset_paths]
            if not old_paths: 
                c.execute("UPDATE faces_registry SET deleted_at=? WHERE label=?", (now, src_label))
            else: 
                c.execute("UPDATE faces_registry SET sample_paths=? WHERE label=?", (json.dumps(old_paths), now, src_label))
        c.commit()
    
    rebuild_index()
    return True, f"Data successfully partitioned. New identity profile formalized for {new_label}"

def soft_delete_label(label):
    """Archives an identity by flagging it within the database rather than initiating physical asset destruction."""
    with conn_registry() as c:
        c.execute("UPDATE faces_registry SET deleted_at=? WHERE label=?", (datetime.now().isoformat(), label))
        c.commit()
    remove_mapping(label)
    remove_employee_metadata(label)
    rebuild_index()

def restore_label(label) -> Tuple[bool, str]:
    """Reactivates an archived entity by lifting the database suspension flags and restoring internal map relations."""
    trash_base, trash_folder = PHOTOS_DIR / "trash", PHOTOS_DIR / "trash" / label
    with conn_registry() as c:
        row = c.execute("SELECT category FROM faces_registry WHERE label=?", (label,)).fetchone()
        if not row: return False, "Target identity is unresolvable in the active archive."
        category = row[0]
        target_base = PHOTOS_DIR / ("known" if category == 'known' else ("suspicious" if category == 'suspicious' else "unknowns"))
        target_base.mkdir(parents=True, exist_ok=True)
        target_folder = target_base / label
        
        if trash_folder.exists():
            if target_folder.exists(): 
                shutil.rmtree(target_folder)
            shutil.move(str(trash_folder), str(target_base))
            restored_paths = [str(target_folder / f) for f in os.listdir(target_folder) if f.lower().endswith(('.jpg','.png'))]
            c.execute("UPDATE faces_registry SET deleted_at=NULL, sample_paths=? WHERE label=?", (json.dumps(restored_paths), label))
            c.commit()
            rebuild_index()
            return True, f"Reactivation successful. Identifier '{label}' is online."
            
        return False, "Target physical structures are unresolvable."