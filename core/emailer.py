# core/emailer.py

import os
import smtplib
import mimetypes
from email.message import EmailMessage
from email.utils import formataddr
from datetime import datetime

# Implements an in-memory cooldown tracking system to prevent email spamming for repeated events.
_COOLDOWN = {}
def _key(label, kind): return f"{label}:{kind}"

async def send_email(subject, body, to_emails, attachments=None, cc=None):
    """
    Asynchronously transmits an email with optional attachments using standard smtplib.
    Designed to operate safely within background scheduler threads.
    """
    
    # 1. Load SMTP credentials from environment variables
    smtp_server = os.getenv("SMTP_SERVER", "smtp.gmail.com")
    smtp_port = int(os.getenv("SMTP_PORT", "587"))
    sender_email = os.getenv("SMTP_EMAIL", "") or os.getenv("SENDER_EMAIL", "")
    sender_password = os.getenv("SMTP_PASSWORD", "") or os.getenv("SENDER_PASSWORD", "")

    if not sender_email or not sender_password:
        print("Error: SMTP Email Configuration Missing in .env file.")
        return False

    # 2. Construct Email Message Object
    msg = EmailMessage()
    msg['Subject'] = subject
    msg['From'] = formataddr(("System Admin", sender_email))
    
    # Format primary recipients
    if isinstance(to_emails, list):
        msg['To'] = ", ".join(to_emails)
    else:
        msg['To'] = to_emails
        
    # Format CC recipients if provided
    if cc:
        if isinstance(cc, list): msg['Cc'] = ", ".join(cc)
        else: msg['Cc'] = cc

    # Set email body (HTML preferred with text fallback)
    msg.set_content("Please enable HTML to view this content.")
    msg.add_alternative(body, subtype='html')

    # 3. Process and Append Attachments
    if attachments:
        for item in attachments:
            try:
                # Validate expected structure: (filename, content_bytes, mime_type)
                if len(item) < 2: continue
                
                fname = item[0]
                content = item[1]
                mime_type = item[2] if len(item) > 2 else None

                if not content:
                    print(f"Warning: Skipping empty attachment payload for {fname}")
                    continue

                # Auto-detect MIME type if explicit type is missing or malformed
                maintype, subtype = None, None
                
                if mime_type and '/' in mime_type:
                    maintype, subtype = mime_type.split('/', 1)
                else:
                    ctype, encoding = mimetypes.guess_type(fname)
                    # Fallback to generic binary stream if type cannot be guessed
                    if ctype is None or encoding is not None:
                        ctype = 'application/octet-stream'
                    maintype, subtype = ctype.split('/', 1)

                msg.add_attachment(
                    content,
                    maintype=maintype,
                    subtype=subtype,
                    filename=fname
                )
            except Exception as e:
                print(f"Warning: Failed to process attachment {item[0]}. Exception: {e}")

    # 4. Dispatch Email via SMTP
    try:
        with smtplib.SMTP(smtp_server, smtp_port) as server:
            server.starttls()  # Upgrade connection to secure TLS
            server.login(sender_email, sender_password)
            server.send_message(msg)
            
        print(f"Success: Email dispatched to {to_emails}")
        return True

    except Exception as e:
        print(f"SMTP Dispatch Error: {e}")
        return False

def cooled_down(label, kind, minutes: int) -> bool:
    """
    Validates if the designated cooldown period has elapsed since the last alert 
    was triggered for a specific label and event category.
    """
    now = datetime.utcnow()
    k = _key(label or "anon", kind)
    ts = _COOLDOWN.get(k)
    
    if ts and (now - ts).total_seconds() < minutes * 60:
        return False
        
    _COOLDOWN[k] = now
    return True