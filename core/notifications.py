# core/notifications.py

from datetime import datetime
from typing import List, Optional
import streamlit as st
import numpy as np
from pathlib import Path
import cv2
import asyncio

from core.emailer import send_email, cooled_down
from core.email_templates import (
    fmt_dt, 
    verification_failed_subject,
    verification_failed_body,
    suspicious_subject,
    suspicious_body,
    daily_digest_subject,
    daily_digest_body,
    system_alert_subject,
    system_alert_body,
    unknown_person_alert_subject,
    unknown_person_alert_body,
    admin_action_subject,
    admin_action_body
)
from config.settings import DEFAULT_CONFIG, PHOTOS_DIR

def _get_current_config() -> dict:
    try:
        if "config" in st.session_state:
            return st.session_state.config
    except Exception:
        pass
    return DEFAULT_CONFIG

def _to_list(x) -> List[str]:
    if x is None: return []
    if isinstance(x, (list, tuple)): return [str(i) for i in x]
    return [str(x)]

def _get_ordinal_day(day: int) -> str:
    if 10 <= day % 100 <= 20: suffix = 'th'
    else: suffix = {1: 'st', 2: 'nd', 3: 'rd'}.get(day % 10, 'th')
    return f"{day}{suffix}"

def _save_suspicious_snapshot(frame_bgr: np.ndarray, label: str, mode: str) -> str:
    """Persists a suspicious event snapshot adhering to the defined directory hierarchy."""
    import numpy as np
    try:
        now = datetime.now()
        if mode.lower() == 'verify':
            camera_name = "verify_mode_camera"
        elif mode.lower() == 'watch':
            camera_name = "watch_mode_camera"
        else:
            camera_name = "unknown_mode_camera"
            
        date_folder = now.strftime("%Y-%m-%d")
        target_dir = PHOTOS_DIR / "suspicious" / "instant_detect_alert" / camera_name / date_folder
        target_dir.mkdir(parents=True, exist_ok=True)
        
        timestamp = now.strftime("%I-%M-%S-%p").replace("--", "-")
        filename = f"{label}-{timestamp}.jpg"
        save_path = target_dir / filename
        
        cv2.imwrite(str(save_path), frame_bgr)
        print(f"[Suspicious Alert] Saved instant snapshot: {save_path}")
        return str(save_path)
    except Exception as e:
        print(f"Error saving suspicious snapshot: {e}")
        return None

async def notify_verification_failed(
    user_label: str,
    image_bytes: Optional[bytes],
    methods_tried: Optional[List[str]] = None,
    duration_s: Optional[int] = None,
    last_method: Optional[str] = None,
    location: Optional[str] = None,
    max_attempts: Optional[int] = None
):
    """Constructs and dispatches the failed verification incident report."""
    config = _get_current_config()
    alerts_cfg = config.get("alerts", {})
    verify_cfg = config.get("verify", {})
    
    cooldown_min = int(alerts_cfg.get("cooldown_minutes", 30))
    admin_emails = alerts_cfg.get("recipients", ["admin@office.local"])
    default_location = config.get("site", {}).get("location", "Verify Mode Camera")

    label_for_cooldown = user_label or "unknown_user"
    if not cooled_down(label_for_cooldown, "verify_fail", cooldown_min):
        print(f"[notify_verification_failed] Cooldown active for {label_for_cooldown}. Skipping.")
        return
        
    now = datetime.now()
    attach_name = f"failed_verification_{label_for_cooldown}_{now.strftime('%Y%m%d_%H%M%S')}.jpg"
    mlist = _to_list(methods_tried)
    dur = int(duration_s) if isinstance(duration_s, (int, float)) else 0
    last = (last_method or (mlist[-1] if mlist else "N/A")) or "N/A"
    loc = (location or default_location) or "Verify Mode Camera"
    
    attempts_for_email = max_attempts if max_attempts is not None else verify_cfg.get("max_attempts", 3)
    
    body = verification_failed_body(
        detection_time=now,
        duration_s=dur,
        methods_tried=mlist,
        last_method=last,
        location=loc,
        max_attempts=attempts_for_email
    )
    
    await send_email(
        subject=verification_failed_subject(now),
        body=body,
        to_emails=admin_emails, 
        attachments=[(attach_name, image_bytes, "image/jpeg")] if image_bytes else None,
    )
    print(f"[notify_verification_failed] Notification successfully dispatched for {label_for_cooldown}")

