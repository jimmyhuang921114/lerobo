"""Set the SO-101 table camera's lens mode at a segment boundary."""
import fcntl
import struct


def set_table_focus(device, *, autofocus, desktop_position):
    with open(device, "rb+", buffering=0) as camera:
        # Linux V4L2_CID_FOCUS_AUTO and V4L2_CID_FOCUS_ABSOLUTE.
        controls = [(0x009a090c, int(autofocus))]
        if not autofocus:
            controls.append((0x009a090a, desktop_position))
        for control, value in controls:
            fcntl.ioctl(camera, 0xc008561c, struct.pack("Ii", control, value))


class RegionFocus:
    """Focus on a fixed reading zone; one measurement per settled lens position."""

    def __init__(self, region, set_position, desktop_position=0):
        x, y, w, h = region
        if not (0 <= x < x+w <= 1 and 0 <= y < y+h <= 1):
            raise ValueError("對焦框須位於影像範圍內")
        self.region = region
        self.set_position = set_position
        self.position = desktop_position
        self.candidates = []
        self.samples = []
        self.baseline = None
        self.ready = 0
        self.low_count = 0

    def move(self, position, now):
        self.set_position(position)
        self.position = position
        self.ready = now + 0.22

    def update(self, frame, now):
        import cv2
        import numpy as np
        if now < self.ready:
            return
        h, w = frame.shape[:2]
        x, y, rw, rh = self.region
        patch = frame[int(y*h):int((y+rh)*h), int(x*w):int((x+rw)*w)]
        if min(patch.shape[:2]) < 8:
            return
        gray = cv2.cvtColor(patch, cv2.COLOR_RGB2GRAY)
        score = float(cv2.Laplacian(gray, cv2.CV_32F).var())
        if self.baseline is not None:
            self.low_count = self.low_count + 1 if score < self.baseline * 0.55 else 0
            self.ready = now + 0.15
            if self.low_count < 4:
                return
            self.baseline = None
            self.low_count = 0
        if not self.samples and not self.candidates:
            if np.ptp(gray) < 6:
                self.ready = now + 0.15
                return
            self.candidates = [p for p in (0, 50, 100, 150, 200, 250) if p != self.position]
        self.samples.append((score, self.position))
        if self.candidates:
            self.move(self.candidates.pop(0), now)
            return
        best_score, best_position = max(self.samples, key=lambda pair: pair[0])
        self.samples.clear()
        self.baseline = best_score
        self.move(best_position, now)
