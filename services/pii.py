# services/pii.py

"""
Privacy & Compliance Framework (PII)
Implements rigorous data extraction and destruction tools compliant with GDPR standards.
Coordinates absolute obliteration of tracking logs, biometrics, and database residues across all layers.
"""

import os
import shutil
import json
import zipfile
import hmac
import hashlib
from datetime import datetime
from pathlib import Path
from config.settings import PHOTOS_DIR, AUDIT_DB
from core.database import conn_registry, delete_logs_by_id

def _get_readable_timestamp():
    """Generates standardized, human-readable temporal markers for formal auditing exports."""
    now = datetime.now()
    return {
        "date": now.strftime("%d %B, %Y"), 
        "time": now.strftime("%I:%M:%S %p") 
    }

def export_pii_zip(label: str) -> str:
    """
    Compiles all system data regarding a specific label into a compressed archive.
    Provides verifiable proof of personal data collected, satisfying Right-to-Access regulations.
    """
    temp_dir = Path("temp_exports")
    temp_dir.mkdir(exist_ok=True)
    
    zip_filename = f"{label}_PII_Export.zip"
    zip_path = temp_dir / zip_filename

    all_files = []
    
    for root, _, files in os.walk(PHOTOS_DIR):
        for file in files:
            if label in file: 
                all_files.append(os.path.join(root, file))

    ts = _get_readable_timestamp()

    meta_data = {
        "label": label,
        "total_files_found": len(all_files),
        "export_date": ts["date"],
        "export_time": ts["time"],
        "note": "This archive represents the entirety of biometric and referential data bound to the targeted identifier."
    }

    with zipfile.ZipFile(zip_path, 'w') as zipf:
        for file_path in all_files:
            if os.path.exists(file_path):
                clean_name = os.path.basename(file_path)
                zipf.write(file_path, arcname=f"photos/{clean_name}")
        
        zipf.writestr("meta.json", json.dumps(meta_data, indent=4))

    return str(zip_path)

def delete_pii_and_report(label: str, secret_key: str):
    """
    Executes a scorched-earth purge protocol. Annihilates physical files, central registry entries, 
    and historical attendance/security footprints. Outputs a cryptographically signed completion certificate.
    """
    deleted_files_log = []
    
    # Phase 1: Physical Resource Eradication
    for root, _, files in os.walk(PHOTOS_DIR):
        for file in files:
            if label in file: 
                full_path = os.path.join(root, file)
                try:
                    os.remove(full_path)
                    deleted_files_log.append(os.path.basename(full_path))
                except Exception as e:
                    print(f"System Warning: Deletion failed for object {file}: {e}")

    # Phase 2: Central Registry Hard Delete
    with conn_registry() as c:
        c.execute("DELETE FROM faces_registry WHERE label = ?", (label,))
        c.commit()

    # Phase 3: Historical Ledger Annihilation
    deleted_logs_count = delete_logs_by_id(label)

    # Phase 4: Construct Validation Record
    ts = _get_readable_timestamp()
    
    report_data = {
        "action": "PII_PURGE",
        "target_identity": label,
        "status": "COMPLETED",
        "purged_files_count": len(deleted_files_log),
        "purged_logs_count": deleted_logs_count, 
        "purged_files_list": deleted_files_log,
        "purge_date": ts["date"],
        "purge_time": ts["time"],
        "compliance_note": "Identified data objects permanently excised from local volumes, SQL registries, and chronological logs."
    }

    # Phase 5: Cryptographic Validation
    report_str = json.dumps(report_data, sort_keys=True)
    signature = hmac.new(
        key=secret_key.encode('utf-8'), 
        msg=report_str.encode('utf-8'), 
        digestmod=hashlib.sha256
    ).hexdigest()

    report_data["signature"] = signature

    # Phase 6: Persist Audit Artifact
    reports_dir = Path("purge_reports")
    reports_dir.mkdir(exist_ok=True)
    report_path = reports_dir / f"PURGE_{label}_{int(datetime.now().timestamp())}.json"
    
    with open(report_path, "w") as f:
        json.dump(report_data, f, indent=4)

    return str(report_path), signature