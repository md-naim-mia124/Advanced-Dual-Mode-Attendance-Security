# core/qr.py

import time
from typing import Optional, Tuple
import cv2
import numpy as np

try:
    from pyzbar.pyzbar import decode as _zb_decode
    _HAS_PYZBAR = True
except Exception:
    _HAS_PYZBAR = False

class QRScanner:
    """
    Provides a resilient QR detection mechanism combining OpenCV and PyZbar.
    Incorporates streak accumulation to confirm reading validity and a temporal 
    cooldown to prevent duplicate rapid-fire event generation.
    """
    def __init__(self, require_same_frames: int = 3, cooldown_sec: float = 2.0):
        self.detector = cv2.QRCodeDetector()
        self.require_same = max(1, int(require_same_frames))
        self.cooldown = float(cooldown_sec)
        self._last_payload = None
        self._last_emit_ts = 0.0
        self._streak_payload = None
        self._streak_count = 0

    def _within_cooldown(self, payload: str) -> bool:
        """Verifies if the newly read payload breaches the allowed timing restrictions."""
        return bool(payload and self._last_payload == payload and (time.time() - self._last_emit_ts) < self.cooldown)

    def _commit_emit(self, payload: str) -> str:
        """Commits the verified payload to state and resets tracking metrics."""
        self._last_payload = payload
        self._last_emit_ts = time.time()
        self._streak_payload = None
        self._streak_count = 0
        return payload

    def _accumulate_streak(self, payload: Optional[str]) -> Optional[str]:
        """Ensures temporal stability by requiring identical reads across multiple consecutive frames."""
        if not payload:
            self._streak_payload = None
            self._streak_count = 0
            return None
            
        if self._streak_payload != payload:
            self._streak_payload = payload
            self._streak_count = 1
            return None
            
        self._streak_count += 1
        if self._streak_count >= self.require_same:
            return payload
            
        return None

    def _scan_opencv(self, frame_rgb: np.ndarray, roi: Optional[Tuple[int,int,int,int]] = None) -> Optional[str]:
        """Primary scanning layer utilizing OpenCV natively."""
        try:
            if roi:
                x1, y1, x2, y2 = roi
                frame_rgb = frame_rgb[y1:y2, x1:x2]
            bgr = cv2.cvtColor(frame_rgb, cv2.COLOR_RGB2BGR)
            data, points, _ = self.detector.detectAndDecode(bgr)
            if points is not None and data:
                return data.strip()
        except Exception:
            pass
        return None

    def _scan_pyzbar(self, frame_rgb: np.ndarray, roi: Optional[Tuple[int,int,int,int]] = None) -> Optional[str]:
        """Secondary scanning layer utilizing PyZbar for challenging lighting environments."""
        if not _HAS_PYZBAR:
            return None
        try:
            if roi:
                x1, y1, x2, y2 = roi
                frame_rgb = frame_rgb[y1:y2, x1:x2]
            gray = cv2.cvtColor(frame_rgb, cv2.COLOR_RGB2GRAY)
            decoded = _zb_decode(gray)
            if not decoded:
                return None
            payloads = [obj.data.decode("utf-8", errors="ignore").strip() for obj in decoded if obj.data]
            payloads = [p for p in payloads if p]
            if not payloads:
                return None
            return max(payloads, key=len)
        except Exception:
            return None

    def scan(self, frame_rgb: np.ndarray, roi: Optional[Tuple[int,int,int,int]] = None) -> Optional[str]:
        """Executes the dual-layered scanning process and implements validation checks."""
        if frame_rgb is None or not hasattr(frame_rgb, "shape"):
            return None
            
        payload = self._scan_opencv(frame_rgb, roi=roi) or self._scan_pyzbar(frame_rgb, roi=roi)
        stable = self._accumulate_streak(payload)
        
        if not stable or self._within_cooldown(stable):
            return None
            
        return self._commit_emit(stable)


_SCANNER = QRScanner(require_same_frames=3, cooldown_sec=2.0)

def scan_qr_from_frame(frame_rgb, roi=None) -> Optional[str]:
    """Exposed method to initiate scan sequence and return the validated raw payload."""
    return _SCANNER.scan(frame_rgb, roi=roi)

