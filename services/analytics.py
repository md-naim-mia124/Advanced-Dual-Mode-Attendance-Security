# services/analytics.py

"""
Analytics and Reporting Engine
Handles data aggregation, temporal calculations, and export formatting for attendance 
logs, security events, and automated payroll report generation.
"""

import csv, io
import sqlite3
import json
import os
import re 
from collections import Counter, defaultdict
from datetime import datetime, date, timedelta
import pandas as pd
from PIL import Image as PILImage 
from openpyxl import Workbook 
from openpyxl.drawing.image import Image as XLImage
from openpyxl.styles import Font, Alignment, Border, Side, PatternFill
from openpyxl.utils import get_column_letter

from core.database import conn_attendance, get_all_known_personnel
from config.settings import DEFAULT_CONFIG 
from services.face_registry import list_faces 
import ast

try: 
    from core.fsm_verify import _get_current_config 
except ImportError: 
    _get_current_config = lambda: DEFAULT_CONFIG

# --- Formatting Utilities ---

def _format_notes(notes_val, status=None, action=None) -> str:
    """Parses and sanitizes raw JSON metadata from database records into human-readable strings."""
    if notes_val is None: return ""
    if status == 'unknown': return "Unrecognized Activity Detected"
    elif status == 'suspicious': return "Suspicious Activity Detected"
    
    if isinstance(notes_val, dict): 
        notes = notes_val
    else:
        s = str(notes_val).strip()
        if not s: return ""
        try:
            if s.startswith("{") and "'" in s and '"' not in s: 
                s = s.replace("'", '"')
            notes = json.loads(s)
        except Exception: 
            return s

    try:
        parts = []
        msg = notes.get("message")
        if msg and msg not in ["Attendance logged", "Access Granted", "Entry Recorded", "Suspicious Activity Detected", "Unrecognized Person Detected"]: 
            parts.append(msg)
            
        time_status = notes.get("time_status")
        if time_status:
            parts.append(str(time_status).title())
            
        methods = notes.get("methods_tried")
        if methods:
            if isinstance(methods, list):
                clean_methods = ", ".join([str(m).title() for m in methods])
                parts.append(f"Via: {clean_methods}")
            else:
                clean_str = str(methods).replace("[", "").replace("]", "").replace("'", "").replace('"', "").title()
                parts.append(f"Via: {clean_str}")
                
        sim = notes.get("similarity")
        if sim: 
            parts.append(f"Sim: {float(sim):.2f}")
            
        return " | ".join(parts)
    except Exception: 
        return str(notes_val)

def _get_source_from_notes(notes_val):
    """Extracts hardware source origination metadata."""
    try:
        if isinstance(notes_val, str) and notes_val.strip().startswith("{"):
             return json.loads(notes_val.replace("'", '"')).get("source", "Verify Camera")
        return "Verify Camera"
    except Exception: 
        return "Verify Camera"

def _iso_to_12h_local(iso_time_str):
    """Transforms strict ISO 8601 timestamps into 12-hour AM/PM localized formats."""
    if not iso_time_str: return None
    try:
        dt_obj = datetime.fromisoformat(iso_time_str)
        return dt_obj.strftime("%I:%M:%S %p")
    except ValueError: 
        return iso_time_str

def _calculate_office_time_diff(entry_time_str, exit_time_str, config) -> str:
    """Calculates chronological duration between authenticated entry and exit events."""
    if not entry_time_str or not exit_time_str: return "N/A"
    try:
        time_format = "%I:%M:%S %p"
        dummy_date = datetime(2000, 1, 1)
        entry_dt = datetime.strptime(entry_time_str, time_format).replace(year=dummy_date.year, month=dummy_date.month, day=dummy_date.day)
        exit_dt = datetime.strptime(exit_time_str, time_format).replace(year=dummy_date.year, month=dummy_date.month, day=dummy_date.day)
        
        # Adjust for overnight shifts crossing the midnight boundary
        if exit_dt < entry_dt: 
            exit_dt += timedelta(days=1)
            
        total_duration = exit_dt - entry_dt
        total_duration_minutes = total_duration.total_seconds() / 60
        std_hours = config.get("verify", {}).get("standard_work_hours", 8.0)
        diff_minutes = total_duration_minutes - (std_hours * 60)
        return f"{int(diff_minutes)}"
    except Exception: 
        return "Error"

# --- Main Analytical Aggregators ---

