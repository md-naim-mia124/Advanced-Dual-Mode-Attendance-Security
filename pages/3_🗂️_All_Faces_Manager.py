"""
Identity & Payroll Management Module
Provides comprehensive administrative controls for managing biometric identities, 
processing payroll reports, manually overriding attendance logs, and enforcing 
data privacy (PII) compliance.
"""

import streamlit as st
import os
import json
import ast 
import pandas as pd
from PIL import Image as PILImage, ImageFilter 
from datetime import datetime, date, timedelta
import pickle 
import numpy as np
import io
import base64 
import re
import asyncio
import cv2  
import shutil
from pathlib import Path
from openpyxl import Workbook
from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
from openpyxl.drawing.image import Image as XLImage
from openpyxl.utils import get_column_letter
import threading 

import warnings
warnings.simplefilter(action='ignore', category=FutureWarning)
warnings.filterwarnings("ignore", category=UserWarning)

from config.settings import DEFAULT_CONFIG, PHOTOS_DIR
from services.face_registry import (
    list_faces, rename_label, merge_labels, split_identity, 
    soft_delete_label, restore_label, rebuild_index, clear_face_cache,
    smart_transfer_identity
)
from services.audit import write_audit
from services.pii import export_pii_zip, delete_pii_and_report
from services.analytics import get_processed_logs, export_csv_filtered, calculate_summary_from_logs
from services.employee_info import (
    load_employee_metadata, 
    update_employee_info, 
    get_employee_info,
    recover_metadata_by_name,
    migrate_employee_metadata,
    merge_employee_metadata_list
)
from core.face_id import get_face_app
from core.database import (
    sync_known_faces_to_db,
    sync_suspicious_faces_to_db, 
    sync_unknown_faces_to_db, 
    get_next_clean_id,
    conn_registry,
    manual_add_exit_log, 
    manual_mark_absent
)
from core.mappings import add_or_update_mapping, get_mappings_for_emp
from core.emailer import send_email
from core.notifications import notify_admin_action

# --- Initialization ---
st.set_page_config(page_title="Faces & Logs Manager", page_icon="🗂️", layout="wide")
st.session_state.setdefault("auth", {"role":"admin","user":"admin"})
st.session_state.setdefault("config", DEFAULT_CONFIG)

st.title("Faces & Logs Manager")

if st.session_state["auth"]["role"] not in ["admin","security"]:
    st.error("Unauthorized Access"); st.stop()

if "action_msg" in st.session_state:
    msg_type, msg_text = st.session_state.action_msg
    if msg_type == "success": st.success(msg_text)
    elif msg_type == "error": st.error(msg_text)
    del st.session_state.action_msg

if "prefill_name_filter" not in st.session_state: 
    st.session_state.prefill_name_filter = ""

# --- Core Utilities ---

def _run_async_notif(func, *args, **kwargs):
    """Executes notification tasks within an isolated thread to prevent UI blocking."""
    def wrapper():
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try: 
            loop.run_until_complete(func(*args, **kwargs))
        except Exception as e: 
            print(f"Asynchronous Notification Error: {e}")
        finally: 
            loop.close()
    threading.Thread(target=wrapper).start()

def get_folder_mtime(path):
    """Retrieves the last modified timestamp of a specified directory."""
    try: 
        return os.stat(path).st_mtime
    except Exception: 
        return 0

def sync_filesystem_and_db_smart():
    """
    Synchronizes local file system modifications with the database registry.
    Executes dynamically upon interface interaction to ensure data consistency 
    without requiring heavy continuous polling mechanisms.
    """
    try:
        changes_detected = False
        cat_map = {
            "known": PHOTOS_DIR / "known",
            "suspicious": PHOTOS_DIR / "suspicious",
            "unknown": PHOTOS_DIR / "unknowns"
        }
        
        if "last_scan_mtimes" not in st.session_state:
            st.session_state.last_scan_mtimes = {}
        
        needs_scan = False
        current_mtimes = {}
        
        # Verify directory modification states prior to initiating database scans
        for cat, path in cat_map.items():
            if path.exists():
                mtime = get_folder_mtime(path)
                current_mtimes[cat] = mtime
                if st.session_state.last_scan_mtimes.get(cat) != mtime:
                    needs_scan = True
        
        if not needs_scan:
            return

        st.session_state.last_scan_mtimes = current_mtimes

        with conn_registry() as conn:
            # Process additions and updates
            for category, base_dir in cat_map.items():
                if not base_dir.exists(): continue
                
                fs_labels = [d for d in os.listdir(base_dir) if (base_dir / d).is_dir()]
                
                for label in fs_labels:
                    folder_path = base_dir / label
                    valid_exts = {".jpg", ".jpeg", ".png", ".webp"}
                    current_files = [str(folder_path / f) for f in os.listdir(folder_path) if (folder_path / f).suffix.lower() in valid_exts]
                    
                    if not current_files: continue 
                    
                    current_files.sort()
                    main_img = str(folder_path / f"{label}.jpg")
                    if main_img in current_files:
                        current_files.remove(main_img)
                        current_files.insert(0, main_img)
                    
                    row = conn.execute("SELECT person_id, sample_paths, deleted_at FROM faces_registry WHERE label=?", (label,)).fetchone()
                    
                    if not row:
                        emb_blob = None
                        try:
                            app = get_face_app()
                            img = cv2.imread(current_files[0])
                            if img is not None:
                                faces = app.get(img)
                                if faces: emb_blob = faces[0].embedding
                        except Exception: 
                            pass

                        now_ts = datetime.now().isoformat()
                        conn.execute("""
                            INSERT INTO faces_registry (person_id, label, category, embedding, sample_paths, created_at, updated_at)
                            VALUES (?, ?, ?, ?, ?, ?, ?)
                        """, (label, label, category, emb_blob, json.dumps(current_files), now_ts, now_ts))
                        changes_detected = True
                    else:
                        pid, db_paths_json, deleted_at = row
                        
                        if deleted_at is not None:
                            conn.execute("""
                                UPDATE faces_registry 
                                SET deleted_at=NULL, sample_paths=?, updated_at=?, category=?
                                WHERE person_id=?
                            """, (json.dumps(current_files), datetime.now().isoformat(), category, pid))
                            changes_detected = True
                        else:
                            try: 
                                db_files = json.loads(db_paths_json or "[]")
                            except Exception: 
                                db_files = []
                                
                            if len(current_files) != len(db_files) or set(current_files) != set(db_files):
                                conn.execute("UPDATE faces_registry SET sample_paths=?, updated_at=? WHERE person_id=?", 
                                             (json.dumps(current_files), datetime.now().isoformat(), pid))
                                changes_detected = True

            # Process deletions
            rows = conn.execute("SELECT person_id, label, category FROM faces_registry WHERE deleted_at IS NULL").fetchall()
            for pid, label, cat in rows:
                base = cat_map.get(cat)
                if not base: continue
                target_folder = base / label
                
                if not target_folder.exists() or not target_folder.is_dir():
                    conn.execute("UPDATE faces_registry SET deleted_at=? WHERE person_id=?", (datetime.now().isoformat(), pid))
                    changes_detected = True
            
            if changes_detected:
                conn.commit()
                rebuild_index()
                return True
            return False

    except Exception as e:
        if "UNIQUE constraint" not in str(e): 
            print(f"Directory Sync Error: {e}")
        return False

