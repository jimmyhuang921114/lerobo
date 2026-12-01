"""Control the table-camera lens and search for focus within an image region."""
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
        self.stage = "local"
        self.search_center = desktop_position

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
            self.low_count = self.low_count + 1 if (score < self.baseline * 0.65 or score > self.baseline * 1.8) else 0
            self.ready = now + 0.15
            if self.low_count < 4:
                return
            self.baseline = None
            self.low_count = 0
        if not self.samples and not self.candidates:
            if np.ptp(gray) < 6:
                self.ready = now + 0.15
                return
            self.stage = "local"
            self.search_center = self.position
            self.candidates = sorted({max(0, self.position - 10), min(250, self.position + 10)} - {self.position})
        self.samples.append((score, self.position))
        if self.candidates:
            self.move(self.candidates.pop(0), now)
            return
        best_score, best_position = max(self.samples, key=lambda pair: pair[0])
        candidates = []
        if self.stage == "local" and best_position != self.search_center:
            # A slope out of the local window indicates a larger distance change.
            self.stage = "coarse"
            candidates = list(range(0, 251, 50))
        elif self.stage == "coarse":
            self.stage = "fine"
            candidates = list(range(max(0, best_position - 20), min(250, best_position + 20) + 1, 10))
        elif self.stage in ("local", "fine"):
            self.stage = "final"
            candidates = [max(0, best_position - 5), min(250, best_position + 5)]
        candidates = sorted(set(candidates) - {best_position})
        if candidates:
            self.samples = [(best_score, best_position)]
            self.candidates = candidates
            self.move(self.candidates.pop(0), now)
            return
        self.samples.clear()
        self.stage = "local"
        self.baseline = best_score
        self.move(best_position, now)
