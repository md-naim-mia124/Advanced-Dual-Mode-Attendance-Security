# services/employee_info.py

"""
Employee Metadata Manager
Manages localized JSON storage for operational metrics tied to employee identities, 
including communication endpoints (email) and financial evaluation markers (hourly rates).
Provides logic for resolving state synchronization during identity modifications.
"""

import json
import os
from pathlib import Path

INFO_FILE = Path("data/employee_metadata.json")

def load_employee_metadata():
    """Deserializes and returns the current organizational metadata store."""
    if not INFO_FILE.exists(): 
        return {}
    try:
        with open(INFO_FILE, "r") as f: 
            return json.load(f)
    except Exception: 
        return {}

def save_employee_metadata(data):
    """Serializes the provided dictionary into the permanent metadata configuration file."""
    INFO_FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(INFO_FILE, "w") as f:
        json.dump(data, f, indent=4)

def cleanup_duplicate_metadata_by_name(data: dict, clean_name: str, keep_id: str):
    """
    Purges redundant or legacy metadata entries bound to a specific string literal (name).
    Enforces a strict 1:1 state requirement for personnel files.
    """
    target = f"_{clean_name.lower()}"
    keys_to_del = [k for k in data.keys() if k.lower().endswith(target) and k != keep_id]
    
    for k in keys_to_del:
        del data[k]
        
    return data

def migrate_employee_metadata(old_emp_id, new_emp_id):
    """
    Rebinds metadata from a legacy identifier to a newly established ID, executing cleanup.
    Essential for persisting payroll attributes during category promotions or renames.
    """
    data = load_employee_metadata()
    clean_name = new_emp_id.split("_")[1] if "_" in new_emp_id else new_emp_id
    
    if old_emp_id in data:
        data[new_emp_id] = data[old_emp_id]
        if old_emp_id != new_emp_id:
            del data[old_emp_id]
            
    data = cleanup_duplicate_metadata_by_name(data, clean_name, keep_id=new_emp_id)
    save_employee_metadata(data)
    return True

def remove_employee_metadata(emp_id):
    """
    Disassociates an entity from the metadata ledger. 
    Required when transitioning personnel out of the 'known' employee category to prevent billing errors.
    """
    data = load_employee_metadata()
    if emp_id in data:
        del data[emp_id]
        save_employee_metadata(data)
        return True
    return False

def recover_metadata_by_name(new_emp_id, clean_name):
    """
    Restores archived attribute data by pattern-matching an employee's string designation.
    Useful when recreating an identity post-deletion.
    """
    data = load_employee_metadata()
    found_data = None
    all_keys = sorted(data.keys(), reverse=True)
    
    for key in all_keys:
        if key.lower().endswith(f"_{clean_name.lower()}"):
            found_data = data[key]
            break
            
    if found_data:
        data[new_emp_id] = found_data
        data = cleanup_duplicate_metadata_by_name(data, clean_name, keep_id=new_emp_id)
        save_employee_metadata(data)
        return True
        
    return False

def merge_employee_metadata_list(source_ids_list, dest_id):
    """
    Consolidates fragments of operational metadata from disparate source IDs into a centralized master profile.
    """
    data = load_employee_metadata()
    final_email, final_rate = "", 0.0
    
    if dest_id in data:
        final_email = data[dest_id].get("email", "")
        final_rate = data[dest_id].get("hourly_rate", 0.0)
        
    for src in source_ids_list:
        src = src.strip()
        if src in data and src != dest_id:
            if not final_email: 
                final_email = data[src].get("email", "")
            if final_rate == 0: 
                final_rate = data[src].get("hourly_rate", 0.0)
            del data[src]
            
    data[dest_id] = {"email": final_email, "hourly_rate": final_rate}
    save_employee_metadata(data)
    return True

def update_employee_info(emp_id, email=None, hourly_rate=None):
    """Executes a direct parameter edit or initialization for an explicit employee identifier."""
    data = load_employee_metadata()
    if emp_id not in data: 
        data[emp_id] = {"email": "", "hourly_rate": 0}
        
    if email is not None: 
        data[emp_id]["email"] = email
    if hourly_rate is not None: 
        data[emp_id]["hourly_rate"] = float(hourly_rate)
        
    save_employee_metadata(data)

def get_employee_info(emp_id):
    """Fetches the isolated configuration parameters linked to a specified identifier."""
    data = load_employee_metadata()
    return data.get(emp_id, {"email": "", "hourly_rate": 0})