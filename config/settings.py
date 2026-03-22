# config/settings.py

from pathlib import Path
import os
from dotenv import load_dotenv

# Define the absolute path for the base directory of the project
BASE_DIR = Path(__file__).resolve().parent.parent

# Load environment variables from the .env file located in the base directory
load_dotenv(BASE_DIR / ".env", override=False)

# Define core directory paths for storing app data, images, logs, and indexes
DATA_DIR = BASE_DIR / "data"
PHOTOS_DIR = BASE_DIR / "photos"
LOGS_DIR = BASE_DIR / "logs"
INDEX_DIR = BASE_DIR / "index" 
UNKNOWN_PHOTOS_DIR = PHOTOS_DIR / "unknowns" 

# Initialize essential project directories if they do not already exist
for p in [
    DATA_DIR,
    PHOTOS_DIR,
    LOGS_DIR,
    INDEX_DIR,
    PHOTOS_DIR / "known",          # Stores registered employee face images
    PHOTOS_DIR / "verify_shots",   # Stores snapshots taken during attendance verification
    PHOTOS_DIR / "temp",           # Temporary storage for processing
    PHOTOS_DIR / "suspicious",     # Snapshots of flagged suspicious activities
    PHOTOS_DIR / ".trash",         # Deleted or discarded photos
    UNKNOWN_PHOTOS_DIR,            # Snapshots of unregistered/unknown individuals
]:
    try:
        p.mkdir(parents=True, exist_ok=True)
    except Exception as e:
        print(f"Warning: Could not create directory {p}. Error: {e}")

# Define file paths for various SQLite databases used in the system
ATTENDANCE_DB = DATA_DIR / "attendance.db"       # Tracks employee check-ins/outs
REGISTRY_DB = DATA_DIR / "faces_registry.db"     # Stores facial embeddings and user profile data
SECURITY_DB = DATA_DIR / "security_events.db"    # Logs unknown or suspicious person events
AUDIT_DB = DATA_DIR / "audit_log.db"             # Tracks system actions and errors

# Define the path for the main application log file
APP_LOG = LOGS_DIR / "app.log"


def _csv_env(name: str, default: str = "") -> list[str]:
    """
    Helper function to load comma-separated values from environment variables.
    It cleans up whitespace and quotes from the parsed list.
    """
    raw = os.getenv(name, default)
    parts = [x.strip() for x in raw.split(",") if x.strip()]
    return [s.strip(" '\"") for s in parts]


# Main configuration dictionary controlling the behavior of the entire system
DEFAULT_CONFIG = {
    # Settings related to the Attendance Verification Mode
    "verify": {
        "office_start_time": "09:00",           # Standard check-in time
        "standard_work_hours": 8.0,             # Expected daily work duration
        "max_attempts": 3,                      # Allowed failed face matches before rejection
        "face_match_hits_req": 3,               # Consecutive successful matches needed to verify
        "face_consistency_sec": 0.3,            # Time window for consistent face detection
        "faceid_tolerance": 0.53,               # Cosine distance threshold for InsightFace matching
        "verification_timeout_sec": 25,         # Max time allowed for the verification process
        "choice_timeout_sec": 15,               # Timeout for user interactive prompts
    },
    
    # Settings related to the continuous Security/Watch Mode
    "watch": {
        "camera_source": os.getenv("WATCH_CAM_SOURCE", "0"), # Default webcam index or RTSP stream URL
        "unknown_cumulative_sec": 5,            # Time an unknown person must be visible to trigger an event
        "linger_after_verify_sec": 60,          # Grace period for known persons after verification
        
        "enable_unknown_saving": True,          # Toggle saving photos of unknown individuals
        "unknown_save_sec": 20,                 # Cooldown between saving photos of the same unknown person
        "unknown_email_sec": 60,                # Cooldown between email alerts for unknown persons

        "frame_skip": 1,                        # Number of frames to skip to optimize processing
        "min_detection_area": 400,              # Minimum pixel area for a valid face detection
        "label_vote_threshold": 2,              # Number of consistent frames required to assign a tracking label
        "stale_prune_sec": 3.0,                 # Time before dropping a lost tracker
        "recheck_unknown_sec": 1.5,             # Frequency of re-evaluating unknown faces
        "recheck_known_sec": 25.0,              # Frequency of re-evaluating already known faces
        
        # DeepSORT tracking parameters
        "ds_max_age": 5,                        # Maximum frames to keep a lost track alive
        "ds_n_init": 2,                         # Frames required to confirm a new track
        "ds_nms_overlap": 0.7,                  # Non-maximum suppression threshold
    },
    
    # Settings for email and system notifications
    "alerts": {
        "instant": True,                        # Toggle immediate alert dispatch
        "instant_kinds": ["verify", "suspicious", "unknown"], # Types of events that trigger instant alerts
        "cooldown_minutes": 30,                 # Global cooldown to prevent alert spamming
        "suspicious_email_cooldown_min": 5,     # Specific cooldown for suspicious activity emails
        "daily_digest_time": os.getenv("DIGEST_TIME", "21:55"), # Time to send the daily summary email
        "recipients": _csv_env("ADMIN_EMAILS") or ["admin@office.local"], # Target email addresses
    },
    
    # Settings for automated data cleanup and retention policies
    "retention": {
        "verify_days": 90,                      # Keep attendance records for 90 days
        "suspicious_days": 180,                 # Keep suspicious event logs for 180 days
        "security_days": 180,                   # Keep general security logs for 180 days
        "temp_days": 7,                         # Clear temporary files after 7 days
        "unknowns_days": 30                     # Keep photos of unknown individuals for 30 days
    },
    
    # Settings to tune system performance and resource usage
    "performance": {
        "frame_skip": 2,                        # Global frame skip multiplier
        "max_tracks": 5,                        # Maximum number of concurrent face tracks
        "resolution": "auto",                   # Camera resolution setting
        "start_debounce_frames": 4,             # Frames to wait before starting processing
        "start_debounce_gap_sec": 0.5,          # Time gap required for debounce
        "track_iou_stay": 0.3,                  # Intersection over Union threshold for track continuity
        "track_hits_enter": 3,                  # Hits required to register an entry
        "track_ttl": 15,                        # Time-to-live for an inactive track
    },
    
    # Machine learning backend configuration
    "backend": {
        "detector": "yunet",                    # Face detection model
        "embedder": "insightface_buffalo_l",    # Face feature extraction model
        "detector_threshold": 0.35,             # Confidence threshold for face detection
    },
    
    # Application security and authentication settings
    "security": {
        "roles": ["admin", "security", "viewer"], # Available user roles for the system
        "hmac_secret_env": "APP_HMAC_SECRET",     # Environment variable name for the JWT/Session secret
    },
    
    # Hardware integration settings
    "hardware": {
        "rfid_serial": os.getenv("RFID_SERIAL", "").strip() or None, # Serial port for the RFID reader
    },
    
    # Deployment site specific information
    "site": {
        "location": os.getenv("SITE_LOCATION", "Main Entrance Camera"), # Physical location of the camera
    },
}

# Default Role-Based Access Control (RBAC) credentials
RBAC_USERS = {
    "admin": {"password": "admin", "role": "admin"},          # Full system access
    "security": {"password": "security", "role": "security"}, # Access to watch mode and security logs
    "viewer": {"password": "viewer", "role": "viewer"},       # Read-only dashboard access
}