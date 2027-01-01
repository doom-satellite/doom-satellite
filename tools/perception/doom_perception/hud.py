"""Read health, armor and ammo from the status bar by matching the WAD's own digit pictures."""

import struct

import numpy as np

from .env import wad_lumps

# Right edge and top of each big-digit field in the 320x200 frame (st_stuff.c).
FIELDS = {"ammo": (44, 171), "health": (90, 171), "armor": (221, 171)}


def _patch(data):
    """The picture, and how far left of its position it is drawn."""
    w, h, offset, _ = struct.unpack_from("<4h", data)
    out = np.full((h, w), -1, np.int16)
    for x, pos in enumerate(struct.unpack_from(f"<{w}i", data, 8)):
        while data[pos] != 255:
            top, n = data[pos], data[pos + 1]
            out[top : top + n, x] = np.frombuffer(data, np.uint8, n, pos + 3)
            pos += n + 4
    return out, offset


class Hud:
    def __init__(self, wad):
        lumps = {n: d for n, d in wad_lumps(wad) if n.startswith("STTNUM") or n == "TITLEPIC"}
        self.title = _patch(lumps["TITLEPIC"])[0] if "TITLEPIC" in lumps else -1
        self.digits = [_patch(lumps[f"STTNUM{i}"]) for i in range(10)]
        self.width = self.digits[0][0].shape[1]

    def read(self, frame):
        """Return {field: number or None} for a full 200-line palette-index frame."""
        out = {}
        for name, (right, top) in FIELDS.items():
            value, place, x = 0, 1, right
            for _ in range(3):
                x -= self.width
                digit = next((i for i, d in enumerate(self.digits) if self._match(frame, d, x, top)), None)
                if digit is None:
                    break
                value, place = value + digit * place, place * 10
            out[name] = value if place > 1 else None
        return out

    def _match(self, frame, digit, x, y):
        digit, offset = digit
        h, w = digit.shape
        x -= offset  # the 1 is narrower than the others
        area, on = frame[y : y + h, x : x + w], digit >= 0
        return (area[on] == digit[on]).mean() > 0.97
