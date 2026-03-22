# core/mappings.py

import json
import streamlit as st
from pathlib import Path
from typing import Tuple
from config.settings import DATA_DIR

MAPPINGS_FILE = Path(DATA_DIR) / "mappings.json"

@st.cache_data(ttl=5)
def load_mappings() -> Tuple[dict, dict]:
    """Loads QR and RFID mappings from the configuration JSON file."""
    if not MAPPINGS_FILE.exists():
        return {}, {}
    try:
        with open(MAPPINGS_FILE, "r") as f:
            data = json.load(f)
            qr_map = data.get("qr", {})
            rfid_map = data.get("rfid", {})
            return qr_map, rfid_map
    except Exception as e:
        print(f"Error loading mappings.json: {e}")
        return {}, {}

def save_mappings(qr_map: dict, rfid_map: dict):
    """Persists updated maps to JSON and clears the Streamlit cache to force refresh."""
    try:
        with open(MAPPINGS_FILE, "w") as f:
            json.dump({"qr": qr_map, "rfid": rfid_map}, f, indent=4)
        
        try: 
            st.cache_data.clear()
        except Exception: 
            pass
        
    except Exception as e:
        print(f"Error saving mappings.json: {e}")

def remove_mapping(emp_id: str):
    """
    Isolates and scrubs all QR/RFID associations linked to a specific employee ID.
    Vital for preventing unauthorized access if an ID transitions to 'Unknown' or 'Suspicious'.
    """
    qr_map, rfid_map = load_mappings()
    
    q_keys = [k for k, v in qr_map.items() if v == emp_id]
    for k in q_keys: 
        del qr_map[k]
        
    r_keys = [k for k, v in rfid_map.items() if v == emp_id]
    for k in r_keys: 
        del rfid_map[k]
        
    save_mappings(qr_map, rfid_map)
    print(f"[Mappings] Isolated: Data removed for {emp_id}")

def migrate_mapping(old_id: str, new_id: str):
    """Transfers established QR/RFID associations when an employee's label is updated."""
    qr_map, rfid_map = load_mappings()
    changed = False
    
    # Process QR migration
    for k, v in list(qr_map.items()):
        if v == old_id:
            qr_map[k] = new_id
            changed = True
            
    # Process RFID migration
    for k, v in list(rfid_map.items()):
        if v == old_id:
            rfid_map[k] = new_id
            changed = True
            
    if changed:
        save_mappings(qr_map, rfid_map)
        print(f"[Mappings] Migrated: {old_id} -> {new_id}")

def add_or_update_mapping(emp_id: str, qr_id: str, rfid_id: str):
    """Assigns or updates authentication tokens, enforcing a strict 1:1 mapping rule."""
    qr_map, rfid_map = load_mappings()

    if qr_id and qr_id.strip():
        clean_qr = qr_id.strip()
        keys_to_del = [k for k, v in qr_map.items() if v == emp_id or k == clean_qr]
        for k in keys_to_del: 
            del qr_map[k]
        qr_map[clean_qr] = emp_id

    if rfid_id and rfid_id.strip():
        clean_rfid = rfid_id.strip().upper()
        keys_to_del = [k for k, v in rfid_map.items() if v == emp_id or k == clean_rfid]
        for k in keys_to_del: 
            del rfid_map[k]
        rfid_map[clean_rfid] = emp_id

    save_mappings(qr_map, rfid_map)

def get_mappings_for_emp(emp_id: str) -> Tuple[str, str]:
    """Retrieves the active QR and RFID tokens linked to the specified employee."""
    qr_map, rfid_map = load_mappings()
    qr_id = next((k for k, v in qr_map.items() if v == emp_id), "")
    rfid_id = next((k for k, v in rfid_map.items() if v == emp_id), "")
    return qr_id, rfid_id

def sync_mappings_on_label_rename(old_label: str, new_label: str) -> bool:
    """Synchronizes the JSON registry following an entity rename operation."""
    migrate_mapping(old_label, new_label)
    return True