if sync_filesystem_and_db_smart():
    st.toast("System Synced with Local Directory Structures", icon="✅")
    st.rerun()

def _load_and_crop_image(path, target_size=(350, 350)):
    """Loads and centrally crops an image to the specified target dimensions for consistent UI display."""
    if not path or not os.path.exists(path): return None
    try:
        img = PILImage.open(path)
        if img.mode in ("RGBA", "P"): img = img.convert("RGB")
        img_ratio = img.width / img.height
        target_ratio = target_size[0] / target_size[1]
        
        if img_ratio > target_ratio:
            new_height = target_size[1]
            new_width = int(new_height * img_ratio)
        else:
            new_width = target_size[0]
            new_height = int(new_width / img_ratio)
            
        img = img.resize((new_width, new_height), PILImage.LANCZOS)
        left = (new_width - target_size[0]) / 2
        top = (new_height - target_size[1]) / 2
        right = (new_width + target_size[0]) / 2
        bottom = (new_height + target_size[1]) / 2
        img = img.crop((left, top, right, bottom))
        return img
    except Exception: 
        return None

@st.cache_data(show_spinner=False)
def _path_to_base64_image(path):
    """Encodes a local image file into a base64 data URI for HTML/Dataframe rendering."""
    if not path or path == 'N/A' or not os.path.exists(path): return None
    try:
        if os.path.getsize(path) > 5 * 1024 * 1024: return None
        with open(path, "rb") as image_file:
            encoded_string = base64.b64encode(image_file.read()).decode('utf-8')
        mime_type = "image/jpeg" 
        if path.lower().endswith(".png"): mime_type = "image/png"
        return f"data:{mime_type};base64,{encoded_string}"
    except Exception: 
        return None

def run_async_email(subject, body, to_addr, attachments=None):
    """Helper method to dispatch an email via the asynchronous pipeline."""
    try:
        asyncio.run(send_email(subject, body, [to_addr], attachments=attachments))
        return True
    except Exception as e:
        print(f"Email Dispatch Failure: {e}")
        return False

def convert_df_to_excel_with_images(df, date_from, date_to, name_filter):
    """
    Constructs a formalized Excel (.xlsx) report containing attendance statistics, 
    payroll calculations, and embedded biometric snapshots for verification.
    """
    output = io.BytesIO()
    wb = Workbook()
    ws = wb.active
    ws.title = "Payroll Report"
    ws.sheet_view.showGridLines = False
    
    header_font = Font(bold=True, color="FFFFFF", size=11)
    header_fill = PatternFill(start_color="4F81BD", end_color="4F81BD", fill_type="solid")
    center_align = Alignment(horizontal="center", vertical="center", wrap_text=True)
    thin_border = Border(left=Side(style='thin'), right=Side(style='thin'), top=Side(style='thin'), bottom=Side(style='thin'))
    
    unique_ids = df['ID'].unique()
    is_single_person = len(unique_ids) == 1
    start_row = 1
    
    if is_single_person:
        emp_id = unique_ids[0]
        emp_name = df.iloc[0]['Name']
        emp_email = next((r['Email'] for _, r in df.iterrows() if r.get('Email')), "N/A")
        total_pay = df['Net Payable'].sum()
        total_present = len(df[df['Entry Status'].isin(['On Time', 'Late', 'Early'])])
        total_absent = len(df[df['Entry Status'] == 'Absent'])
        total_incomplete = len(df[(df['Net Payable'] == 0) & (df['Entry Status'] != 'Absent')])
        
        total_hours_val = 0.0
        for _, row in df.iterrows():
            try:
                if isinstance(row['Total Hours'], (int, float)): 
                    total_hours_val += float(row['Total Hours'])
            except Exception: 
                pass

        ws.merge_cells('A1:L1')
        ws['A1'] = "ADVANCED SECURITY & ATTENDANCE SYSTEM"
        ws['A1'].font = Font(size=18, bold=True, color="333333")
        ws['A1'].alignment = Alignment(horizontal='center', vertical='center')

        header_img_path = None
        for _, r in df.iterrows():
            img_candidate = r.get('Profile Image') 
            if img_candidate and img_candidate not in ["N/A", "None", None] and os.path.exists(str(img_candidate)):
                header_img_path = str(img_candidate)
                break
        
        ws.column_dimensions['M'].width = 22  
        ws.column_dimensions['N'].width = 0.5 

        if header_img_path:
            try:
                pil_img = PILImage.open(header_img_path)
                pil_img.thumbnail((140, 170)) 
                img_byte_arr = io.BytesIO()
                if pil_img.mode in ("RGBA", "P"): pil_img = pil_img.convert("RGB")
                pil_img.save(img_byte_arr, format="PNG")
                img_byte_arr.seek(0)
                xl_img = XLImage(img_byte_arr)
                xl_img.anchor = "M3" 
                ws.add_image(xl_img)
            except Exception as e: 
                print(f"Header image processing error: {e}")

        ws.merge_cells('A3:L12') 
        letter_text = (
            f"Subject: Official Attendance & Payroll Statement\n\n"
            f"Dear Administrator,\n\n"
            f"Please find below the official attendance evaluation for {emp_name} (ID: {emp_id}, Email: {emp_email}), "
            f"covering the operational period from {date_from} to {date_to}.\n\n"
            f"This report confirms a Total Net Payable amount of ${total_pay:,.2f} (USD) based on verified biometric logs. "
            f"Please be advised that shifts lacking a valid exit timestamp have been flagged as 'Incomplete' (or 'Active' if today) "
            f"and are excluded from billable hours calculation to ensure payroll accuracy.\n\n"
            f"Summary Overview:\n"
            f"• Verified Present: {total_present} Days  |  • Total Worked Hours: {total_hours_val:.2f} hrs\n"
            f"• Absences Recorded: {total_absent} Days\n"
            f"• Incomplete/Active Shifts: {total_incomplete} Days"
        )
        ws['A3'] = letter_text
        ws['A3'].alignment = Alignment(horizontal='left', vertical='top', wrap_text=True)
        ws['A3'].font = Font(size=11, name='Calibri')
        start_row = 14 
    else:
        ws['A1'] = f"Attendance & Payroll Report ({date_from} to {date_to})"
        ws['A1'].font = Font(size=14, bold=True)
        ws['A2'] = f"Generated for: {name_filter if name_filter else 'All Employees'}"
        start_row = 5

    col_mapping = {
        "Date": "Date", "ID": "ID", "Name": "Name",
        "First Entry": "Entry Time", "Last Exit": "Exit Time",
        "Total Hours": "Total Hours", "Standard Hours": "Std Hrs",
        "Overtime/Deficit": "OT/Deficit", "Hourly Rate": "Rate",
        "Daily Salary": "Daily Pay", "Bonus/Fine": "Bonus/Fine",
        "Net Payable": "Net Pay",
        "Entry Snapshot": "Entry Img", "Exit Snapshot": "Exit Img"
    }
    
    headers = list(col_mapping.values())
    df_keys = list(col_mapping.keys())
    
    for col_num, col_title in enumerate(headers, 1):
        cell = ws.cell(row=start_row, column=col_num, value=col_title)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = center_align
        cell.border = thin_border
        ws.column_dimensions[get_column_letter(col_num)].width = 14

    current_row = start_row + 1
    for _, row in df.iterrows():
        ws.row_dimensions[current_row].height = 90
        for col_num, col_key in enumerate(df_keys, 1):
            cell = ws.cell(row=current_row, column=col_num)
            cell.alignment = center_align
            cell.border = thin_border
            val = row.get(col_key, "")
            
            if col_key == "Total Hours":
                 if val == "Incomplete": cell.font = Font(color="FF0000", bold=True)
                 elif val == "Active Shift": cell.font = Font(color="008000", bold=True)
                 
            if col_key in ["Entry Snapshot", "Exit Snapshot"]:
                img_path = str(val)
                if img_path and img_path != "N/A" and img_path != "None" and os.path.exists(img_path):
                    try:
                        pil_img = PILImage.open(img_path)
                        pil_img.thumbnail((110, 110)) 
                        img_byte_arr = io.BytesIO()
                        if pil_img.mode in ("RGBA", "P"): pil_img = pil_img.convert("RGB")
                        pil_img.save(img_byte_arr, format="JPEG", quality=70)
                        img_byte_arr.seek(0)
                        xl_img = XLImage(img_byte_arr)
                        xl_img.anchor = f"{get_column_letter(col_num)}{current_row}"
                        ws.add_image(xl_img)
                        cell.value = "" 
                    except Exception: 
                        cell.value = "Err"
                else: 
                    cell.value = "-" 
            else:
                if pd.isna(val): val = ""
                cell.value = val
        current_row += 1
        
    wb.save(output)
    output.seek(0)
    return output.getvalue()