def calculate_summary_from_logs(logs: list):
    """Aggregates event matrices into a concise statistical summary dictionary."""
    summary = {
        "total_logs": len(logs), "success_entry": 0, "success_exit": 0,
        "status_late": 0, "status_early": 0, "status_on_time": 0,
        "method_face": 0, "method_qr": 0, "method_rfid": 0,
        "failed_attempts": 0, "blocked": 0, "unique_users": set()
    }
    
    for log in logs:
        status = log.get("status")
        action = log.get("action")
        method = log.get("method")
        emp_id = log.get("emp_id")
        
        if emp_id and emp_id.startswith("EMP"): 
            summary["unique_users"].add(emp_id)
            
        raw_notes = str(log.get("notes", "")).lower()
        if status == "success":
            if action == "entry":
                summary["success_entry"] += 1
                if "late" in raw_notes: summary["status_late"] += 1
                elif "on-time" in raw_notes: summary["status_on_time"] += 1
                elif "early" in raw_notes: summary["status_early"] += 1
            elif action == "exit": 
                summary["success_exit"] += 1
        elif status == "fail_temp": 
            summary["failed_attempts"] += 1
        elif status == "blocked": 
            summary["blocked"] += 1
            
        if method == "face": summary["method_face"] += 1
        elif method == "qr": summary["method_qr"] += 1
        elif method == "rfid": summary["method_rfid"] += 1
        
    summary["unique_users"] = len(summary["unique_users"])
    return summary

def daily_counters(date_iso: str):
    """Queries operational records to generate daily Key Performance Indicators (KPIs)."""
    with conn_attendance() as c:
        rows = c.execute("SELECT status, notes, emp_id FROM attendance WHERE date=?", (date_iso,)).fetchall()
        
    total_entries = 0
    late_count = 0
    on_time_count = 0
    unknowns = 0
    suspicious = 0
    
    for status, notes_str, emp_id in rows:
        eid = str(emp_id)
        if status == 'success':
            total_entries += 1
            try:
                n_str = str(notes_str).lower()
                if "late" in n_str: late_count += 1
                elif "on-time" in n_str: on_time_count += 1
            except Exception: 
                pass
                
        if eid.startswith("Unknown") or status == "unknown": 
            unknowns += 1
        elif eid.startswith("Suspicious") or status == "suspicious": 
            suspicious += 1
            
    return {"total_entries": total_entries, "on_time": on_time_count, "late": late_count, "unknowns": unknowns, "suspicious": suspicious}

def monthly_rollup(emp_id: str, month_prefix: str):
    """Computes a high-level attendance status frequency distribution for a given month."""
    with conn_attendance() as c:
        rows=c.execute("SELECT status FROM attendance WHERE emp_id LIKE ? AND date LIKE ?", (f"%{emp_id}%", f"{month_prefix}-%")).fetchall()
    cnt=Counter([r[0] for r in rows])
    return dict(cnt)

def export_csv_filtered(date_from=None, date_to=None, name=None, method=None, status=None, action=None, as_dict=False):
    """Constructs a parameterized SQL query to filter the attendance table and returns formatted results."""
    q = "SELECT date, emp_id, name, action, status, method, timestamp AS time_iso, photo_path, attempts AS attempts_used, notes FROM attendance WHERE 1=1"
    args = []
    
    if date_from: q += " AND date >= ?"; args.append(date_from)
    if date_to: q += " AND date <= ?"; args.append(date_to)
    if name: q += " AND (name LIKE ? OR emp_id LIKE ?)"; args.extend([f"%{name}%", f"%{name}%"])
    if method: q += " AND method=?"; args.append(method)
    if status: q += " AND status=?"; args.append(status)
    if action: q += " AND action=?"; args.append(action)
    q += " ORDER BY time_iso DESC"
    
    with conn_attendance() as c: 
        c.row_factory = sqlite3.Row
        rows = c.execute(q, args).fetchall()
        
    dict_rows = [dict(row) for row in rows]
    for row in dict_rows:
        row['Time'] = _iso_to_12h_local(row.get('time_iso'))
        curr_name = row.get('name', '')
        curr_id = row.get('emp_id', '')
        curr_status = row.get('status', '') 
        curr_action = row.get('action', '') 
        
        if str(curr_id).startswith("EMP") and "_" in curr_id:
            try: 
                parts = curr_id.split("_", 1)
                if len(parts) > 1: row['name'] = parts[1]
            except Exception: 
                row['name'] = curr_id
        else: 
            row['name'] = curr_id
        
        row['Source'] = _get_source_from_notes(row.get('notes'))
        row['notes'] = _format_notes(row.get('notes'), status=curr_status, action=curr_action)
        if 'time_iso' in row: del row['time_iso']
        row['Date'] = row.pop('date')
        
    if as_dict: return dict_rows
    
    buf = io.StringIO()
    w = csv.writer(buf)
    if not dict_rows: return buf.getvalue()
    
    headers = dict_rows[0].keys()
    w.writerow(headers)
    for r in dict_rows: 
        w.writerow(r.values())
        
    return buf.getvalue()

