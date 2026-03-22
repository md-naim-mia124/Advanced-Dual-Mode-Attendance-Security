"""
System Configuration & Operations Control Module
Centralized dashboard for defining verification strictness, modifying threshold heuristics, 
managing alert cooldown schedules, and establishing automated reporting chronologies.
"""

import streamlit as st
import time
from config.settings import DEFAULT_CONFIG  

try:
    from core.scheduler import update_digest_schedule, nightly_digest
except ImportError:
    update_digest_schedule = None
    nightly_digest = None

st.set_page_config(page_title="Settings", page_icon="⚙️", layout="wide")

if "config" not in st.session_state:
    st.session_state.config = DEFAULT_CONFIG.copy()

st.session_state.setdefault("auth", {"role": "guest", "user": "guest"})
st.title("⚙️ System Configuration")

cfg = st.session_state.config.copy()

# --- Verification Settings ---
st.header("Verification Policy Matrix")
verify_cfg = cfg.setdefault("verify", DEFAULT_CONFIG["verify"].copy())
c1, c2 = st.columns(2)
with c1:
    verify_cfg["max_attempts"] = st.number_input(
        "Maximum Authorization Attempts", 1, 5, verify_cfg.get("max_attempts", 3), key="max_attempts",
        help="Limits successive failed authentication queries before imposing a temporary access block."
    )
    verify_cfg["verification_timeout_sec"] = st.slider(
        "Timeout Boundary (Seconds)",
        10,
        60,
        verify_cfg.get("verification_timeout_sec", 25),
        1,
        key="verification_timeout",
    )
with c2:
    verify_cfg["choice_timeout_sec"] = st.slider(
        "Method Selection Window (Seconds)",
        5,
        60,
        verify_cfg.get("choice_timeout_sec", 15),
        1,
        key="choice_timeout",
    )

st.markdown("---")
st.subheader("Biometric Recognition Tuning")
c1, c2, c3 = st.columns(3)
with c1:
    verify_cfg["face_match_hits_req"] = st.slider(
        "Validation Frame Requirement",
        3,
        15,
        verify_cfg.get("face_match_hits_req", 3),
        1,
        key="face_hits",
        help="Consecutive frames required to formulate a secure identification consensus.",
    )
with c2:
    verify_cfg["face_consistency_sec"] = st.slider(
        "Temporal Consistency Threshold (Seconds)",
        0.3,
        3.0,
        verify_cfg.get("face_consistency_sec", 0.3),
        0.1,
        key="face_consistency",
        help="Sustained physical presence required post-match.",
    )
with c3:
    verify_cfg["faceid_tolerance"] = st.slider(
        "Vector Matching Tolerance",
        0.45,
        0.60,
        verify_cfg.get("faceid_tolerance", 0.53),
        0.01,
        key="face_tolerance",
        help="Defines algorithmic strictness. Default is calibrated for InsightFace infrastructure.",
    )

st.markdown("---")
# --- Watch Mode Settings ---
st.header("Surveillance Protocol Controls")
watch_cfg = cfg.setdefault("watch", DEFAULT_CONFIG["watch"].copy())

st.subheader("Event Escalation Thresholds")
c1, c2 = st.columns(2)
with c1:
    watch_cfg["unknown_cumulative_sec"] = st.number_input(
        "Unknown Presence Warning Trigger (Seconds)", 
        1,
        600,
        watch_cfg.get("unknown_cumulative_sec", 5),
        1,
        key="watch_unknown",
        help="UI notification threshold for unrecognized bodies entering the active zone."
    )
    watch_cfg["camera_source"] = st.text_input(
        "Video Data Source",
        watch_cfg.get("camera_source", "0"),
        key="watch_cam_source",
        help="Accepts hardware index or fully qualified RTSP pathing."
    )
with c2:
    watch_cfg["linger_after_verify_sec"] = st.number_input(
        "Verified Subject Loitering Trigger (Seconds)",
        10,
        600,
        watch_cfg.get("linger_after_verify_sec", 60),
        5,
        key="watch_linger",
        help="Triggers an alert if cleared personnel refuse to vacate the operational zone."
    )

st.markdown("---")
st.subheader("Unregistered Identity Subsystem")
watch_cfg["enable_unknown_saving"] = st.toggle(
    "Automated Extraction of Unidentified Persons",
    value=watch_cfg.get("enable_unknown_saving", True),
    key="watch_enable_unknown_save",
    help="Initializes structural profiles for unrecognized entities persisting in frame."
)
c1, c2 = st.columns(2)
with c1:
    watch_cfg["unknown_save_sec"] = st.slider(
        "Database Extraction Threshold (Seconds)", 10, 300, 
        watch_cfg.get("unknown_save_sec", 20), 5,
        key="watch_save_sec",
        help="Time boundary before committing the unidentified face to internal storage."
    )
with c2:
    watch_cfg["unknown_email_sec"] = st.slider(
        "Admin Alert Escalation (Seconds)", 20, 600, 
        watch_cfg.get("unknown_email_sec", 60), 10,
        key="watch_email_sec",
        help="Follow-up time frame to initiate administrative email notifications regarding the new entity."
    )

