import psutil, shutil
from core.camera_loop import HEALTH
def get_health():
    cpu = psutil.cpu_percent(interval=0.2)
    disk = shutil.disk_usage("/")
    return {"cpu": cpu, "disk_gb_free": round(disk.free/1e9,1), "camera": HEALTH.status or "Idle", "fps": round(HEALTH.fps,1)}
