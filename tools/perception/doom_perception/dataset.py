"""Collect labelled frames by dropping the player at random spots and letting the game run for a moment."""

import argparse
import multiprocessing as mp
import pathlib

import numpy as np

from . import env as E
from .labels import RECORD, record

MOVES = [(), (), (E.UP,), (E.UP, E.SHIFT), (E.DOWN,), (E.LEFT,), (E.RIGHT,), (E.UP, E.LEFT), (E.UP, E.RIGHT), (E.STRAFE_L,), (E.STRAFE_R,)]


def collect(job):
    wad, out, maps, frames, seed = job
    rng = np.random.default_rng(seed)
    env = E.DoomEnv(wad, 1, int(maps[0]), 4)
    data = np.lib.format.open_memmap(out, "w+", RECORD, (frames,))
    n = 0
    while n < frames:
        env.hold(())
        env.new_game(int(rng.choice(maps)), int(rng.integers(1, 5)))
        for _ in range(45):  # past the screen wipe and weapon raise
            state = env.step(labels=False)
        box, corners = env.bounds(), env.vertices()
        for _ in range(200):
            if rng.random() < 0.75:  # favour detailed areas over large empty yards
                x, y = corners[rng.integers(len(corners))] + rng.normal(0, 120, 2)
            else:
                x, y = rng.uniform(box[0], box[2]), rng.uniform(box[1], box[3])
            if not env.teleport(x, y, rng.uniform(0, 2 * np.pi)):
                continue
            env.set_player(int(rng.integers(20, 200)), int(rng.integers(0, 200)), int(rng.choice([1, 1, 1, 2, 2, 3])))
            for _ in range(2):
                keys = set(MOVES[rng.integers(len(MOVES))])
                keys |= {E.FIRE} if rng.random() < 0.25 else set()
                keys |= {E.USE} if rng.random() < 0.3 else set()
                env.hold(keys)
                for _ in range(int(rng.integers(2, 14))):
                    env.step(labels=False)
                state = env.step()
                if state.dead or not state.in_level or state.menu:
                    break
                data[n] = record(env, state)
                n += 1
                if n == frames:
                    return out
            if state.dead or not state.in_level:
                break
    return out


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--wad", required=True)
    p.add_argument("--out", type=pathlib.Path, required=True, help="output directory")
    p.add_argument("--maps", type=int, nargs="+", default=[2, 3, 4, 5, 6, 7, 8, 9])
    p.add_argument("--frames", type=int, default=120000)
    p.add_argument("--shards", type=int, default=8)
    p.add_argument("--seed", type=int, default=0)
    a = p.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    jobs = [(a.wad, a.out / f"shard{i:02d}.npy", a.maps, a.frames // a.shards, a.seed * 1000 + i) for i in range(a.shards)]
    with mp.get_context("spawn").Pool(a.shards, maxtasksperchild=1) as pool:
        for f in pool.imap_unordered(collect, jobs):
            print("wrote", f)


if __name__ == "__main__":
    main()
