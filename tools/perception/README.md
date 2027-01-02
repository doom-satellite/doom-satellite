# perception

Plays DOOM from the Teensy's frames alone. A small network turns each 320x200 palette-index frame into wall distances,
doors, switches, enemies, items and slime. A position filter works out where the player is from those distances, the pictures and
the keys it sent. A rule-based pilot picks the keys. Neither the filter nor the pilot reads the WAD's level data or engine state.

It was built and tested for E1M1 at normal skill, and it does not finish the other levels yet. It has only run on the Linux engine and
a stand-in for the Teensy, not on the Teensy itself.

## Play on the Teensy

Runs on the Jetson (or any Linux computer) next to `DoomCoprocessor`. The Teensy needs the `DoomFlight` firmware of this tree, which
sends the full-frame stream. Nothing has to be compiled for the player itself.

1. Set up the player and fetch the shareware WAD, the same one the Teensy runs, once. Needs Python 3.10 or newer.

   ```bash
   cd tools/perception
   python3 -m venv venv && . venv/bin/activate
   pip install -r requirements.txt --extra-index-url https://download.pytorch.org/whl/cpu
   python -m unittest discover -s tests -t .       # needs no Teensy and no WAD
   pip install "git+https://github.com/LeStarch/fprime-stress#subdirectory=tools/fprime-get-doom"
   fprime-get-doom -o doom1.wad
   ```

2. Build the coprocessor as in section 6 of the top `README.md`, also after every pull, and start it in another terminal. It takes
   frames on 50601 and keys on 50602, and forwards whole frames to 50600. Only one program can read 50600, so close any viewer on it.

   ```bash
   python3 build-artifacts/python/fsw_main.py -a <teensy address> -f 127.0.0.1:50600
   ```

3. Wait until DOOM's demo runs on the Teensy; the engine starts by itself. Check that the frames arrive, without sending a key, and play:

   ```bash
   python -m doom_perception.play --wad doom1.wad --watch-only    # Ctrl-C after a few seconds; prints how many frames it read
   python -m doom_perception.play --wad doom1.wad --new-game      # starts E1M1 through the menus and plays on, level after level
   ```

4. Stop the player with Ctrl-C before stopping the coprocessor.

To try it without a Teensy, do "Setup for the Linux engine" below and then run the last two commands of "Fly".

In the last review's live runs on Linux it finished E1M1 in 7 of 9, five of them within four minutes. A computer that takes much more than 33 ms per
picture (`ms_median` in the result line) will finish less often. To play Chex Quest, see the next section.

`play` uses the trained network in `doom_perception/net.pt`; `--weights` picks another. It reads the WAD only for the palette and
the status bar digits. Without `--new-game`, the player must be standing untouched at the start of a level. To watch, add
`--copy-to 127.0.0.1:50610` and run `doom-satellite-view --bind 127.0.0.1:50610 --keys ''`.

With `--new-game` it checks that the level really started before it plays, because DOOM's own demos look the same. It then turns to and
fro for three seconds to measure how late its keys take effect.

When a level is finished it presses Use, up to 20 times a second apart, to get past the score and "entering" screens, and plays on from
an empty map once the status bar is back with no more health or bullets than before and the view waits for a key. If that never
happens, as after E1M8 or with a menu open, it stops with `no next level`. `--one-level` stops after the first level instead.

It releases every key when no frame arrives for half a second, and when it stops: on Ctrl-C or a normal `kill`, after `--give-up`
seconds without a frame (30), when the game restarts, when the player dies, or when no level follows a finished one. It repeats the press of a
held key four times a second and every other key's release about once a second, so a lost datagram is put right. If the player is killed
with `kill -9`, `DoomKeyBridge` releases its keys after a second. Keys can still stay down if the coprocessor itself is killed or
crashes, or the link to the Teensy is lost; then reset the Teensy.

It ends with one line of results: `no next level`, `level finished` (with `--one-level`), `died`, `no frames`, `lost` (it no longer knows where it is), `game restarted` or
`stopped`. If it says "the level did not start", run it again. `finished` is the number of levels finished. `--new-game` starts E1M1 again. `ms_p95` above 33 means it could not keep up with every frame.

## Play Chex Quest

A Linux stand-in only: `chex.wad` is 12.4 MB and does not fit the Teensy's 6.9 MB WAD partition. Chex Quest belongs to General Mills. It
was given away free but has no open licence, so you need the right to use it, and the two game files must never be committed.

1. Get the two files into one directory, from your own Chex Quest CD or as below, and check them:

   ```bash
   mkdir -p ~/chex && cd ~/chex
   python3 -m venv get && get/bin/pip install "git+https://github.com/LeStarch/fprime-stress#subdirectory=tools/fprime-get-doom"
   get/bin/fprime-get-doom --game chex -o chex.wad           # 12361532 bytes, checked against its hash
   curl -LO https://www.gamers.org/pub/idgames/themes/chex/chexdeh.zip && unzip chexdeh.zip chex.deh
   echo "8c0345089fb227fa7f71c25a6c6e31ff5bd4bea0580f286cd74e05918d72dd40  chex.deh" | sha256sum -c
   ```

