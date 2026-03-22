import os, time, shutil
def purge_older_than(folder, days):
    if not os.path.isdir(folder): return 0
    now=time.time(); cutoff=now - days*86400; cnt=0
    for root,dirs,files in os.walk(folder):
        for f in files:
            p=os.path.join(root,f)
            try:
                if os.path.getmtime(p) < cutoff:
                    os.remove(p); cnt+=1
            except Exception: pass
    return cnt