# --- UI Construction ---

tab_names = ["Personnel Gallery", "Suspicious Faces", "Unknown Faces", "Merged Report (Payroll)", "Raw Event Logs", "Manage Identities"]
tab1, tab2, tab_unknown, tab3, tab4, tab5 = st.tabs(tab_names)

# --- TAB 1: GALLERY ---
with tab1:
    st.subheader("Personnel Gallery")
    known_faces = list_faces("known", force_reload_db=True)
    st.write(f"Total Registered Personnel: {len(known_faces)}")
    st.divider()
    
    N_COLS = 5
    cols = st.columns(N_COLS)
    for i, r in enumerate(known_faces):
        with cols[i % N_COLS]:
            with st.container(border=True):
                samples = r.get("samples", [])
                img_path = samples[0] if samples else None
                img_count = len(samples)
                img = _load_and_crop_image(img_path) if img_path else None
                
                if img: st.image(img, use_column_width=True)
                else: st.caption("No Image")
                
                st.markdown(f"**{r['label']}**")
                
                qr_id, rfid_id = get_mappings_for_emp(r['label'])
                st.caption(f"QR: {qr_id or '-'}\nRFID: {rfid_id or '-'} | 📷 {img_count}")
                
                with st.popover("Actions"):
                    st.write(f"Manage: **{r['label']}**")
                    with st.expander("Move to Suspicious"):
                        next_sus = get_next_clean_id("suspicious")
                        st.write(f"New ID: **{next_sus}**")
                        if st.button("Confirm Move", key=f"k_to_s_{r['person_id']}"):
                            rename_label(r['label'], next_sus, new_category='suspicious')
                            st.cache_data.clear() 
                            _run_async_notif(notify_admin_action, performed_by=st.session_state['auth']['user'], action_type="MOVE_TO_SUSPICIOUS", from_label=r['label'], to_label=next_sus, signature="user_initiated")
                            st.session_state.action_msg = ("success", f"Moved to {next_sus}")
                            st.rerun()
                            
                    with st.expander("Move to Unknown"):
                        next_unk = get_next_clean_id("unknown")
                        st.write(f"New ID: **{next_unk}**")
                        if st.button("Confirm Move", key=f"k_to_u_{r['person_id']}"):
                            rename_label(r['label'], next_unk, new_category='unknown')
                            st.cache_data.clear()
                            _run_async_notif(notify_admin_action, performed_by=st.session_state['auth']['user'], action_type="MOVE_TO_UNKNOWN", from_label=r['label'], to_label=next_unk, signature="user_initiated")
                            st.session_state.action_msg = ("success", f"Moved to {next_unk}")
                            st.rerun()
                            
                    st.divider()
                    if st.button("Delete Card", key=f"del_k_{r['person_id']}", type="primary"):
                        soft_delete_label(r['label'])
                        _run_async_notif(notify_admin_action, performed_by=st.session_state['auth']['user'], action_type="DELETE_CARD", from_label=r['label'], to_label="Trash", signature="user_initiated")
                        st.session_state.action_msg = ("success", f"Deleted {r['label']}")
                        st.rerun()