def get_processed_logs(date_from=None, date_to=None, name=None, method=None, status=None, action=None):
    """
    Transforms atomic entry/exit logs into consolidated daily shifts suitable for payroll reporting.
    Handles anomalies such as absent days and incomplete shifts.
    """
    config = _get_current_config()
    q = "SELECT date, emp_id, name, action, status, method, timestamp AS time_iso, photo_path, notes FROM attendance WHERE status='success'"
    args = []
    if date_from: q += " AND date >= ?"; args.append(date_from)
    if date_to: q += " AND date <= ?"; args.append(date_to)
    if name: q += " AND (name LIKE ? OR emp_id LIKE ?)"; args.extend([f"%{name}%", f"%{name}%"])
    q += " ORDER BY time_iso ASC" 

    with conn_attendance() as c: 
        c.row_factory = sqlite3.Row
        raw_logs = [dict(row) for row in c.execute(q, args).fetchall()]

    start_date = datetime.fromisoformat(date_from).date()
    end_date = datetime.fromisoformat(date_to).date()
    date_range = [start_date + timedelta(days=i) for i in range((end_date - start_date).days + 1)]
    known_personnel = get_all_known_personnel()
    
    all_faces = list_faces("known")
    profile_pic_map = {}
    for f in all_faces:
        if f.get('samples'):
            profile_pic_map[f['label']] = f['samples'][0]

    master_grid = {}
    for person in known_personnel:
        if name and not (name.lower() in person['Name'].lower() or name.lower() in person['ID'].lower()): continue
        prof_pic = profile_pic_map.get(person['ID'], None)
        for dt in date_range:
            date_str = dt.isoformat()
            key = (date_str, person['ID'])
            master_grid[key] = {
                "Date": date_str, "ID": person['ID'], "Name": person['Name'],
                "First Entry": None, "Entry Status": "Absent", 
                "Entry Method": None, "Entry Snapshot": None, 
                "Last Exit": None, "Exit Status": "N/A", 
                "Exit Method": None, "Exit Snapshot": None, 
                "Office Time (Min Diff)": "N/A", 
                "Profile Image": prof_pic 
            }
            
    for log in raw_logs:
        key = (log['date'], log['emp_id']) 
        if key not in master_grid: continue
        local_12h_time = _iso_to_12h_local(log.get('time_iso'))
        
        if log['action'] == 'entry':
            if not master_grid[key]['First Entry']:
                master_grid[key]['First Entry'] = local_12h_time
                master_grid[key]['Entry Method'] = log.get('method')
                master_grid[key]['Entry Snapshot'] = log.get('photo_path')
                master_grid[key]['Entry Status'] = "On Time"
                clean_notes = _format_notes(log.get('notes'))
                if "Late" in clean_notes: master_grid[key]['Entry Status'] = "Late"
                elif "Early" in clean_notes: master_grid[key]['Entry Status'] = "Early"
        elif log['action'] == 'exit':
            master_grid[key]['Last Exit'] = local_12h_time
            master_grid[key]['Exit Method'] = log.get('method')
            master_grid[key]['Exit Snapshot'] = log.get('photo_path')
            master_grid[key]['Exit Status'] = "Exit OK"

    final_list = []
    for (date_val, emp_id), data in master_grid.items():
        if data['Last Exit'] and not data['First Entry']:
            data['Entry Status'] = "Absent"
            data['Office Time (Min Diff)'] = "N/A"
        else:
            diff_min_str = _calculate_office_time_diff(data["First Entry"], data["Last Exit"], config)
            data["Office Time (Min Diff)"] = diff_min_str

        if status:
            if status == 'Absent' and data['Entry Status'] != 'Absent': continue
            if status in ['Late', 'On Time', 'Early'] and data['Entry Status'] != status: continue
        
        if data["Entry Status"] == "Absent":
            data["First Entry"] = "absent"
            data["Last Exit"] = ""
            data["Entry Snapshot"] = ""
            data["Exit Snapshot"] = ""
            
        final_list.append(data)
        
    if not final_list: return pd.DataFrame(), {}
    
    df = pd.DataFrame(final_list)
    df = df.sort_values(by=["Date", "Name"], ascending=[False, True])
    
    summary = {
        "total_days_logged": len(df[df['Entry Status'] != 'Absent']),
        "unique_users": df['ID'].nunique(),
        "total_absent_days": df['Entry Status'].str.contains('Absent').sum(),
    }
    return df, summary