st.markdown("---")
st.subheader("Algorithm Polling Metrics")
c1, c2, c3 = st.columns(3) 
with c1:
    watch_cfg["recheck_unknown_sec"] = st.slider(
        "Unknown Re-evaluation Interval (Seconds)", 0.5, 5.0, watch_cfg.get("recheck_unknown_sec", 1.5), 0.1,
        key="watch_recheck_unknown",
        help="Polling rate to check if an unknown individual has been subsequently registered."
    )
    watch_cfg["min_detection_area"] = st.slider(
        "Minimum Body Detection Area (Pixels)", 100, 2000, watch_cfg.get("min_detection_area", 400), 50,
        key="watch_min_area",
        help="Filters out distant or anomalous structural noise."
    )

with c2:
    watch_cfg["recheck_known_sec"] = st.slider(
        "Verified Subject Re-evaluation (Seconds)", 5.0, 60.0, watch_cfg.get("recheck_known_sec", 25.0), 1.0,
        key="watch_recheck_known",
        help="Polling rate to confirm the tracked body remains the initially verified individual."
    )
    watch_cfg["stale_prune_sec"] = st.slider(
        "Memory Discard Window (Seconds)", 1.0, 10.0, watch_cfg.get("stale_prune_sec", 3.0), 0.5,
        key="watch_stale_prune",
        help="Grace period before dropping tracking parameters when a subject exits the feed."
    )

with c3:
    watch_cfg["frame_skip"] = st.slider(
        "Inference Interleaving Rate",
        1, 
        5, 
        watch_cfg.get("frame_skip", 1), 
        1,
        key="watch_frame_skip",
        help="Dictates GPU/CPU loading by processing 1 out of N frames."
    )
    watch_cfg["label_vote_threshold"] = st.slider(
        "Tracker Stability Filter", 1, 5, watch_cfg.get("label_vote_threshold", 2), 1,
        key="watch_vote_thresh",
        help="Accumulated classification votes required to override initial predictions."
    )

st.markdown("---")
st.subheader("DeepSORT Engine Configuration")
c1, c2, c3 = st.columns(3)
with c1:
    watch_cfg["ds_max_age"] = st.slider(
        "Maximum Tracking Age Memory", 2, 30, watch_cfg.get("ds_max_age", 5), 1,
        key="watch_ds_max_age",
        help="Dictates occlusion resilience vs. computational ghosting."
    )
with c2:
    watch_cfg["ds_n_init"] = st.slider(
        "Initialization Confirmation Baseline", 1, 5, watch_cfg.get("ds_n_init", 2), 1,
        key="watch_ds_n_init",
        help="Detections necessary to spawn a persistent spatial tracker."
    )
with c3:
    watch_cfg["ds_nms_overlap"] = st.slider(
        "Non-Maximum Suppression (NMS)", 0.1, 1.0, watch_cfg.get("ds_nms_overlap", 0.7), 0.05,
        key="watch_ds_nms",
        help="Bounding box overlap elimination threshold."
    )

st.markdown("---")
# --- Alert Settings ---
st.header("Notification Routing")
alert_cfg = cfg.setdefault("alerts", DEFAULT_CONFIG["alerts"].copy())
c1, c2 = st.columns(2)
with c1:
    alert_cfg["cooldown_minutes"] = st.number_input("Global Alert Cooldown Envelope (Min)", 1, 240, alert_cfg.get("cooldown_minutes", 30), 5, key="alert_cooldown")
    
    alert_cfg["suspicious_email_cooldown_min"] = st.number_input(
        "Suspicious Activity Action Suppression (Min)", 1, 60, 
        alert_cfg.get("suspicious_email_cooldown_min", 5), 1, 
        key="suspicious_email_cooldown",
        help="Prevents network spamming when the same suspicious entity repeatedly cycles into frame."
    )
    
with c2:
    alert_cfg["daily_digest_time"] = st.text_input(
        "Scheduled Digest Transmission Time (HH:MM)",
        alert_cfg.get("daily_digest_time", "21:55"),
        key="alert_digest_time",
    )
default_emails = ",".join(alert_cfg.get("recipients", ["admin@office.local"]))
email_str = st.text_input(
    "Authorized Endpoints (Comma-Separated List)", default_emails, key="alert_recipients"
)
alert_cfg["recipients"] = [email.strip() for email in email_str.split(",") if email.strip()]

st.markdown("---")
# --- Data Retention ---
st.header("Data Lifecycle Management")
ret_cfg = cfg.setdefault("retention", DEFAULT_CONFIG["retention"].copy())

c1, c2, c3, c4 = st.columns(4)
with c1:
    ret_cfg["verify_days"] = st.number_input(
        "Verified Authentication Artifacts (Days)", 1, 365, ret_cfg.get("verify_days", 90), 1, key="ret_verify"
    )
