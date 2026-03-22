# pages/5_📈_Logs_&_Health.py

"""
Live System Dashboard & Telemetry Module
Delivers real-time visualizations regarding hardware utilization (CPU, Disk), 
camera pipeline stability, and aggregations of daily operational attendance data.
"""

import streamlit as st
import time
import psutil 
from datetime import datetime, date
import pandas as pd
import base64
import os
import json
import ast
from services.analytics import daily_counters, export_csv_filtered
from config.settings import DEFAULT_CONFIG

st.set_page_config(page_title="Live Dashboard", page_icon="📈", layout="wide")

def _path_to_base64_image(path):
    """Converts server-side image paths to Base64 URIs for client-side dataframe rendering."""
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

# --- Context and Authentication Initialization ---
st.session_state.setdefault("auth", {"role":"admin","user":"admin"})
st.session_state.setdefault("config", DEFAULT_CONFIG)
st.title("System Telemetry & Operational Analytics")

if st.session_state["auth"]["role"] not in ["admin","security"]:
    st.error("Authentication Error: Access privileges insufficient.")
    st.stop()

if st.button("Query Active Subsystems"):
    st.rerun()

# --- Section 1: Hardware & Inference Health ---
st.subheader("Hardware Diagnostics")
c1, c2, c3, c4 = st.columns(4)

try:
    # Requires an interval definition to accurately calculate utilization deltas
    cpu_percent = psutil.cpu_percent(interval=0.1)
    c1.metric("Processing Load (CPU)", f"{cpu_percent:.1f}%")

    disk_usage = psutil.disk_usage('/')
    disk_free_gb = disk_usage.free / (1024**3)
    c2.metric("Storage Availability", f"{disk_free_gb:.1f} GB")
    
    camera_status = st.session_state.get("camera_status", "Idle") 
    
    # Fetch active frame processing rates
    fps = st.session_state.get("camera_fps", 0.0) 
    
    c3.metric("Video Feed Connectivity", camera_status)
    c4.metric("Inference Pipeline FPS", f"{fps:.1f}")

except Exception as e:
    st.error(f"Telemetry Extraction Failure. Ensure psutil permissions. Details: {e}")


# --- Section 2: Active Roster Metrics ---
st.divider()
st.subheader("Daily Action Summaries")
today_iso = date.today().isoformat()

try:
    stats = daily_counters(today_iso)
    
    sc1, sc2, sc3, sc4, sc5 = st.columns(5)
    sc1.metric("Personnel Entries", stats.get("total_entries", 0))
    sc2.metric("Punctual Accords", stats.get("on_time", 0))
    sc3.metric("Late Arrivals", stats.get("late", 0), delta_color="inverse")
    sc4.metric("Unidentified Subjects", stats.get("unknowns", 0), delta_color="off") 
    sc5.metric("Suspicious Intercepts", stats.get("suspicious", 0), delta_color="inverse") 

    st.divider()
    
    # --- Section 3: Event Stream ---
    st.subheader("Action Registry Archive")
    
    filter_col, _ = st.columns([1, 2])
    with filter_col:
        log_filter = st.radio("Context Filter:", ["All", "Employees", "Unknowns", "Suspicious"], horizontal=True)

    today_logs = export_csv_filtered(date_from=today_iso, date_to=today_iso, as_dict=True)
    
    if not today_logs:
        st.info("System Registry shows no records for the active chronologic constraint.")
    else:
        df_today = pd.DataFrame(today_logs)
        
        if log_filter == "Employees":
            df_today = df_today[df_today['emp_id'].astype(str).str.startswith('EMP')]
        elif log_filter == "Unknowns":
            df_today = df_today[df_today['emp_id'].astype(str).str.startswith('Unknown')]
        elif log_filter == "Suspicious":
            df_today = df_today[df_today['emp_id'].astype(str).str.startswith('Suspicious')]
        
        def force_clean_notes(val):
            """Unpacks localized JSON payloads into sanitized dashboard strings."""
            s = str(val)
            if not s or s == "None" or s == "": return "-"
            if "{" not in s: return s 
            try:
                if "'" in s and '"' not in s: 
                    try: 
                        d = ast.literal_eval(s)
                    except Exception: 
                        d = json.loads(s.replace("'", '"'))
                else: 
                    d = json.loads(s)
                
                if not isinstance(d, dict): return s
                parts = []
                if d.get("message"): parts.append(d.get("message"))
                if d.get("time_status"): parts.append(d.get("time_status").title())
                
                methods = d.get("methods_tried")
                if methods:
                    if isinstance(methods, list):
                        clean_m = ", ".join([str(m).title() for m in methods])
                        parts.append(f"Via: {clean_m}")
                    else:
                        clean_str = str(methods).replace("[", "").replace("]", "").replace("'", "").title()
                        parts.append(f"Via: {clean_str}")
                
                if d.get("similarity"): parts.append(f"Sim: {d.get('similarity')}")
                return " | ".join(parts) if parts else s
            except Exception: 
                return s

        if not df_today.empty:
            if 'notes' in df_today.columns:
                df_today['notes'] = df_today['notes'].apply(force_clean_notes)
                
            df_today['photo_path'] = df_today['photo_path'].apply(_path_to_base64_image)

            desired_cols = ["Time", "Source", "emp_id", "name", "action", "status", "notes", "photo_path"]
            final_cols = [c for c in desired_cols if c in df_today.columns]
            df_today = df_today[final_cols]
            
            st.dataframe(
                df_today,
                column_config={
                    "Time": "Time",
                    "Source": "Hardware Source",
                    "emp_id": "Target ID",
                    "name": "Designation",
                    "action": "Trigger Type",
                    "status": "Result",
                    "notes": "Metadata Details",
                    "photo_path": st.column_config.ImageColumn("Biometric Snapshot", width="small")
                },
                use_container_width=True,
                hide_index=True
            )
        else:
            st.warning(f"No records found under the '{log_filter}' isolation filter.")

except Exception as e:
    st.error(f"Failed to query system analytics framework. Trace Details: {e}")