2. From the top of this checkout, set up the player and build the engine, once:

   ```bash
   git submodule update --init --recursive lib/fprime-stress
   cd tools/perception
   python3 -m venv venv && . venv/bin/activate
   pip install -r requirements.txt --extra-index-url https://download.pytorch.org/whl/cpu
   bash engine/build.sh
   ```

3. In `tools/perception`, start the stand-in for the Teensy. It runs the game's demo loop and stops with a message if `chex.deh` is missing:

   ```bash
   . venv/bin/activate
   python -m doom_perception.standin --wad ~/chex/chex.wad --demo
   ```

4. In a second terminal, also in `tools/perception`, start the player. It starts E1M1 through the menus and plays until it finishes, dies or Ctrl-C:

   ```bash
   . venv/bin/activate
   python -m doom_perception.play --wad ~/chex/chex.wad --weights doom_perception/net_chex.pt --new-game
   ```

How well it plays: poorly. It walks, opens doors and fights, but it has not been shown to play the level through. Chex Quest's E1M1
needs a blue and then a red key to reach its exit switch at (1368, -2296). The level also ends when the player uses a plain cement
wall about 590 units from the start, from (-840, -896) to (-828, -884), which has no switch drawn on it. The finishes below are that
wall, as far as the logs show: 25 finished flights had their logs kept, and all 20 flown with `net_chex.pt` ended there, none at the
real switch. The other 5 were flown with the engine's truth for the picture instead of the network: 4 ended at the wall and 1 at the
switch. So the Finished columns count how often the pilot happens to press that wall, not how often it plays the level. With the
engine's truth for the picture and the position, 48 flights of 300 s took the blue key in 12, the red key in 5 and reached the exit
switch in none (starts 5000-5047, flown on `78c0dea` merged with the door fix `02c9ddd`, which this branch does not have).
The death figures stand. The key, door and unwalked-floor rules were flown there and add no finish: 5 of 96 without them, 4 of 96 with.

E1M1 from pictures and keys only, `net_chex.pt`, 300 s a flight, two sets of 48 starts, with the key and door rules (flown on `bc0c3a6`
with the close-enemy rule merged in, and again at `2989e61` once it had its check for damaging floors; neither has the check for
floor behind the player):

| Starts | Pilot | Finished (at either exit line) | Died | Out of time |
| --- | --- | --- | --- | --- |
| 3000-3047 | without the close-enemy rule | 4 | 30 | 14 |
| 3000-3047 | with it, before the floor check | 6 | 18 | 24 |
| 3000-3047 | with it and the floor check (`2989e61`) | 5 | 17 | 26 |
| 4000-4047 | without the close-enemy rule | 0 | 26 | 22 |
| 4000-4047 | with it, before the floor check | 1 | 14 | 33 |
| 4000-4047 | with it and the floor check (`2989e61`) | 1 | 15 | 32 |
| all 96 | without the close-enemy rule | 4 | 56 | 36 |
| all 96 | with it, before the floor check | 7 | 32 | 57 |
| all 96 | with it and the floor check (`2989e61`) | 6 | 32 | 58 |

Do not read one set as the rate, nor a finish as the level played (see above): the second set finishes 0 or 1 of 48. Before the key and door rules (`ed2c187`) the counts were close
to these: 5 of 96 finished without the close-enemy rule (59 died) and 7 of 96 with it (33 died). With 10% of the pictures missed, on
4000-4047, also on `ed2c187`: 2 finished and 20 died without it, 1 finished and 12 died with it.