# --- Formatting Utilities (Excel/Digest) ---

def create_excel_with_images(data_list, sheet_title="Logs"):
    """Compiles a list of dictionaries into an openpyxl Workbook object, embedding local images directly into cells."""
    if not data_list: return None
    
    df = pd.DataFrame(data_list)
    
    cols_order = ["Time", "Source", "emp_id", "name", "action", "status", "notes", "photo_path"]
    final_cols = [c for c in cols_order if c in df.columns]
    df = df[final_cols]
    
    df.rename(columns={"emp_id": "ID", "name": "Name", "action": "Action", "status": "Status", "notes": "Details", "photo_path": "Snapshot"}, inplace=True)

    output = io.BytesIO()
    wb = Workbook()
    ws = wb.active
    ws.title = sheet_title
    
    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill(start_color="4F81BD", end_color="4F81BD", fill_type="solid")
    center_align = Alignment(horizontal="center", vertical="center", wrap_text=True)
    thin_border = Border(left=Side(style='thin'), right=Side(style='thin'), top=Side(style='thin'), bottom=Side(style='thin'))

    headers = df.columns.tolist()
    for col_num, header in enumerate(headers, 1):
        cell = ws.cell(row=1, column=col_num, value=header)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = center_align
        cell.border = thin_border
        ws.column_dimensions[get_column_letter(col_num)].width = 22

    row_height = 90
    for r_idx, row in df.iterrows():
        ws_row = r_idx + 2
        ws.row_dimensions[ws_row].height = row_height
        
        for c_idx, col_name in enumerate(headers):
            cell = ws.cell(row=ws_row, column=c_idx + 1)
            val = row[col_name]
            
            if col_name == "Snapshot":
                img_path = str(val)
                if img_path and img_path != "None" and os.path.exists(img_path):
                    try:
                        pil_img = PILImage.open(img_path)
                        pil_img.thumbnail((110, 110))
                        img_byte_arr = io.BytesIO()
                        if pil_img.mode != "RGB": pil_img = pil_img.convert("RGB")
                        pil_img.save(img_byte_arr, format="JPEG")
                        img_byte_arr.seek(0)
                        
                        xl_img = XLImage(img_byte_arr)
                        col_letter = get_column_letter(c_idx + 1)
                        xl_img.anchor = f"{col_letter}{ws_row}"
                        ws.add_image(xl_img)
                        cell.value = "" 
                    except Exception: 
                        cell.value = "Img Error"
                else: 
                    cell.value = "No Img"
            else:
                cell.value = val
            
            cell.alignment = center_align
            cell.border = thin_border

    wb.save(output)
    output.seek(0)
    return output

def generate_daily_digest_blobs(date_iso: str):
    """
    Constructs the operational datasets required for the scheduled daily digest transmission.
    Outputs a structured list of email-ready attachments.
    """
    attachments = []
    
    # 1. Standard Employee Analytics
    raw_emp = export_csv_filtered(date_from=date_iso, date_to=date_iso, status='success', as_dict=True)
    clean_emp = [r for r in raw_emp if str(r.get('emp_id')).startswith('EMP')]
    
    if clean_emp:
        excel_bytes = create_excel_with_images(clean_emp, "Employee Logs")
        if excel_bytes:
            attachments.append((f"Employee_Logs_{date_iso}.xlsx", excel_bytes.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))

    # 2. Security Incidents (Suspicious & Hardware Blocked)
    raw_sus = export_csv_filtered(date_from=date_iso, date_to=date_iso, status='suspicious', as_dict=True)
    raw_blocked = export_csv_filtered(date_from=date_iso, date_to=date_iso, status='blocked', as_dict=True)
    suspicious_list = raw_sus + [r for r in raw_blocked if str(r.get('emp_id')).startswith('Suspicious')]
    
    if suspicious_list:
        excel_bytes = create_excel_with_images(suspicious_list, "Suspicious Logs")
        if excel_bytes:
            attachments.append((f"Suspicious_Logs_{date_iso}.xlsx", excel_bytes.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))

    # 3. Unregistered Individual Discoveries
    raw_unk = export_csv_filtered(date_from=date_iso, date_to=date_iso, status='unknown', as_dict=True)
    
    if raw_unk:
        excel_bytes = create_excel_with_images(raw_unk, "Unknown Logs")
        if excel_bytes:
            attachments.append((f"Unknown_Logs_{date_iso}.xlsx", excel_bytes.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))

    return attachments