# --- TAB 2: SUSPICIOUS FACES ---
with tab2:
    st.subheader("Suspicious Faces")
    rows = list_faces("suspicious", force_reload_db=True)
    try: 
        rows.sort(key=lambda x: int(re.search(r'(\d+)', x['label']).group(1)) if re.search(r'(\d+)', x['label']) else 9999)
    except Exception: 
        pass
        
    st.write(f"Total Suspicious: {len(rows)}")
    N_COLS = 5
    cols = st.columns(N_COLS)
    
    for i, r in enumerate(rows):
        with cols[i % N_COLS]:
            with st.container(border=True):
                samples = r.get("samples", [])
                img_path = samples[0] if samples else None
                img_count = len(samples)
                img = _load_and_crop_image(img_path) if img_path else None
                
                if img: st.image(img, use_column_width=True)
                else: st.caption("No Image")
                
                st.markdown(f"**{r['label']}**")
                st.caption(f"📷 {img_count} Images")
                
                with st.popover("Actions"):
                    st.write(f"Manage: **{r['label']}**")
                    with st.expander("Promote to Personnel", expanded=True):
                        next_emp_prefix = get_next_clean_id("known")
                        st.caption("Enter details:")
                        p_name = st.text_input("Name", key=f"s_nm_{r['person_id']}")
                        p_qr = st.text_input("QR ID", key=f"s_qr_{r['person_id']}")
                        p_rfid = st.text_input("RF ID", key=f"s_rf_{r['person_id']}")
                        final_id = f"{next_emp_prefix}{p_name.strip()}"
                        st.info(f"New ID: **{final_id}**")
                        
                        if st.button("Confirm Transfer", key=f"btn_s_to_p_{r['person_id']}"):
                            if p_name:
                                rename_label(r['label'], final_id, new_category='known')
                                migrate_employee_metadata(r['label'], final_id)
                                recover_metadata_by_name(final_id, p_name.strip())
                                
                                if p_qr.strip() or p_rfid.strip():
                                    add_or_update_mapping(final_id, p_qr, p_rfid)
                                
                                st.cache_data.clear()
                                _run_async_notif(notify_admin_action, performed_by=st.session_state['auth']['user'], action_type="PROMOTE_TO_PERSONNEL", from_label=r['label'], to_label=final_id, signature="user_initiated")
                                st.session_state.action_msg = ("success", f"Promoted to {final_id}")
                                st.rerun()
                            else: 
                                st.error("Name required")
                                
                    with st.expander("Move to Unknown"):
                        next_unk = get_next_clean_id("unknown")
                        st.write(f"New ID: **{next_unk}**")
                        if st.button("Confirm Move", key=f"s_to_u_{r['person_id']}"):
                            rename_label(r['label'], next_unk, new_category='unknown')
                            migrate_employee_metadata(r['label'], next_unk)
                            st.cache_data.clear()
                            _run_async_notif(notify_admin_action, performed_by=st.session_state['auth']['user'], action_type="MOVE_TO_UNKNOWN", from_label=r['label'], to_label=next_unk, signature="user_initiated")
                            st.session_state.action_msg = ("success", f"Moved to {next_unk}")
                            st.rerun()
                            
                    st.divider()
                    if st.button("Delete Card", key=f"del_s_{r['person_id']}", type="primary"):
                        soft_delete_label(r['label'])
                        _run_async_notif(notify_admin_action, performed_by=st.session_state['auth']['user'], action_type="DELETE_CARD", from_label=r['label'], to_label="Trash", signature="user_initiated")
                        st.session_state.action_msg = ("success", f"Deleted {r['label']}")
                        st.rerun()


# --- TAB 3: UNKNOWN FACES ---
with tab_unknown:
    st.subheader("Unknown Faces")
    rows_u = list_faces("unknown", force_reload_db=True)
    try: 
        rows_u.sort(key=lambda x: int(re.search(r'(\d+)', x['label']).group(1)) if re.search(r'(\d+)', x['label']) else 9999)
    except Exception: 
        pass
        
    st.write(f"Total Unknowns: {len(rows_u)}")
    N_COLS = 5
    cols = st.columns(N_COLS)
    
    for i, r in enumerate(rows_u):
        with cols[i % N_COLS]:
            with st.container(border=True):
                samples = r.get("samples", [])
                img_path = samples[0] if samples else None
                img_count = len(samples)
                img = _load_and_crop_image(img_path) if img_path else None
                
                if img: st.image(img, use_column_width=True)
                else: st.caption("No Image")
                
                st.markdown(f"**{r['label']}**")
                st.caption(f"📷 {img_count} Images")
                
                with st.popover("Actions"):
                    st.write(f"Manage: **{r['label']}**")
                    with st.expander("Promote to Personnel"):
                        next_emp_prefix = get_next_clean_id("known")
                        u_name = st.text_input("Name", key=f"u_nm_{r['person_id']}")
                        u_qr = st.text_input("QR", key=f"u_qr_{r['person_id']}")
                        u_rfid = st.text_input("RFID", key=f"u_rf_{r['person_id']}")
                        u_final_id = f"{next_emp_prefix}{u_name.strip()}"
                        st.caption(f"ID: {u_final_id}")
                        
                        if st.button("Transfer", key=f"btn_u_to_p_{r['person_id']}"):
                            if u_name:
                                rename_label(r['label'], u_final_id, new_category='known')
                                migrate_employee_metadata(r['label'], u_final_id)
                                recover_metadata_by_name(u_final_id, u_name.strip())

                                if u_qr.strip() or u_rfid.strip():
                                    add_or_update_mapping(u_final_id, u_qr, u_rfid)
                                
                                st.cache_data.clear()
                                _run_async_notif(notify_admin_action, performed_by=st.session_state['auth']['user'], action_type="PROMOTE_TO_PERSONNEL", from_label=r['label'], to_label=u_final_id, signature="user_initiated")
                                st.session_state.action_msg = ("success", f"Promoted to {u_final_id}")
                                st.rerun()
                            else: 
                                st.error("Name required")
                                
                    with st.expander("Move to Suspicious"):
                        next_sus = get_next_clean_id("suspicious")
                        st.write(f"New ID: **{next_sus}**")
                        if st.button("Confirm Move", key=f"u_to_s_{r['person_id']}"):
                            rename_label(r['label'], next_sus, new_category='suspicious')
                            migrate_employee_metadata(r['label'], next_sus)

                            st.cache_data.clear()
                            _run_async_notif(notify_admin_action, performed_by=st.session_state['auth']['user'], action_type="MOVE_TO_SUSPICIOUS", from_label=r['label'], to_label=next_sus, signature="user_initiated")
                            st.session_state.action_msg = ("success", f"Moved to {next_sus}")
                            st.rerun()
                            
                    st.divider()
                    if st.button("Delete", key=f"del_u_{r['person_id']}", type="primary"):
                        soft_delete_label(r['label'])
                        _run_async_notif(notify_admin_action, performed_by=st.session_state['auth']['user'], action_type="DELETE_CARD", from_label=r['label'], to_label="Trash", signature="user_initiated")
                        st.session_state.action_msg = ("success", "Deleted.")
                        st.rerun()