The close-enemy rule is for Chex Quest only (`close_foes` in `games.py`; DOOM's pilot never runs it). Chex's common enemies strike only
from close by, and most deaths came from one standing beside or behind the player, outside the picture. So after losing health with no
enemy in view the pilot turns for up to 75 pictures (2.5 s at 30 a second) to find it, and it backs away while shooting at an enemy
nearer than 96 units. The rule cuts deaths by about 40% (43% in these flights, 36% in a reviewer's) and adds no finishes worth the name (see above): the flights it saves mostly run out of time instead.
That is shown on E1M1 only; a reviewer's 16 flights from the start of each of E1M2 to E1M5, on engine truth, had 27 deaths without the
rule and 26 with (flown on `bc0aef5`, before the key and door rules and the floor check). A damaging floor takes health too, so a loss of a floor's amount at a floor's beat (24 to 36 pictures of the game after the
last, counted whether the player saw them or not) starts no turn. It backs away only over floor it has walked, or has seen with no drop before
it when the network reports drops (`net_chex.pt` does not), and never into slime. E1M1 has no such floor; put at 120 spots on E1M5's damaging floor with 100 health for 30 s, on engine truth, 78 died
without the rule, 75 with it, and 100 (73 without the rule in that run) with the rule before it had this check. With every second picture missed, 83 died without the rule and
85 with it; counting only the pictures the player saw, 103 died with it.

What holds it back on E1M1, measured with the engine's truth beside the flight: the player loses its place on the map (median 83 units
off after 30 s and 240 after 90 s, against 13 and 73 in DOOM's E1M1), and about half its shots seem to go at enemies the network reports
where none stands (a first count, not yet checked by eye); 13 of 32 flights looked at ended on the fist.

Live, `play` against `standin` (12 runs each, one of each side by side, 300 s, before the key and door rules): without the rule 1
finished, 3 died, 8 ran out of time; with it 2 finished, 3 died, 7 ran out of time (which exit line ended those three was not recorded). Twelve runs are too few to show the fewer deaths;
the time per picture is the same (median 21 ms, 95th percentile 44 ms on four shared cores).

`net_chex.pt` trained on E1M2 to E1M5 and on pictures made before `chex.deh` was applied.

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
$D --wad $WAD --out data/train/e --frames 40000 --shards 16 --seed 78 --facing --swap-switches  # switches drawn with random switch art, E1M1's included
python -m doom_perception.train --data data/train --wad $WAD --out data/first.pt --batch 64 --steps 60000

# a second round, which carries on from the first with a third more pictures
$D --wad $WAD --out data/train/f --frames 48000 --shards 16 --seed 201
$D --wad $WAD --out data/train/g --frames 24000 --shards 8 --seed 202 --shuffle
$D --wad $WAD --out data/train/h --frames 36000 --shards 12 --seed 203 --facing --swap-switches
python -m doom_perception.train --data data/train --wad $WAD --out data/net.pt --resume data/first.pt --batch 64 --steps 80000 --lr 1.5e-3

$D --wad $WAD --out data/test --maps 11 --test-level --frames 6000 --shards 6 --seed 501              # E1M1
python -m doom_perception.evaluate --data data/test --wad $WAD --weights data/net.pt
```

The included network was trained in these two rounds (two shards of `c` were lost), on a GPU, with `--width 32`. The commands have not
been rerun as written.

### Chex Quest's network

`games.py` holds what differs between the games: which textures are doors, which floors are slime, which switch art counts,
and the training levels. Eleven of Chex Quest's `SW1` textures are bare walls and photographs; only the art named there is
labelled as a switch or swapped in. The game is told by the WAD's file name, `chex.wad`, which needs `chex.deh` beside it.
The engine is built without a DeHackEd reader, so `engine/deh.c` applies that patch to the thing and frame tables before the
game starts: it is what makes the two common enemies strike only from close by. It stops at any line it cannot apply.
Sprite and digit names are DOOM's, so the rest is shared. Chex Quest has its own network; pass it with `--weights`. Its E1M1
is the test level. E1M6 and later are
DOOM's levels left in the WAD and drawn with Chex Quest's art; they are used for training only.

```bash
export CHEX=/path/to/chex.wad
REST="16 17 18 19 21 22 23 24 25 26 27 28 29 31 32 33 34 35 36 37 38 39 41 42 43 44 45 46 47 48 49"
$D --wad $CHEX --out chex/train/a --frames 140000 --shards 400 --seed 101                 # E1M2-E1M5; small shards, as
$D --wad $CHEX --out chex/train/b --frames 70000 --shards 200 --seed 2 --shuffle          # the engine quits often there
$D --wad $CHEX --out chex/train/c --frames 64000 --shards 160 --seed 5 --maps $REST
$D --wad $CHEX --out chex/train/d --frames 48000 --shards 16 --seed 77 --facing
$D --wad $CHEX --out chex/train/g --frames 48000 --shards 120 --seed 80 --facing --swap-switches
$D --wad $CHEX --out chex/train/h --frames 40000 --shards 100 --seed 81 --facing --swap-switches --maps $REST
python -m doom_perception.train --data chex/train --wad $CHEX --out chex/net.pt --batch 64 --steps 60000
$D --wad $CHEX --out chex/test --maps 11 --frames 6000 --shards 6 --seed 501 --test-level
python -m doom_perception.evaluate --data chex/test --wad $CHEX --weights chex/net.pt
```

## Fly

```bash
# repeated E1M1 runs inside one process; without --weights, perception and position are engine truth. `--delay 1 --miss 0.1` copies a slower link
python -m doom_perception.fly --wad $WAD --weights --seeds 12 --seconds 240

# the live player against a stand-in for the Teensy, starting from the demo loop
python -m doom_perception.standin --wad $WAD --demo &                # `--levels 2` goes on until two levels are finished
python -m doom_perception.play --wad $WAD --new-game
```

The stand-in stops five seconds after the level ends and prints `exit` for a finish or `dead`.

Tests, which need no WAD or engine build: `python -m unittest discover -s tests -t .`
