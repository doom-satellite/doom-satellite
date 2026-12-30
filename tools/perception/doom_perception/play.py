"""Play the streamed game: frames in over UDP, keys out over UDP. Works the same against the stand-in and the Teensy."""

import argparse
import json
import socket
import time

import numpy as np

from .env import key_events, palette
from .hud import Hud
from .link import KEY, FrameInput, address
from .localize import Localizer
from .net import Perceiver
from .pilot import Pilot

START = (0.0, 0.0, np.pi / 2)  # the map's own origin; levels start the player facing along an axis


class Keys:
    def __init__(self, to, armed):
        self.sock, self.to, self.armed, self.down = socket.socket(socket.AF_INET, socket.SOCK_DGRAM), address(to), armed, set()

    def hold(self, keys):
        if self.armed:
            for pressed, k in key_events(self.down, keys):
                self.sock.sendto(KEY.pack(b"DKEY", pressed, k), self.to)
        self.down = set(keys)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--wad", required=True)
    p.add_argument("--weights", required=True)
    p.add_argument("--device", default="cpu")
    p.add_argument("--frames-on", default="0.0.0.0:50601")
    p.add_argument("--keys-to", default="127.0.0.1:50602")
    p.add_argument("--watch-only", action="store_true", help="never send a key")
    p.add_argument("--give-up", type=float, default=30, help="stop after this many seconds without a frame")
    p.add_argument("--log", help="write one JSON line of facts per frame")
    a = p.parse_args()
    see, hud, pal = Perceiver(a.weights, palette(a.wad), a.device), Hud(a.wad), palette(a.wad)
    frames, keys = FrameInput(a.frames_on), Keys(a.keys_to, not a.watch_only)
    where = pilot = None
    log = open(a.log, "w") if a.log else None
    spent, last, skipped = [], None, 0
    try:
        while True:
            got = frames.newest(0.5)
            t = time.monotonic()
            if got is None:  # no picture for half a second: let go of everything
                keys.hold(())
                if where is not None:
                    where.released()
                    if t - heard > a.give_up:
                        break
                continue
            seq, frame = got
            heard = t
            skipped += seq - last - 1 if last is not None else 0
            facts, numbers = see(frame), hud.read(frame)
            if where is None:
                where, pilot = Localizer(START, pal), Pilot(START)
            pose = where.update(frame, facts, frames=1 if last is None else max(1, seq - last))
            want = pilot.step(pose, facts, numbers) if numbers["health"] else set()
            where.sent(want)
            keys.hold(want)
            last = seq
            spent.append(time.monotonic() - t)
            if log:
                log.write(json.dumps(dict(seq=seq, pose=[round(float(v), 2) for v in pose], hud=numbers, goal=pilot.goal_kind,
                                          objects=[{k: round(float(v), 2) for k, v in o.items()} for o in facts["objects"]])) + "\n")  # fmt: skip
    finally:
        keys.hold(())
    ms = np.array(spent) * 1000
    print(json.dumps(dict(frames=len(ms), skipped=skipped, ms_median=round(float(np.median(ms)), 1), ms_p95=round(float(np.percentile(ms, 95)), 1))))


if __name__ == "__main__":
    main()
