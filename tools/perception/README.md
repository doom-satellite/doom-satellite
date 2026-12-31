# perception

Plays DOOM from the Teensy's frames alone. A small network turns each 320x200 palette-index frame into wall distances,
doors, switches, enemies, items and slime. A position filter works out where the player is from those distances, the pictures and
the keys it sent. A rule-based pilot picks the keys. Neither the filter nor the pilot reads the WAD's level data or engine state.

Tested only on the Linux engine and a stand-in for the Teensy so far, not on the Teensy itself.

## Play on the Teensy

Runs on the Jetson (or any Linux computer) next to `DoomCoprocessor`, which needs the full-frame stream from
[#10](https://github.com/doom-satellite/doom-satellite/pull/10). Nothing has to be compiled for this part.

```bash
cd tools/perception
python3 -m venv venv && . venv/bin/activate
pip install torch --index-url https://download.pytorch.org/whl/cpu && pip install -r requirements.txt

# in another terminal, from the #10 checkout: takes frames on 50601 and keys on 50602, forwards whole frames to 50600
python3 build-artifacts/python/fsw_main.py -a <teensy address> -f 127.0.0.1:50600

python -m doom_perception.play --wad doom1.wad --watch-only          # reads frames, sends no key
python -m doom_perception.play --wad doom1.wad --new-game            # starts E1M1 through the menus and plays it
```

`play` uses the trained network in `doom_perception/net.pt`; `--weights` picks another. It reads the WAD only for the palette and
the status bar digits. Without `--new-game`, the player must be standing untouched at the start of a level. To watch, add
`--copy-to 127.0.0.1:50610` and run `doom-satellite-view --bind 127.0.0.1:50610 --keys ''`.

It releases every key when no frame arrives for half a second or on Ctrl-C, carries on when frames return, and stops after
`--give-up` seconds without any (30), when the player dies, or when the level is finished. It ends with one line of results; `ms_p95`
above 33 means it could not keep up with every frame.

## Setup for the Linux engine

Only for training, scoring and test flights.

```bash
git submodule update --init --recursive lib/fprime-stress
cd tools/perception
python3 -m venv venv && . venv/bin/activate && pip install -r requirements.txt
bash engine/build.sh        # stock doomgeneric as a shared library; DOOMGENERIC_DIR overrides the source path
export WAD=/path/to/doom1.wad
```

## Train and score

E1M1 is the test level and is left out of the training maps by default.

```bash
export FREEDOOM=/path/to/freedoom1.wad
D="python -m doom_perception.dataset"
$D --wad $WAD --out data/train/a --frames 96000 --shards 16 --seed 101
$D --wad $WAD --out data/train/b --frames 72000 --shards 8 --seed 2 --shuffle            # random textures
$D --wad $FREEDOOM --out data/train/c --frames 60000 --shards 24 --seed 3 --foreign \
    --maps 11 12 13 14 15 16 17 18 21 22 23 24 25 26 27 28                               # other art, distances only
$D --wad $WAD --out data/train/d --frames 60000 --shards 24 --seed 77 --facing           # doors and switches
$D --wad $WAD --out data/train/e --frames 40000 --shards 16 --seed 78 --facing --swap-switches  # optional: every switch drawn with random switch art, E1M1's included
python -m doom_perception.train --data data/train --wad $WAD --out data/net.pt --steps 47000

$D --wad $WAD --out data/test --maps 11 --frames 6000 --shards 6 --seed 501              # E1M1
python -m doom_perception.evaluate --data data/test --wad $WAD --weights data/net.pt
```

These commands have not been run end to end. The network behind the reported results was trained in five stages. The first
four, about 47,000 steps in total, each resumed from the last (`--resume`) while the labels, picture sets and outputs were still
changing. The fifth added the slime output alone, leaving the others as they were: 2,500 steps with `--slime-only` on 40,000 new pictures.
A single run from scratch may score differently.

## Fly

```bash
# repeated E1M1 runs inside one process; leave out --weights for engine truth, or give it a file to fly another network
python -m doom_perception.fly --wad $WAD --weights --pose filter --seeds 12 --seconds 240

# the live player against a stand-in for the Teensy, starting from the demo loop
python -m doom_perception.standin --wad $WAD --demo &
python -m doom_perception.play --wad $WAD --new-game
```

Tests, which need no WAD or engine build: `python -m unittest discover -s tests -t .`
