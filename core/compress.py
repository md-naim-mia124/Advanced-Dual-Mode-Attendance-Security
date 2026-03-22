# core/compress.py

from io import BytesIO
from PIL import Image

def compress_jpeg_to_kb(image_bytes: bytes, max_kb: int = 300) -> bytes:
    """
    Compresses an image to ensure its file size is under the specified max_kb.
    It uses a binary search approach on the JPEG quality parameter (10 to 95) 
    to quickly find the highest quality image that fits within the size limit.
    """
    try: 
        im = Image.open(BytesIO(image_bytes)).convert("RGB")
    except Exception: 
        return image_bytes
        
    low, high = 10, 95; best = None
    
    # Binary search for optimal compression quality
    while low <= high:
        q = (low + high) // 2; out = BytesIO()
        im.save(out, format="JPEG", quality=q, optimize=True)
        
        # If the size is within limits, save it as 'best' and try higher quality
        if out.tell() / 1024 <= max_kb: 
            best = out.getvalue()
            low = q + 1
        # If the size exceeds limits, reduce the quality
        else: 
            high = q - 1
            
    return best if best is not None else image_bytes