# --- TAB 4: MERGED REPORT ---
with tab3:
    st.subheader("Payroll & Attendance Report")

    # Manual Attendance Correction Tool
    with st.expander("Manual Log Corrections (Overrides)", expanded=False):
        c_fix1, c_fix2, c_fix3 = st.columns(3)
        with c_fix1:
            fix_date = st.date_input("Select Date", value=date.today())
        with c_fix2:
            all_emps_fix = list_faces('known', force_reload_db=False)
            emp_list = [e['label'] for e in all_emps_fix]
            fix_emp = st.selectbox("Select Employee", emp_list, key="fix_incomplete_employee_selectbox")
        with c_fix3:
            fix_action = st.radio("Action Type", ["Force Complete (Add Exit)", "Mark as Absent"])
        
        if fix_action == "Force Complete (Add Exit)":
            fix_time = st.time_input("Set Exit Time", value=datetime.strptime("17:00", "%H:%M").time())
            if st.button("Save Manual Exit"):
                if manual_add_exit_log(fix_emp, fix_date.isoformat(), fix_time.strftime("%H:%M")):
                    _run_async_notif(
                        notify_admin_action, 
                        performed_by=st.session_state['auth']['user'], 
                        action_type="MANUAL_EXIT_ADD", 
                        from_label=fix_emp, 
                        to_label=f"Exit at {fix_time}", 
                        signature="manual_override"
                    )
                    st.success(f"Added Exit for {fix_emp} at {fix_time}")
                    st.rerun()
                else:
                    st.error("Database update failed.")
        
        elif fix_action == "Mark as Absent":
            st.warning(f"Warning: This will invalidate the Entry log for {fix_emp} on {fix_date}.")
            if st.button("Confirm Absent Flag"):
                if manual_mark_absent(fix_emp, fix_date.isoformat()):
                    _run_async_notif(
                        notify_admin_action, 
                        performed_by=st.session_state['auth']['user'], 
                        action_type="MARK_ABSENT", 
                        from_label=fix_emp, 
                        to_label="Absent", 
                        signature="manual_override"
                    )
                    st.success(f"Marked {fix_emp} as Absent for {fix_date}")
                    st.rerun()
                else:
                    st.error("Database update failed.")
    st.divider()

    with st.expander("Manage Salary Rates & Emails", expanded=False):
        st.info("Assign operational metadata (Hourly Rates & Contact Information) to registered personnel.")
        all_emps = list_faces('known', force_reload_db=True)
        emp_options = {e['label']: e['person_id'] for e in all_emps}
        c_mgr1, c_mgr2 = st.columns(2)
        with c_mgr1:
            sel_emp_label = st.selectbox("Select Employee", list(emp_options.keys()))
        if sel_emp_label:
            pid = emp_options[sel_emp_label]
            curr_info = get_employee_info(pid)
            with c_mgr2:
                new_email = st.text_input("Email Address", value=curr_info.get("email",""))
                new_rate = st.number_input("Hourly Rate ($ USD)", value=float(curr_info.get("hourly_rate", 0.0)), step=10.0)
            if st.button("Save Employee Metadata"):
                update_employee_info(pid, new_email, new_rate)
                st.success(f"Updated metadata for {sel_emp_label}")
    st.divider()
    
    name_prefill = st.session_state.prefill_name_filter
    c1, c2 = st.columns(2)
    with c1: 
        date_from_input = st.date_input("From Date", value=date.today() - pd.Timedelta(days=30), key="merged_date_from")
    with c2: 
        date_to_input = st.date_input("To Date", value=date.today(), key="merged_date_to")
        
    c3, c4, c5 = st.columns(3)
    with c3:
        name_filter_input = st.text_input("Name / EMP_ID Filter", value=name_prefill, key="merged_name")
        if st.session_state.prefill_name_filter: 
            st.session_state.prefill_name_filter = "" 
    with c4: 
        status_filter_input = st.selectbox("Entry Status", ["All", "Late", "On Time", "Early", "Absent"], index=0, key="merged_status")
    with c5:
        ot_multiplier = st.number_input("Overtime Rate Multiplier", value=1.0, min_value=1.0, step=0.5, format="%.1f")
        
    df_iso = date_from_input.isoformat()
    dt_iso = date_to_input.isoformat()
    name_f = name_filter_input.strip() if name_filter_input.strip() else None
    stat_f = status_filter_input if status_filter_input != "All" else None 
    
    try:
        merged_df, summary = get_processed_logs(date_from=df_iso, date_to=dt_iso, name=name_f, method=None, status=stat_f, action=None)
        metadata_cache = load_employee_metadata()
        std_hours = DEFAULT_CONFIG["verify"]["standard_work_hours"]
        std_minutes = std_hours * 60
        
        def calc_payroll(row):
            pid = row.get("ID", "")
            meta = metadata_cache.get(pid, {"hourly_rate": 0, "email": ""})
            email = meta.get("email", "")
            rate = float(meta.get("hourly_rate", 0))
            
            if row.get("Entry Status") == "Absent": 
                return pd.Series([0.0, f"{std_hours}h", "0h", 0.0, 0.0, 0.0, 0.0, email, None, None])
                
            exit_time = row.get("Last Exit")
            today_str = date.today().isoformat()
            log_date_str = row.get("Date")
            
            if not exit_time or pd.isna(exit_time) or str(exit_time).lower() == "none" or str(exit_time) == "N/A":
                status_msg = "Active Shift" if log_date_str == today_str else "Incomplete"
                return pd.Series([0.0, f"{std_hours}h", status_msg, 0.0, 0.0, 0.0, 0.0, email, row.get("Entry Snapshot"), None])
                    
            diff_val = row.get("Office Time (Min Diff)", 0)
            try: 
                diff_min = int(diff_val)
            except Exception: 
                diff_min = 0 
                
            actual_min = std_minutes + diff_min
            if actual_min < 0: actual_min = 0 
            
            total_hours = round(actual_min / 60.0, 2)
            daily_salary = rate * std_hours
            ot_hours = 0
            deficit_hours = 0
            bonus_fine = 0
            
            if diff_min > 0:
                ot_hours = round(diff_min / 60.0, 2)
                bonus_fine = ot_hours * rate * ot_multiplier 
            else:
                deficit_hours = round(abs(diff_min) / 60.0, 2)
                bonus_fine = -(deficit_hours * rate) 
                
            net_pay = daily_salary + bonus_fine
            if net_pay < 0: net_pay = 0
            
            return pd.Series([total_hours, f"{std_hours}h", f"+{ot_hours}h / -{deficit_hours}h", rate, daily_salary, round(bonus_fine, 2), round(net_pay, 2), email, row.get("Entry Snapshot"), row.get("Exit Snapshot")])

        if not merged_df.empty:
            calc_cols = ["Total Hours", "Standard Hours", "Overtime/Deficit", "Hourly Rate", "Daily Salary", "Bonus/Fine", "Net Payable", "Email", "Entry Snapshot", "Exit Snapshot"]
            merged_df[calc_cols] = merged_df.apply(calc_payroll, axis=1)

        if merged_df.empty: 
            st.info("No processed attendance logs identified for the selected criteria.")
        else:
            st.subheader("Payroll Details")
            display_df = merged_df.copy()
            display_df['Entry Snapshot'] = display_df['Entry Snapshot'].apply(_path_to_base64_image)
            display_df['Exit Snapshot'] = display_df['Exit Snapshot'].apply(_path_to_base64_image)
            disp_cols = ["Date", "Name", "ID", "First Entry", "Last Exit", "Total Hours", "Net Payable", "Entry Snapshot", "Exit Snapshot"]
            
            st.dataframe(display_df, column_order=disp_cols, use_container_width=True,
                column_config={
                    "Entry Snapshot": st.column_config.ImageColumn("In", width="small"),
                    "Exit Snapshot": st.column_config.ImageColumn("Out", width="small"),
                    "Net Payable": st.column_config.NumberColumn("Net Pay", format="$ %.2f"),
                    "First Entry": "In Time", "Last Exit": "Out Time", "Total Hours": st.column_config.TextColumn("Total Hours") 
                }, hide_index=True)
                
            st.subheader("Reporting Actions")
            ac1, ac2 = st.columns([1, 3])
            with ac1:
                excel_bytes = convert_df_to_excel_with_images(merged_df, df_iso, dt_iso, name_f)
                st.download_button(label="Download Excel Digest", data=excel_bytes, file_name=f"Payroll_{df_iso}_{dt_iso}.xlsx", mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
            with ac2:
                st.write(f"**Automated Statement Distribution (OT Rate: {ot_multiplier}x):**")
                ec1, ec2 = st.columns(2)
                with ec1:
                    valid_emails = [e for e in merged_df["Email"].unique() if e and str(e).strip()]
                    target_email = st.selectbox("Target Email Node", valid_emails)
                    if st.button("Dispatch Personal Statement"):
                        if target_email:
                            user_df = merged_df[merged_df["Email"] == target_email]
                            try:
                                u_name = user_df.iloc[0]['Name']
                                u_id = user_df.iloc[0]['ID']
                                subject_str = f"Attendance Report: {u_name} ({u_id}) [{df_iso} to {dt_iso}]"
                            except Exception:
                                subject_str = f"Your Attendance Report ({df_iso} to {dt_iso})"

                            u_xlsx = convert_df_to_excel_with_images(user_df, df_iso, dt_iso, "Personal")
                            with st.spinner("Transmitting..."):
                                success = run_async_email(subject_str, f"Attached.\nNet Payable: ${user_df['Net Payable'].sum():.2f}", target_email, [("My_Report.xlsx", u_xlsx, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")])
                                if success: st.success("Transmission Successful.")
                                else: st.error("Transmission Failed.")
                with ec2:
                      if st.button("Execute Bulk Distribution"):
                        with st.spinner("Compiling and Transmitting Batch Reports..."):
                            all_emp_df, _ = get_processed_logs(date_from=df_iso, date_to=dt_iso, name=None, method=None, status=stat_f, action=None)
                            if not all_emp_df.empty:
                                all_emp_df[calc_cols] = all_emp_df.apply(calc_payroll, axis=1)
                                all_valid_emails = [e for e in all_emp_df["Email"].unique() if e and str(e).strip()]
                                if not all_valid_emails: 
                                    st.warning("No contact endpoints identified in the dataset.")
                                else:
                                    cnt = 0
                                    progress = st.progress(0)
                                    for u_email in all_valid_emails:
                                        user_df = all_emp_df[all_emp_df["Email"] == u_email]
                                        try:
                                            u_name = user_df.iloc[0]['Name']
                                            u_id = user_df.iloc[0]['ID']
                                            subj = f"Monthly Report: {u_name} ({u_id})"
                                        except Exception: 
                                            subj = f"Monthly Report: {df_iso}"

                                        u_xlsx = convert_df_to_excel_with_images(user_df, df_iso, dt_iso, "Personal")
                                        run_async_email(subj, f"Attached.\nTotal: ${user_df['Net Payable'].sum():.2f}", u_email, [("Report.xlsx", u_xlsx, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")])
                                        cnt += 1
                                        progress.progress(cnt / len(all_valid_emails))
                                    st.success(f"Batch distribution completed: {cnt} nodes reached.")
                            else: 
                                st.warning("Dataset empty.")
    except Exception as e: 
        st.error(f"Processing Error: {e}")

# --- Tab 5: RAW LOGS ---
with tab4:
    st.subheader("Raw Event Logs Archive")
    st.caption("Detailed view of all system events, including authentication failures.")
    
    c1, c2 = st.columns(2)
    with c1: 
        raw_date_from = st.date_input("From Date", value=date.today(), key="raw_date_from")
    with c2: 
        raw_date_to = st.date_input("To Date", value=date.today(), key="raw_date_to")
        
    c3, c4, c5, c6 = st.columns(4)
    with c3: raw_name_filter = st.text_input("Name / ID Search", key="raw_name")
    with c4: raw_action_filter = st.selectbox("Action", ["All", "entry", "exit"], index=0, key="raw_action")
    with c5: raw_method_filter = st.selectbox("Method", ["All", "face", "qr", "rfid"], index=0, key="raw_method")
    with c6: raw_status_filter = st.selectbox("Status", ["All", "success", "fail_temp", "blocked"], index=0, key="raw_status")
    
    raw_df_iso = raw_date_from.isoformat()
    raw_dt_iso = raw_date_to.isoformat()
    raw_name_f = raw_name_filter.strip() if raw_name_filter.strip() else None
    raw_act_f = raw_action_filter if raw_action_filter != "All" else None
    raw_mth_f = raw_method_filter if raw_method_filter != "All" else None
    raw_stat_f = raw_status_filter if raw_status_filter != "All" else None
    
    try:
        raw_logs_list = export_csv_filtered(date_from=raw_df_iso, date_to=raw_dt_iso, name=raw_name_f, method=raw_mth_f, status=raw_stat_f, action=raw_act_f, as_dict=True)
        if not raw_logs_list: 
            st.info("No raw logs located matching parameters.")
        else:
            raw_logs_df = pd.DataFrame(raw_logs_list)
            
            def force_clean_notes(val):
                """Sanitizes raw JSON payloads within the notes field into readable text."""
                s = str(val) 
                if not s or s == "None" or s == "": return "-"
                if "{" not in s: return s 
                try:
                    import json
                    if "'" in s and '"' not in s: 
                        try: d = ast.literal_eval(s)
                        except Exception: d = json.loads(s.replace("'", '"'))
                    else: 
                        d = json.loads(s)
                        
                    if not isinstance(d, dict): return s
                    parts = []
                    if d.get("message") and d.get("message") != "Attendance logged": 
                        parts.append(d.get("message"))
                    if d.get("time_status"): 
                        parts.append(d.get("time_status").title())
                    methods = d.get("methods_tried")
                    if methods:
                        if isinstance(methods, list): 
                            clean_m = ", ".join([str(m).title() for m in methods])
                            parts.append(f"Via: {clean_m}")
                        else: 
                            clean_str = str(methods).replace("[", "").replace("]", "").replace("'", "").title()
                            parts.append(f"Via: {clean_str}")
                    if d.get("similarity"): 
                        parts.append(f"Sim: {d.get('similarity')}")
                    return " | ".join(parts) if parts else s
                except Exception: 
                    return s

            if 'notes' in raw_logs_df.columns: 
                raw_logs_df['notes'] = raw_logs_df['notes'].apply(force_clean_notes)
                
            disp_order = ["Date", "Time", "Source", "name", "emp_id", "action", "method", "status", "notes", "photo_path"]
            final_cols = [c for c in disp_order if c in raw_logs_df.columns]
            raw_logs_df = raw_logs_df[final_cols]
            raw_logs_df.rename(columns={"name": "Name", "emp_id": "ID", "action": "Action", "method": "Method", "status": "Status", "notes": "Details", "Source": "Camera Source"}, inplace=True)
            raw_logs_df['photo_path'] = raw_logs_df['photo_path'].apply(_path_to_base64_image)
            
            st.dataframe(raw_logs_df, use_container_width=True, column_config={"photo_path": st.column_config.ImageColumn("Snapshot", width="small")}, hide_index=True)
            
            raw_summary = calculate_summary_from_logs(raw_logs_list)
            st.divider()
            st.subheader("Statistical Summary")
            m1, m2, m3, m4 = st.columns(4)
            m1.metric("Total Events", raw_summary.get("total_logs", 0))
            m2.metric("Unique Personnel", raw_summary.get("unique_users", 0))
            m3.metric("Successful Entries", raw_summary.get("success_entry", 0))
            m4.metric("Successful Exits", raw_summary.get("success_exit", 0))
            
            m5, m6, m7, m8 = st.columns(4)
            m5.metric("On Time", raw_summary.get("status_on_time", 0))
            m6.metric("Late", raw_summary.get("status_late", 0), delta_color="inverse")
            m7.metric("Early", raw_summary.get("status_early", 0))
            m8.metric("Blocked/Failed", raw_summary.get("blocked", 0) + raw_summary.get("failed_attempts", 0))
            
            m9, m10, m11, m12 = st.columns(4)
            m9.metric("Face ID", raw_summary.get("method_face", 0))
            m10.metric("QR Code", raw_summary.get("method_qr", 0))
            m11.metric("RFID", raw_summary.get("method_rfid", 0))
            m12.empty() 
    except Exception as e: 
        st.error(e)


# --- Tab 6: MANAGE IDENTITIES ---

with tab5:
    st.subheader("Identity & Vault Management")
    st.info("Execute structural modifications, promotions, and data recovery operations across identity vaults.")
    
    with st.container(border=True):
        st.markdown("### Biometric Sensitivity Control")
        sens_col1, sens_col2 = st.columns([3, 1])
        with sens_col1:
            global_threshold = st.slider(
                "Match Threshold Specification", 
                min_value=0.30, max_value=0.95, value=0.65, step=0.05,
                help="Governs algorithmic leniency during consolidation. High values prevent collision, lower values aid aggressive recovery."
            )
        with sens_col2:
            mode_label = "Strict" if global_threshold >= 0.70 else ("Balanced" if global_threshold >= 0.55 else "Relaxed")
            st.metric("Operation Mode", mode_label)
            if mode_label == "Strict":
                st.caption("Recommended for standard merges.")
            elif mode_label == "Relaxed":
                st.caption("Recommended for fragmented data recovery.")

    blur_manage = st.toggle("Privacy Masking (Obscure visual feeds)", value=True, key="blur_toggle_manage")
    
    # Rename & Category Promotion
    st.divider()
    st.subheader("Rename & Classification Pipeline")
    st.markdown("""
    Modify identity bindings within the current context or transition between vaults. 
    The system automatically locates and migrates associated historical metadata based on sensitivity configurations.
    """)
    c_ren1, c_ren2 = st.columns(2)
    with c_ren1:
        old = st.text_input("Source Identifier", placeholder="Unknown_1", key="ren_old")
    with c_ren2:
        new = st.text_input("Destination Identifier", placeholder="EMP026_Name", key="ren_new")
        
    if st.button("Execute Transition Sequence"):
        if old and new:
            new_cat = None
            if new.startswith("EMP"): new_cat = "known"
            elif new.startswith("Suspicious"): new_cat = "suspicious"
            elif new.startswith("Unknown"): new_cat = "unknown"
            
            success, msg = rename_label(old, new, new_category=new_cat, threshold=global_threshold)
            
            if success:
                sig = write_audit(st.session_state['auth']['user'], st.session_state['auth']['role'], "rename", old, new, os.getenv("APP_HMAC_SECRET","secret"))
                _run_async_notif(notify_admin_action, performed_by=st.session_state['auth']['user'], action_type="RENAME", from_label=old, to_label=new, signature=sig)
                
                st.cache_data.clear() 
                st.session_state.action_msg = ("success", f"Transition complete: {old} bound to {new}.")
                st.rerun()
            else:
                st.error(msg)
        else:
            st.error("Operation halted: Source and Destination specifications required.")

    # Batch Merge
    st.divider()
    st.subheader("Batch Consolidation")
    st.markdown("""
    Unify fragmented identity records into a single authoritative master profile.
    """)
    src = st.text_input("Source array (comma-separated boundaries)", placeholder="Unknown_1, Unknown_2", key="merge_src")
    dst = st.text_input("Authoritative Master ID", placeholder="Unknown_29", key="merge_dst")
    
    if st.button("Commit Batch Consolidation"):
        labels = [s.strip() for s in src.split(",") if s.strip()]
        if labels and dst:
            merge_labels(labels, dst, threshold=global_threshold)
            
            sig = write_audit(st.session_state['auth']['user'], st.session_state['auth']['role'], "merge", ",".join(labels), dst, os.getenv("APP_HMAC_SECRET","secret"))
            _run_async_notif(notify_admin_action, performed_by=st.session_state['auth']['user'], action_type="MERGE", from_label=",".join(labels), to_label=dst, signature=sig)
            
            st.cache_data.clear() 
            st.session_state.action_msg = ("success", "Consolidation complete.")
            st.rerun()
        else:
            st.error("Operation halted: Structural parameters missing.")

    # Split Identity
    st.divider()
    st.subheader("Data Partitioning (Vault Corrections)")
    st.warning("Isolate distinct vectors from a contaminated directory and route them to a dedicated registry.")
    
    c_split1, c_split2 = st.columns(2)
    with c_split1:
        src_label_split = st.text_input("Contaminated Source ID", placeholder="Unknown_29", key="split_src")
    with c_split2:
        new_label_split = st.text_input("Target Extraction ID", placeholder="EMP025_Name", key="split_new")
    
    target_cat_split = st.selectbox("Target Registry Context", ["known", "suspicious", "unknown"], index=0, key="split_cat")
    
    subset_json = st.text_area("Extraction Paths (JSON Array)", value="[]", help='e.g., ["photos/unknowns/Unknown_29/Img.jpg"]')
    
    if st.button("Execute Extraction Protocol"):
        if src_label_split and new_label_split:
            try:
                subset = json.loads(subset_json)
                if not subset or not isinstance(subset, list):
                    st.warning("Invalid JSON array provided.")
                else:
                    success, msg = split_identity(src_label_split, new_label_split, target_cat_split, subset, threshold=global_threshold)
                    if success:
                        _run_async_notif(notify_admin_action, performed_by=st.session_state['auth']['user'], action_type="SPLIT", from_label=src_label_split, to_label=new_label_split, signature="manual_split")
                        st.success(msg)
                        st.rerun()
                    else:
                        st.error(msg)
            except Exception as e:
                st.error(f"JSON Parse Exception: {e}")
        else:
            st.error("Operation halted: Source and Target parameters missing.")

    # Archive & Restore
    st.divider()
    st.subheader("Archival Controls")
    dl = st.text_input("Target Entity for State Change", placeholder="EMP001_Name", key="archive_input")
    c_del1, c_del2 = st.columns(2)
    with c_del1:
        if st.button("Move to Isolation"): 
            soft_delete_label(dl)
            _run_async_notif(notify_admin_action, performed_by=st.session_state['auth']['user'], action_type="SOFT_DELETE", from_label=dl, to_label="Trash", signature="manual")
            st.session_state.action_msg = ("success", f"Entity {dl} securely isolated.")
            st.rerun()
    with c_del2:
        if st.button("Restore from Isolation"): 
            success, msg = restore_label(dl)
            if success: 
                _run_async_notif(notify_admin_action, performed_by=st.session_state['auth']['user'], action_type="RESTORE", from_label="Trash", to_label=dl, signature="manual")
                st.session_state.action_msg = ("success", msg)
            else: 
                st.session_state.action_msg = ("error", msg)
            st.rerun()

    # System Health
    st.divider()
    if st.button("Force Global Index Regeneration", type="primary", key="btn_rebuild"):
        rebuild_index()
        st.session_state.action_msg = ("success", "Vector index purged and reconstructed.")
        st.rerun()
    
    # PII / Privacy
    st.divider()
    st.subheader("Data Privacy (PII Compliance)")
    label_pii = st.text_input("Target Identity for Purge Operations", key="pii_label")
    c_pii1, c_pii2 = st.columns(2)
    with c_pii1:
        if st.button("Package Data (ZIP Extract)", key="btn_pii_zip"):
            path = export_pii_zip(label_pii)
            st.download_button("Download Encrypted Archive", open(path,"rb"), file_name=os.path.basename(path))
    with c_pii2:
        if st.button("Execute Permanent Erasure", key="btn_pii_del"):
            rp, sig = delete_pii_and_report(label_pii, os.getenv("APP_HMAC_SECRET","secret"))
            st.download_button("Download Audit Certificate", open(rp,"rb"), file_name=os.path.basename(rp))
            st.success("Target data structures permanently removed.")

    # Database Fix Tools
    st.divider()
    st.subheader("Manual Log Synchronization")
    st.caption("Remedy disassociated historical records bypassing automated heuristics.")
    c_fix1, c_fix2 = st.columns(2)
    with c_fix1: 
        bad_id = st.text_input("Source Contaminated ID", value="EMP024_Name", key="fix_old")
    with c_fix2: 
        good_id = st.text_input("Destination Verified ID", value="EMP025_Name", key="fix_new")
        
    if st.button("Commit Log Migration", key="btn_fix_logs"):
        if bad_id and good_id:
            try:
                from core.database import conn_attendance
                new_clean_name = good_id.split("_")[1] if "_" in good_id else good_id
                with conn_attendance() as conn:
                    cursor = conn.execute("SELECT count(*) FROM attendance WHERE emp_id=?", (bad_id,))
                    count = cursor.fetchone()[0]
                    conn.execute("UPDATE attendance SET emp_id=?, name=? WHERE emp_id=?", (good_id, new_clean_name, bad_id))
                    conn.commit()
                st.success(f"Operation complete. {count} records transferred to {good_id}.")
                st.rerun()
            except Exception as e: 
                st.error(f"Migration Exception: {e}")

    # Emergency Face Regeneration
    st.divider()
    st.subheader("Emergency Biometric Regeneration")
    st.warning("Initiate manual extraction logic if file structures exist but the embedding pipeline failed.")
    repair_id = st.text_input("Target Identifier to Recompile", key="repair_id_input")
    
    if st.button("Execute Vector Extraction", key="btn_repair"):
        if repair_id:
            try:
                with conn_registry() as c:
                    c.execute("UPDATE faces_registry SET deleted_at=NULL WHERE person_id=?", (repair_id,))
                    row = c.execute("SELECT sample_paths FROM faces_registry WHERE person_id=?", (repair_id,)).fetchone()
                    if row:
                        paths = json.loads(row[0] or "[]")
                        if paths and os.path.exists(paths[0]):
                            img = cv2.imread(paths[0])
                            app = get_face_app()
                            res = app.get(img)
                            if res:
                                best_face = sorted(res, key=lambda x: x.bbox[2]*x.bbox[3], reverse=True)[0]
                                emb = best_face.embedding
                                c.execute("UPDATE faces_registry SET embedding=? WHERE person_id=?", (pickle.dumps(emb), repair_id))
                                c.commit()
                                rebuild_index()
                                st.success("Extraction successful. Identity vectors updated.")
                            else: 
                                st.error("Operation failed: Machine vision failed to isolate facial features.")
                        else: 
                            st.error("Operation failed: Primary reference image unresolvable.")
                    else: 
                        st.error("Operation failed: Target identifier unregistered.")
            except Exception as e: 
                st.error(f"System Error: {e}")