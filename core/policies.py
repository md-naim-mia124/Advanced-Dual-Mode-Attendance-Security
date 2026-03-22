# core/policies.py

from datetime import datetime, time

def on_time_status(now: datetime, start: str) -> str:
    """
    Evaluates attendance punctuality. Determines if the current time evaluates 
    to Early, On-Time, or Late relative to the standard organizational start time.
    """
    try:
        s_time = datetime.strptime(start, "%H:%M").time()
    except ValueError:
        s_time = time(9, 0) 
        
    t = now.time()
    
    if t < s_time: 
        return "early"
    if t == s_time: 
        return "on-time" 
        
    return "late"