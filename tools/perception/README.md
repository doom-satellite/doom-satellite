# perception

Plays DOOM from the Teensy's frames alone. A small network turns each 320x200 palette-index frame into wall distances,
doors, switches, enemies, items and slime. A position filter works out where the player is from those distances, the pictures and
the keys it sent. A rule-based pilot picks the keys. Neither the filter nor the pilot reads the WAD's level data or engine state.

Tested only on the Linux engine so far, not on the Teensy.

## Setup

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
# repeated E1M1 runs inside one process; leave out --weights for engine truth
python -m doom_perception.fly --wad $WAD --weights data/net.pt --pose filter --seeds 12 --seconds 240

# the same pieces over the Teensy's UDP packets: frames on 50601, keys on 50602
python -m doom_perception.play --wad $WAD --weights data/net.pt &
python -m doom_perception.standin --wad $WAD
```

`play` releases every key when no frame arrives for half a second, carries on when they return, and stops after `--give-up` seconds
(30). `--watch-only` never sends a key.

Tests, which need no WAD or engine build: `python -m unittest discover -s tests -t .`
