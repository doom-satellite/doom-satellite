"""Draw labels over random frames so a person can check them."""

import argparse
import pathlib

import numpy as np
from PIL import Image, ImageDraw

from .env import palette
from .labels import CLASSES, COLUMN_X, FOCAL

KIND_COLORS = ("white", "lime", "orange", "magenta", "red", "deepskyblue")


def draw(rec, pal):
    im = Image.fromarray(pal[rec["pixels"]])
    d = ImageDraw.Draw(im)
    for x, z, k in zip(COLUMN_X, rec["wall"], rec["wall_kind"]):
        if z > 0:  # eye height 41 above a level floor gives the expected wall foot
            y = 84 + 41 * FOCAL / z
            d.line([x - 2, y, x + 1, y], fill=KIND_COLORS[k])
    for x, z, k in zip(COLUMN_X, rec["block"], rec["block_kind"]):
        if z > 0 and k == 5:
            d.line([x - 2, 84 + 41 * FOCAL / z, x + 1, 84 + 41 * FOCAL / z], fill=KIND_COLORS[5])
    for o in rec["objects"]:
        if o["cls"] >= 0:
            box = [o["cx"] - o["w"] / 2, o["cy"] - o["h"] / 2, o["cx"] + o["w"] / 2, o["cy"] + o["h"] / 2]
            d.rectangle(box, outline="gray" if o["faint"] else "red" if o["cls"] < 5 else "cyan")
            d.text((box[0], max(box[1] - 10, 0)), f"{CLASSES[o['cls']][:4]} {o['depth']:.0f}", fill="yellow")
    return im


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("shards", type=pathlib.Path, nargs="+")
    p.add_argument("--wad", required=True)
    p.add_argument("--out", required=True, help="output prefix")
    p.add_argument("--frames", type=int, default=200)
    a = p.parse_args()
    pal, rng = palette(a.wad), np.random.default_rng(0)
    shards = [np.load(s, mmap_mode="r") for s in a.shards]
    for sheet in range(a.frames // 50):
        im = Image.new("RGB", (5 * 324, 10 * 172))
        for i in range(50):
            s = shards[rng.integers(len(shards))]
            im.paste(draw(s[rng.integers(int((s["map"] > 0).sum()))], pal), ((i % 5) * 324, (i // 5) * 172))
        im.save(f"{a.out}{sheet}.png")


if __name__ == "__main__":
    main()
