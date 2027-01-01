"""A Linux stand-in for the Teensy: streams the engine's frames over UDP and takes key datagrams, in real time."""

import argparse
import json
import socket
import time

from .env import DoomEnv, palette
from .link import KEY, address, chunks

AFTER = 150  # frames still sent once the level is over, for the player to see that it is


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--wad", required=True)
    p.add_argument("--map", type=int, default=1)
    p.add_argument("--skill", type=int, default=3)
    p.add_argument("--frames-to", default="127.0.0.1:50600")
    p.add_argument("--keys-on", default="127.0.0.1:50602")
    p.add_argument("--demo", action="store_true", help="start in the demo loop, as the Teensy does, and wait for a new game")
    p.add_argument("--levels", type=int, default=1, help="go on until this many levels are finished")
    p.add_argument("--seconds", type=float, default=300)
    a = p.parse_args()
    env, pal, to = DoomEnv(a.wad, 0 if a.demo else 1, a.map, a.skill), palette(a.wad), address(a.frames_to)
    keys = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    keys.bind(address(a.keys_on))
    keys.setblocking(False)
    out = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    for _ in range(50):
        env.step(labels=False)
    due, result, begun, left = time.monotonic(), dict(result="time"), not a.demo, AFTER
    finished, was_in = 0, True
    for seq in range(int(a.seconds * 30)):
        try:
            while True:
                d = keys.recv(64)
                if len(d) < KEY.size:
                    continue
                magic, pressed, code = KEY.unpack_from(d)
                if magic == b"DKEY" and code != ord("y"):
                    env.press(pressed, code)
        except BlockingIOError:
            pass
        s = env.step(labels=False)
        begun = begun or bool(s.playing)
        finished += begun and was_in and not s.in_level
        was_in = bool(s.in_level)
        if left < AFTER or begun and (s.dead or finished >= a.levels):
            if left == AFTER:
                result = dict(result="dead" if s.dead else "exit", seconds=round(seq / 30, 1))
            left -= 1
            if left == 0:
                break
        for d in chunks(seq, env.pixels, pal):
            out.sendto(d, to)
        due += 1 / 30
        time.sleep(max(0, due - time.monotonic()))
    print(json.dumps(dict(result, finished=finished, map=s.map)))


if __name__ == "__main__":
    main()
