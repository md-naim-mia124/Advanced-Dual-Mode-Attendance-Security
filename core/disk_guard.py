import shutil

def disk_ok(min_gb_free=5):
    d=shutil.disk_usage('/'); free=d.free/1e9; return free>=min_gb_free, round(free,1)
