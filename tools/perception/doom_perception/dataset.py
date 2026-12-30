"""Collect labelled frames by dropping the player at random spots and letting the game run for a moment."""

import argparse
import multiprocessing as mp
import pathlib

import numpy as np

from . import env as E
from .labels import RECORD, record

MOVES = [(), (), (E.UP,), (E.UP, E.SHIFT), (E.DOWN,), (E.LEFT,), (E.RIGHT,), (E.UP, E.LEFT), (E.UP, E.RIGHT), (E.STRAFE_L,), (E.STRAFE_R,)]


def collect(job):
    wad, out, maps, frames, seed, shuffle, foreign, facing = job
    rng = np.random.default_rng(seed)
    env = E.DoomEnv(wad, maps[0] // 10, maps[0] % 10, 4)
    data = np.lib.format.open_memmap(out, "w+", RECORD, (frames,))
    n = 0
    while n < frames:
        env.hold(())
        level = int(rng.choice(maps))
        env.new_game(level % 10, int(rng.integers(1, 5)), level // 10)
        env.shuffle_textures(int(rng.integers(1, 2**31)) if shuffle else 0)
        for _ in range(45):  # past the screen wipe and weapon raise
            state = env.step(labels=False)
        box, corners, fixtures = env.bounds(), env.vertices(), env.fixtures()
        kinds = np.unique(fixtures[:, 0])
        for _ in range(200):
            angle = rng.uniform(0, 2 * np.pi)
            if facing and len(fixtures):  # each kind equally often, from touching distance to across a room
                same = fixtures[fixtures[:, 0] == rng.choice(kinds)]
                _, fx, fy, nx, ny = same[rng.integers(len(same))]
                out_, along = np.exp(rng.uniform(np.log(24), np.log(600))), rng.normal(0, 0.4)
                x, y = fx + out_ * (nx - along * ny), fy + out_ * (ny + along * nx)
                angle = np.arctan2(fy - y, fx - x) + rng.normal(0, 0.35)
            elif rng.random() < 0.75:  # favour detailed areas over large empty yards
                x, y = corners[rng.integers(len(corners))] + rng.normal(0, 120, 2)
            else:
                x, y = rng.uniform(box[0], box[2]), rng.uniform(box[1], box[3])
            if not env.teleport(x, y, angle % (2 * np.pi)):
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
                data[n]["real_look"], data[n]["real_things"] = not (shuffle or foreign), not foreign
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
    p.add_argument("--maps", type=int, nargs="+", default=[12, 13, 14, 15, 16, 17, 18, 19], help="episode and map, such as 12 for E1M2")
    p.add_argument("--frames", type=int, default=120000)
    p.add_argument("--shards", type=int, default=8)
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--jobs", type=int, default=8)
    p.add_argument("--shuffle", action="store_true", help="random wall and floor textures")
    p.add_argument("--foreign", action="store_true", help="not DOOM's own art: keep only the distances")
    p.add_argument("--facing", action="store_true", help="only spots looking at a door or switch, which random spots rarely do")
    a = p.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    jobs = [(a.wad, a.out / f"shard{i:02d}.npy", a.maps, a.frames // a.shards, a.seed * 1000 + i, a.shuffle, a.foreign, a.facing) for i in range(a.shards)]
    with mp.get_context("spawn").Pool(a.jobs, maxtasksperchild=1) as pool:
        for f in pool.imap_unordered(collect, jobs):
            print("wrote", f)


if __name__ == "__main__":
    main()
