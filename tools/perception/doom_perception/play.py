"""Play the streamed game: frames in over UDP, keys out over UDP. Works the same against the stand-in and the Teensy."""

import argparse
import json
import socket
import time

import numpy as np
import torch

from .env import ENTER, ESCAPE, WEIGHTS, key_events, palette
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


def new_game(keys, frames):
    """New Game, first episode, normal skill: the choices each menu starts on. Then wait for the level to appear."""
    for key in (ESCAPE, ENTER, ENTER, ENTER):
        for held, seconds in (((key,), 0.15), ((), 0.5)):
            keys.hold(held)
            wait(frames, seconds)
    wait(frames, 3)


def wait(frames, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        frames.newest(0.05)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--wad", required=True)
    p.add_argument("--weights", default=WEIGHTS, help="trained network (default: the included one)")
    p.add_argument("--device", default="cpu")
    p.add_argument("--threads", type=int, default=4, help="CPU threads for the network; one per core makes some frames take 0.4 s")
    p.add_argument("--frames-on", default="127.0.0.1:50600", help="where DoomFrameReader forwards frames; 0.0.0.0:50601 takes them straight from the Teensy")
    p.add_argument("--keys-to", default="127.0.0.1:50602")
    p.add_argument("--copy-to", help="also forward every frame to this host:port, for doom-satellite-view")
    p.add_argument("--new-game", action="store_true", help="first start E1M1 at normal skill through the menus")
    p.add_argument("--watch-only", action="store_true", help="never send a key")
    p.add_argument("--give-up", type=float, default=30, help="stop after this many seconds without a frame")
    p.add_argument("--log", help="write one JSON line per frame: what was seen, and the ms spent on seeing, positioning and piloting")
    a = p.parse_args()
    torch.set_num_threads(a.threads)
    see, hud, pal = Perceiver(a.weights, palette(a.wad), a.device), Hud(a.wad), palette(a.wad)
    frames, keys = FrameInput(a.frames_on, a.copy_to), Keys(a.keys_to, not a.watch_only)
    where = pilot = None
    log = open(a.log, "w") if a.log else None
    spent, last, skipped, over, result = [], None, 0, 0, "stopped"
    begun = heard = time.monotonic()
    try:
        if a.new_game:
            if frames.newest(a.give_up) is None:
                raise SystemExit(f"no frames on {a.frames_on}")
            new_game(keys, frames)
            begun = heard = time.monotonic()
        while True:
            got = frames.newest(0.5)
            t = time.monotonic()
            if got is None:  # no picture for half a second: let go of everything
                keys.hold(())
                if where is not None:
                    where.released()
                if t - heard > a.give_up:
                    result = "no frames"
                    break
                continue
            seq, frame = got
            heard = t
            skipped += seq - last - 1 if last is not None else 0
            facts, numbers = see(frame), hud.read(frame)
            seen = time.monotonic()
            if where is None:
                where, pilot = Localizer(START, pal), Pilot(START)
            pose = where.update(frame, facts, frames=1 if last is None else max(1, seq - last))
            placed = time.monotonic()
            want = pilot.step(pose, facts, numbers) if numbers["health"] else set()
            where.sent(want)
            keys.hold(want)
            over = 0 if numbers["health"] else over + 1
            last = seq
            done = time.monotonic()
            spent.append(done - t)
            if over > 60:  # dead, or the status bar is gone because the level is finished
                result = "died" if numbers["health"] == 0 else "level finished"
                break
            if log:
                log.write(json.dumps(dict(seq=seq, pose=[round(float(v), 2) for v in pose], hud=numbers, goal=pilot.goal_kind,
                                          ms=[round(1000 * v, 1) for v in (seen - t, placed - seen, done - placed)],
                                          objects=[{k: round(float(v), 2) for k, v in o.items()} for o in facts["objects"]])) + "\n")  # fmt: skip
    except KeyboardInterrupt:
        pass
    finally:
        keys.hold(())
    if not spent:
        raise SystemExit(f"no frames on {a.frames_on}")
    ms = np.array(spent) * 1000
    print(json.dumps(dict(result=result, seconds=round(heard - begun, 1), frames=len(ms), skipped=skipped, ms_median=round(float(np.median(ms)), 1), ms_p95=round(float(np.percentile(ms, 95)), 1))))


if __name__ == "__main__":
    main()
