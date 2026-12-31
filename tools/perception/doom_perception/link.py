"""The frame and key datagrams used between the Teensy and the ground (FrameStreamer, DoomFrameReader and DoomKeyBridge)."""

import socket
import struct

import numpy as np

CHUNK = struct.Struct(">4sIHHIHBB")  # magic, sequence, width, height, offset, length, kind, flags
WHOLE = struct.Struct("<4sIHH")  # magic, sequence, width, height
KEY = struct.Struct(">4sBB")  # magic, pressed, key code
PIXELS, PALETTE, LAST = 0, 1, 1
MAX_DATAGRAM = 1472
LATE = 30  # a chunk fewer than this many frames old is late; an older one means the sender restarted


def address(text):
    host, port = text.rsplit(":", 1)
    return host, int(port)


def chunks(seq, frame, pal=None):
    """Split a palette-index frame, and optionally its palette, the way FrameStreamer does."""
    parts = [(PIXELS, np.ascontiguousarray(frame).tobytes())]
    if pal is not None:
        parts.insert(0, (PALETTE, np.asarray(pal, np.uint8).tobytes()))
    room = MAX_DATAGRAM - CHUNK.size
    for kind, data in parts:
        for at in range(0, len(data), room):
            piece = data[at : at + room]
            last = LAST if at + room >= len(data) else 0
            yield CHUNK.pack(b"DSF1", seq, frame.shape[1], frame.shape[0], at, len(piece), kind, last) + piece


class FrameInput:
    """Receives frames either straight from the Teensy (DSF1 chunks) or forwarded whole by DoomFrameReader (DFRM)."""

    def __init__(self, bind, copy_to=None):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 << 20)
        self.sock.bind(address(bind))
        self.copy_to = address(copy_to) if copy_to else None
        self.seq, self.data, self.got = None, None, set()

    def _receive(self):
        d = self.sock.recv(65535)
        if self.copy_to:
            self.sock.sendto(d, self.copy_to)
        return self._take(d)

    def _take(self, d):
        if d[:4] == b"DFRM" and len(d) >= WHOLE.size:
            _, seq, w, h = WHOLE.unpack_from(d)
            if (w, h) == (320, 200) and len(d) == WHOLE.size + w * h:
                return seq, np.frombuffer(d, np.uint8, offset=WHOLE.size).reshape(h, w)
        elif d[:4] == b"DSF1" and len(d) > CHUNK.size:
            _, seq, w, h, at, n, kind, _ = CHUNK.unpack_from(d)
            if kind != PIXELS or (w, h) != (320, 200) or n != len(d) - CHUNK.size or at + n > w * h:
                return None
            if self.seq is not None and 0 < self.seq - seq < LATE:
                return None
            if seq != self.seq:
                self.seq, self.data, self.got = seq, np.zeros(w * h, np.uint8), set()
            if at in self.got:
                return None
            self.data[at : at + n] = np.frombuffer(d, np.uint8, offset=CHUNK.size)
            self.got.add(at)
            self.missing = (self.missing if len(self.got) > 1 else w * h) - n
            if self.missing == 0:
                return seq, self.data.reshape(h, w)
        return None

    def newest(self, timeout):
        """Wait for a frame, then skip to the newest one already received. None on timeout."""
        found = None
        self.sock.settimeout(timeout)
        try:
            while found is None:
                found = self._receive()
            self.sock.setblocking(False)
            while True:
                found = self._receive() or found
        except (TimeoutError, BlockingIOError):
            return found
