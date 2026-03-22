# core/email_templates.py

from datetime import datetime

def fmt_dt(dt): 
    """Formats datetime objects into a standard 12-hour readable string."""
    return dt.strftime("%I:%M:%S %p, %d %B %Y")

# ----------------- SUBJECT LINES -----------------
# Functions generating standardized email subject lines for various system events.

def verification_failed_subject(dt):
    return f"Verification Failure Event — [Date: {dt.strftime('%d %B %Y')}, Time: {dt.strftime('%I:%M:%S %p')}]"

def unknown_person_alert_subject(label, when):
    return f"New Unknown Person Alert — [{label}] — {when.strftime('%d %B %Y, %I:%M:%S %p')}"

def suspicious_subject(label, when):
    return f"Suspicious Presence Detected — [{label}] — {when.strftime('%d %B %Y, %I:%M:%S %p')}"

def daily_digest_subject(day): 
    return f"Daily Security & Attendance Digest — [{day.strftime('%d %B %Y')}]"

def system_alert_subject(kind): 
    return f"System Health Alert — [{kind}]"

def admin_action_subject(action): 
    return f"Admin Action Logged — [{action} Operation]"


# ----------------- HTML BODY TEMPLATES -----------------
# Generates HTML formatted email bodies. HTML tags (<br>, <b>) are used 
# because standard newline characters (\n) are ignored in HTML email rendering.

def verification_failed_body(detection_time, duration_s, methods_tried, last_method, location, max_attempts):
    methods_line = ", ".join(methods_tried or [])
    return f"""
    Dear Administrator,<br><br>

    A person has failed to verify their identity after <b>{max_attempts}</b> consecutive attempts.<br><br>

    <b>Details:</b><br><br>
    &bull; Event Type: Verification Failed ({max_attempts}x)<br><br>
    &bull; Detection Time: {fmt_dt(detection_time)}<br><br>
    &bull; Duration in Front of Camera: {duration_s} seconds<br><br>
    &bull; Methods Tried: {methods_line if methods_line else "N/A"}<br><br>
    &bull; Last Method: {last_method or "N/A"}<br><br>
    &bull; Location: {location or "N/A"}<br><br>

    <b>Action:</b> This person’s verification process has been automatically blocked for the rest of the day.<br><br>

    Best regards,<br>
    Automated Attendance & Security System
    """

def unknown_person_alert_body(label, first_seen, total_s, zone, location):
    return f"""
    Dear Administrator,<br><br>

    A new unknown person has been detected and saved by the system.<br><br>

    <b>Details:</b><br><br>
    &bull; Person Label: <b>{label}</b><br><br>
    &bull; Event Type: New Unknown Person Saved<br><br>
    &bull; First Detected: {fmt_dt(first_seen)}<br><br>
    &bull; Total Duration Seen: {total_s} seconds<br><br>
    &bull; Detection Zone: {zone}<br><br>
    &bull; Location: {location or "N/A"}<br><br>

    <b>Action:</b> A snapshot has been saved to the database. Please review in the 'All Faces Manager' to identify or move to 'Suspicious'.<br><br>

    Best regards,<br>
    Automated Attendance & Security System
    """

def suspicious_body(label, first_seen, last_seen, total_s, zone, detection_mode): 
    last_seen_str = fmt_dt(last_seen)
    
    # Handle instant alerts where duration is effectively zero
    if total_s == 0:
        last_seen_str = "N/A (Instant Alert)"
    elif first_seen.date() != last_seen.date():
        last_seen_str = fmt_dt(last_seen)

    return f"""
    Dear Administrator,<br><br>

    A suspicious person was detected in front of the camera for an unusual duration.<br><br>

    <b>Details:</b><br><br>
    &bull; Person Label: <b>{label}</b><br><br>
    &bull; Event Type: Suspicious Presence ({detection_mode})<br><br>
    &bull; First Detected: {fmt_dt(first_seen)}<br><br>
    &bull; Last Seen: {last_seen_str}<br><br>
    &bull; Total Duration: {total_s} seconds<br><br>
    &bull; Zone: {zone}<br><br>

    <b>Action:</b> A snapshot has been recorded and stored in the system under “suspicious persons” for further investigation.<br><br>

    Best regards,<br>
    Automated Attendance & Security System
    """

def daily_digest_body(attendance_summary, security_summary, health, remarks):
    vfail_count = security_summary.get('vfail_3x', 0) 
    
    return f"""
    Dear Administrator,<br><br>

    Here is the daily summary of attendance and security events for <b>{attendance_summary.get('date','(date)')}</b>.<br><br>

    <b>Attendance Summary:</b><br><br>
    &bull; Total Employees Verified: {attendance_summary.get('total',0)}<br><br>
    &bull; Early Attendance: {attendance_summary.get('early',0)}<br><br>
    &bull; On-time Attendance: {attendance_summary.get('on_time',0)}<br><br>
    &bull; Late Attendance: {attendance_summary.get('late',0)}<br><br>
    &bull; Absent: {attendance_summary.get('absent',0)}<br><br>

    <b>Security Summary:</b><br><br>
    &bull; New Unknown Persons: {security_summary.get('unknown_count',0)}<br><br>
    &bull; New Suspicious Events: {security_summary.get('suspicious_events',0)}<br><br>
    &bull; Verification Failures (multi-attempt): {vfail_count}<br><br>

    <b>System Health:</b><br><br>
    &bull; CPU Usage (avg): {health.get('cpu','?')}%<br><br>
    &bull; Disk Free: {health.get('disk','?')} GB<br><br>
    &bull; Camera Status: {health.get('camera','?')}<br><br>
    &bull; Last Reindex Job: {health.get('reindex','?')}<br><br>
    &bull; Last Retention Cleanup: {health.get('retention','?')}<br><br>

    <b>Remarks:</b> {remarks}<br><br>

    Thank you for monitoring through the Automated Attendance & Security System.
    """

def system_alert_body(kind, detected_at, detail, suggestion):
    return f"""
    Dear Administrator,<br><br>

    The system has detected a health anomaly that requires attention.<br><br>

    <b>Details:</b><br><br>
    &bull; Alert Type: {kind}<br><br>
    &bull; Detected At: {fmt_dt(detected_at)}<br><br>
    &bull; Details: {detail}<br><br>

    <b>Suggested Action:</b> {suggestion}<br><br>

    Best regards,<br>
    Automated Attendance & Security System
    """

def admin_action_body(performed_by, action, from_label, to_label, when, signature):
    return f"""
    Dear Administrator,<br><br>

    An administrative change has been recorded in the system audit log.<br><br>

    <b>Action Details:</b><br><br>
    &bull; Performed By: {performed_by}<br><br>
    &bull; Action Type: <b>{action}</b><br><br>
    &bull; Target / From: {from_label}<br><br>
    &bull; Result / To: {to_label}<br><br>
    &bull; Timestamp: {fmt_dt(when)}<br><br>
    &bull; Signature: <small>{signature}</small><br><br>

    Note: This log entry has been securely signed for tamper protection.<br><br>

    Best regards,<br>
    Automated Attendance & Security System
    """