with c2:
    ret_cfg["suspicious_days"] = st.number_input(
        "Security Escalation Data (Days)",
        7,
        365,
        ret_cfg.get("suspicious_days", 180),
        1,
        key="ret_suspicious",
    )
with c3:
    ret_cfg["temp_days"] = st.number_input(
        "Temporary Diagnostic Images (Days)", 1, 30, ret_cfg.get("temp_days", 7), 1, key="ret_temp"
    )
with c4:
    ret_cfg["unknowns_days"] = st.number_input(
        "Unregistered Entity Retention (Days)", 7, 90, ret_cfg.get("unknowns_days", 30), 1, key="ret_unknowns"
    )

st.markdown("---")
# --- Performance Settings ---
st.header("Hardware Utilization Parameters")
perf_cfg = cfg.setdefault("performance", DEFAULT_CONFIG["performance"].copy())
c1, c2 = st.columns(2)
with c1:
    perf_cfg["frame_skip"] = st.slider(
        "Primary Inference Drop Rate", 
        1,
        8,
        perf_cfg.get("frame_skip", 2),
        1,
        key="perf_fskip",
        help="System-wide optimization parameter to dictate active compute load.",
    )
    perf_cfg["start_debounce_frames"] = st.slider(
        "Initialization Debounce Filter",
        2,
        10,
        perf_cfg.get("start_debounce_frames", 4),
        1,
        key="perf_debounce_f",
        help="Requisite frames indicating structural stability before initiating the primary logic path.",
    )
    perf_cfg["track_hits_enter"] = st.slider(
        "Minimum Localization Requirement",
        1,
        5,
        perf_cfg.get("track_hits_enter", 3),
        1,
        key="perf_track_hits",
    )
with c2:
    perf_cfg["max_tracks"] = st.slider(
        "Concurrent Subject Saturation",
        1,
        10,
        perf_cfg.get("max_tracks", 5),
        1,
        key="perf_maxtracks",
    )
    perf_cfg["start_debounce_gap_sec"] = st.slider(
        "Debounce Disruption Tolerance (Seconds)",
        0.2,
        1.5,
        perf_cfg.get("start_debounce_gap_sec", 0.5),
        0.1,
        key="perf_debounce_s",
    )
    perf_cfg["track_ttl"] = st.slider(
        "Localization Lifespan Memory",
        5,
        30,
        perf_cfg.get("track_ttl", 15),
        1,
        key="perf_track_ttl",
    )

st.markdown("---")
# --- Backend Model Selection ---
st.header("Core Architectural Dependencies")
back_cfg = cfg.setdefault("backend", DEFAULT_CONFIG["backend"].copy())
c1, c2 = st.columns(2)
with c1:
    detector_options = ["yunet", "haar"]
    current_detector = back_cfg.get("detector", "yunet")
    if current_detector not in detector_options:
        current_detector = "yunet"
    detector_index = detector_options.index(current_detector)
    back_cfg["detector"] = st.selectbox(
        "Structural Detection Framework", detector_options, index=detector_index, key="back_detector"
    )
with c2:
    embedder_options = ["insightface_buffalo_l"] 
    current_embedder = back_cfg.get("embedder", "insightface_buffalo_l")
    if current_embedder not in embedder_options:
        current_embedder = "insightface_buffalo_l"
    embedder_index = embedder_options.index(current_embedder)
    back_cfg["embedder"] = st.selectbox(
        "Vector Processing Engine",
        embedder_options,
        index=embedder_index,
        key="back_embedder",
        help="System defaults to InsightFace encoding standards.",
    )

back_cfg["detector_threshold"] = st.slider(
    "Detection Confidence Boundary",
    0.20,
    0.90,
    back_cfg.get("detector_threshold", 0.35),
    0.05,
    key="back_detector_thresh",
)

st.markdown("---")

# --- Diagnostic and Testing Utilities ---
st.subheader("Diagnostic Systems & Auditing")
st.caption("Verify network connectivity and SMTP infrastructure by overriding the scheduler.")

if st.button("Transmit Administrative Diagnostic Ping", type="secondary", help="Initiate a manual out-of-band digest transmission."):
    if nightly_digest:
        with st.spinner("Compiling and Dispatching..."):
            success = nightly_digest()
            if success:
                st.success("Network transmission complete. Please verify reception on authorized endpoints.")
            else:
                st.error("Transmission sequence failed. Refer to primary host logs.")
    else:
        st.error("System Failure: Automation pipeline uninitialized.")

st.markdown("---")

# --- Save Button ---
if st.button("Commit System Configuration", type="primary"):
    st.session_state.config = cfg
    
    new_time = alert_cfg.get("daily_digest_time", "19:00")
    
    if update_digest_schedule:
        success = update_digest_schedule(new_time)
        if success:
            st.success(f"System memory updated. Cron scheduling revised to {new_time}.")
        else:
            st.warning("Variables assigned, but Cron scheduler modification failed.")
    else:
        st.warning("Variables assigned, but internal scheduler module is not active.")

    time.sleep(1.5)
    st.rerun()