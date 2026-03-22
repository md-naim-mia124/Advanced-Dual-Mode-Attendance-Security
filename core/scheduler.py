# core/scheduler.py

from apscheduler.schedulers.background import BackgroundScheduler
from datetime import datetime
import asyncio

from core.indexer import INDEX
from core.health import get_health
from core.emailer import send_email 
from services.analytics import daily_counters, generate_daily_digest_blobs
from core.retention import purge_older_than
from config.settings import DEFAULT_CONFIG, PHOTOS_DIR

SCHED = None
LAST = {"reindex": "never", "purge": "never", "digest": "never"}

def nightly_reindex():
    """Forces an operational rebuild of the FAISS face embeddings index during downtime."""
    INDEX.rebuild()
    LAST["reindex"] = datetime.now().isoformat()

def nightly_purge():
    """Evaluates and enforces data retention policies by permanently discarding legacy snapshots."""
    v = DEFAULT_CONFIG["retention"]["verify_days"]
    s = DEFAULT_CONFIG["retention"]["security_days"]
    purge_older_than(PHOTOS_DIR / "verify_shots", v)
    purge_older_than(PHOTOS_DIR / "suspicious", s)
    LAST["purge"] = datetime.now().isoformat()

def nightly_digest():
    """
    Constructs the end-of-day statistical dashboard email. 
    Compiles system metrics, formats the payload as HTML, attaches data logs as Excel spreadsheets, 
    and dispatches everything to registered system administrators.
    """
    print("Initiating Nightly Digest Generation Sequence...")
    try:
        day_iso = datetime.now().strftime("%Y-%m-%d")
        stats = daily_counters(day_iso)
        h = get_health()
        
        # 1. Prepare analytical report attachments 
        # Format adheres to list of tuples: [(filename, content_bytes, mime_type), ...]
        attachments = generate_daily_digest_blobs(day_iso)
        
        # 2. Compile HTML payload combining analytics and telemetry
        body = f"""
        <html>
        <body>
        <h2>Daily Attendance & Security Digest</h2>
        <p><b>Date:</b> {day_iso}</p>
        
        <h3>Attendance Summary:</h3>
        <ul>
            <li>Total Entries: <b>{stats.get('total_entries', 0)}</b></li>
            <li>On Time: {stats.get('on_time', 0)}</li>
            <li>Late: {stats.get('late', 0)}</li>
            <li>Absent: {stats.get('total_absent_days', 0)}</li>
        </ul>
        
        <h3>Security Alerts:</h3>
        <ul>
            <li>Unknown Persons Detected: <b style="color:red;">{stats.get('unknowns', 0)}</b></li>
            <li>Suspicious Activities: <b style="color:orange;">{stats.get('suspicious', 0)}</b></li>
        </ul>
        
        <h3>System Health:</h3>
        <ul>
            <li>CPU Usage: {h["cpu"]}%</li>
            <li>Free Disk: {h["disk_gb_free"]} GB</li>
            <li>Camera Status: {h["camera"]}</li>
        </ul>
        
        <p><i>Detailed Excel reports with snapshot references are attached below.</i></p>
        </body>
        </html>
        """
        
        # 3. Retrieve distribution list
        recipients = DEFAULT_CONFIG["alerts"].get("recipients", ["admin@office.local"])
        
        # 4. Dispatch Email Thread asynchronously
        asyncio.run(send_email(
            subject=f"Daily Digest Report - {day_iso}",
            body=body,
            to_emails=recipients,
            attachments=attachments 
        ))
        
        LAST["digest"] = datetime.now().isoformat()
        print(f"Success: Nightly digest published for {day_iso} with {len(attachments)} attached reports.")
        return True
    except Exception as e:
        print(f"Failure in nightly_digest routine: {e}")
        return False


# --- Operational Service Control API ---

def start_scheduler():
    """
    Instantiates and activates the APScheduler instance.
    Configured to bootstrap precisely once per system runtime instance.
    """
    global SCHED
    if SCHED and SCHED.running:
        return 
    
    # Load administrative preferences for operational timing
    digest_time = DEFAULT_CONFIG["alerts"].get("daily_digest_time", "19:00")
    try:
        dh, dm = map(int, digest_time.split(":"))
    except Exception:
        dh, dm = 19, 0

    SCHED = BackgroundScheduler()
    SCHED.add_job(nightly_reindex, "cron", hour=2, minute=0)
    SCHED.add_job(nightly_purge,   "cron", hour=2, minute=15)
    SCHED.add_job(nightly_digest,  "cron", hour=dh, minute=dm, id='daily_digest')
    
    SCHED.start()
    print(f"Background Scheduler Activated. Scheduled digest sequence initialized for {dh:02d}:{dm:02d}.")

def update_digest_schedule(new_time_str):
    """
    Exposed API intended for Settings UI integration.
    Allows administrators to dynamically reschedule the generation timeline without system restart.
    """
    global SCHED
    if not SCHED or not SCHED.running:
        print("Warning: Scheduler is inactive. Bootstrapping sequence initialized.")
        start_scheduler()
    
    try:
        dh, dm = map(int, new_time_str.split(":"))
        SCHED.reschedule_job('daily_digest', trigger='cron', hour=dh, minute=dm)
        print(f"Success: Digest schedule synchronized to {new_time_str}")
        return True
    except Exception as e:
        print(f"Failure while rescheduling chron job: {e}")
        return False