async def notify_unknown_person_saved(
    label: str,
    first_seen: datetime,
    total_s: int,
    zone: str,
    location: str,
    image_path: Optional[str] = None
):
    """Triggers an alert detailing the capture of a newly identified unknown individual."""
    config = _get_current_config()
    alerts_cfg = config.get("alerts", {})
    cooldown_min = int(alerts_cfg.get("cooldown_minutes", 30))
    admin_emails = alerts_cfg.get("recipients", ["admin@office.local"])

    tag = label or "anon_unknown"
    cooldown_tag = "unknown_saved"
    
    if not cooled_down(tag, cooldown_tag, cooldown_min):
        print(f"[notify_unknown_person_saved] Cooldown active for {tag}. Skipping.")
        return

    attachments = []
    if image_path and Path(image_path).exists():
        try:
            with open(image_path, "rb") as f:
                image_bytes = f.read()
            attach_name = Path(image_path).name
            attachments.append((attach_name, image_bytes, "image/jpeg"))
        except Exception as e:
            print(f"Error reading attachment file {image_path}: {e}")

    body = unknown_person_alert_body(
        label=label,
        first_seen=first_seen,
        total_s=total_s,
        zone=zone,
        location=location
    )
    
    await send_email(
        subject=unknown_person_alert_subject(label, datetime.now()),
        body=body,
        to_emails=admin_emails,
        attachments=attachments,
    )
    print(f"[notify_unknown_person_saved] Alert dispatched for unknown person: {label}")


async def notify_suspicious(label, first_seen, last_seen, total_s, zone, detection_mode, attach_path=None, attach_bytes=None, video_bytes=None):
    """Processes and transmits an urgent suspicious presence alert."""
    config = _get_current_config()
    alerts_cfg = config.get("alerts", {})
    cooldown_min = int(alerts_cfg.get("cooldown_minutes", 30))
    admin_emails = alerts_cfg.get("recipients", ["admin@office.local"])

    tag = label or "anon"
    attachments = []
    attach_name = "suspicious_snapshot.jpg"
    
    # Securely process defined attachment paths
    if attach_path:
        p = Path(attach_path)
        if p.exists():
            attach_name = p.name
            try:
                with open(p, "rb") as f:
                    attach_bytes = f.read()
            except Exception as e:
                print(f"Error reading attach_path {attach_path}: {e}")
    
    if attach_bytes:
        attachments.append((attach_name, attach_bytes, "image/jpeg"))
    
    if video_bytes:
        video_name = attach_name.replace(".jpg", ".mp4")
        attachments.append((video_name, video_bytes, "video/mp4"))
        
    await send_email(
        subject=suspicious_subject(label or "Suspicious_No-x", first_seen),
        body=suspicious_body(label or "Suspicious_No-x", first_seen, last_seen, total_s, zone, detection_mode),
        to_emails=admin_emails,
        attachments=attachments,
    )
    print(f"[notify_suspicious] Alert dispatched for {tag}")

async def send_daily_digest(emp_csv, unk_csv, sus_csv, attendance_summary, security_summary, health, remarks):
    """Distributes the comprehensive daily statistical digest and relevant CSV reports."""
    config = _get_current_config()
    admin_emails = config.get("alerts", {}).get("recipients", ["admin@office.local"])
    day = datetime.now()
    
    attachments = []
    if emp_csv: attachments.append((f"Employees_Log_{day.strftime('%Y-%m-%d')}.csv", emp_csv, "text/csv"))
    if unk_csv: attachments.append((f"Unknowns_Log_{day.strftime('%Y-%m-%d')}.csv", unk_csv, "text/csv"))
    if sus_csv: attachments.append((f"Suspicious_Log_{day.strftime('%Y-%m-%d')}.csv", sus_csv, "text/csv"))

    await send_email(
        subject=daily_digest_subject(day),
        body=daily_digest_body(attendance_summary, security_summary, health, remarks),
        to_emails=admin_emails,
        attachments=attachments,
    )
    print("[send_daily_digest] Nightly digest distributed.")

async def system_alert(kind, detail, suggestion):
    """Generates an automated health or maintenance warning."""
    config = _get_current_config()
    admin_emails = config.get("alerts", {}).get("recipients", ["admin@office.local"])
    
    await send_email(
        subject=system_alert_subject(kind), 
        body=system_alert_body(kind, datetime.now(), detail, suggestion), 
        to_emails=admin_emails
    )
    print(f"[system_alert] Health alert '{kind}' dispatched.")

async def notify_admin_action(performed_by, action_type, from_label, to_label, signature):
    """Logs and alerts administrators of significant operational or configuration changes."""
    config = _get_current_config()
    admin_emails = config.get("alerts", {}).get("recipients", ["admin@office.local"])
    now = datetime.now()
    
    subject_str = f"Admin Action: {action_type} on {from_label}"
    body = admin_action_body(
        performed_by=performed_by,
        action=action_type,
        from_label=from_label,
        to_label=to_label,
        when=now,
        signature=signature
    )
    
    await send_email(subject=subject_str, body=body, to_emails=admin_emails)
    print(f"[notify_admin_action] Alert dispatched for operation: {action_type}")