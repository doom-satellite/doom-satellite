import ctypes as C
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

from doom_perception import games
_LIB = pathlib.Path(__file__).parents[1] / "engine/build/libdoomenv.so"


class GamesTest(unittest.TestCase):
    def test_game_is_told_by_file_name(self):
        self.assertIs(games.game("/data/chex.wad"), games.CHEX)
        self.assertIs(games.game("CHEX.WAD"), games.CHEX)
        for other in ("doom1.wad", "/chex/doom1.wad", "chex.wad.bak", "freedoom1.wad", ""):
            self.assertIs(games.game(other), games.DOOM)

    def test_doom_is_as_it_was(self):
        self.assertEqual(games.DOOM.doors, ("DOOR",))
        self.assertEqual(games.DOOM.slime, ("NUKAGE1", "NUKAGE2", "NUKAGE3"))
        self.assertEqual(games.DOOM.switches, ())
        self.assertEqual(games.DOOM.train, (12, 13, 14, 15, 16, 17, 18, 19))

    def test_names_fit_the_engine(self):
        for g in games.GAMES:
            self.assertTrue(g.doors and g.slime, g.name)
            for names, longest in ((g.doors, 8), (g.slime, 8), (g.switches, 5)):
                self.assertLessEqual(len(names), games.LIMIT, g.name)
                for n in names:
                    self.assertTrue(0 < len(n) <= longest and n.isascii() and " " not in n and n == n.upper(), n)

    def test_first_level_is_not_trained_on(self):
        for g in games.GAMES:
            self.assertTrue(g.train)
            self.assertNotIn(11, g.train)


@unittest.skipUnless(os.environ.get("CHEX"), "set CHEX to chex.wad, with chex.deh beside it")
class ChexLabelsTest(unittest.TestCase):
    def test_doors_and_slime_are_labelled(self):
        from doom_perception import env as E

        e = E.DoomEnv(os.environ["CHEX"])
        kinds = {E.WALL_KINDS[int(f[0])] for f in e.fixtures()}
        self.assertTrue({"door", "locked door", "exit switch"} <= kinds, kinds)

    def test_swapped_switches_are_all_switch_art(self):
        from doom_perception.env import wad_lumps

        lumps = dict(wad_lumps(os.environ["CHEX"]))
        textures = lumps["TEXTURE1"] + lumps["TEXTURE2"]
        for n in games.CHEX.switches:
            for state in ("SW1", "SW2"):
                self.assertIn((state + n).encode().ljust(8, b"\0"), textures, n)

    def test_common_enemies_strike_only_from_close_by(self):
        from doom_perception import env as E

        e = E.DoomEnv(os.environ["CHEX"])
        things = (C.c_int * 23 * 137).in_dll(e._lib, "mobjinfo")
        for thing in (1, 2):  # the trooper and the sergeant, which shoot from afar in DOOM
            self.assertEqual(things[thing][11], 0)
            self.assertGreater(things[thing][10], 0)

    def test_stops_without_its_patch(self):
        with tempfile.TemporaryDirectory() as d:
            shutil.copy(os.environ["CHEX"], pathlib.Path(d) / "chex.wad")
            run = subprocess.run(
                [sys.executable, "-c", "import sys; from doom_perception.env import DoomEnv; DoomEnv(sys.argv[1])", f"{d}/chex.wad"],
                capture_output=True, text=True, timeout=60,
            )
        self.assertIn("chex.deh is needed beside chex.wad", run.stderr)


@unittest.skipUnless(_LIB.exists(), "build the engine first")
class PatchTest(unittest.TestCase):
    """Each patch is applied in a process of its own, because a refused one leaves the tables half changed."""

    def apply(self, text):
        code = (
            "import ctypes as C, sys; lib = C.CDLL(sys.argv[1]); why = C.create_string_buffer(120); t = sys.argv[2].encode();"
            "line = lib.deh_apply(t, C.c_size_t(len(t)), why, C.c_size_t(120)); m = (C.c_int * 23 * 137).in_dll(lib, 'mobjinfo');"
            "s = (C.c_int * 10 * 967).in_dll(lib, 'states'); print(line, m[1][10], m[1][11], m[15][16], s[537][2], why.value.decode())"
        )
        out = subprocess.run([sys.executable, "-c", code, str(_LIB), text], capture_output=True, text=True, timeout=60).stdout.split(None, 5)
        return [int(v) for v in out[:5]] + out[5:]

    def test_doom_is_untouched_by_an_empty_patch(self):
        line, melee, missile, *_ = self.apply("# nothing\n")
        self.assertEqual((line, melee), (0, 0))
        self.assertGreater(missile, 0)  # DOOM's trooper shoots from afar

    def test_things_and_frames_are_changed(self):
        patch = "Patch File for DeHackEd v3.0\r\nDoom version = 21\r\n\r\nText 2 3\r\na\nb\r\ncThing 2 (Zombieman)\r\nClose attack frame = 184\nFar attack frame = 0\n"
        patch += "Thing 16 (Boss)\nWidth = 2883584\nFrame 537 \nDuration = 3\nCheat 0\nGod mode = davidbrus\n"
        self.assertEqual(self.apply(patch), [0, 184, 0, 2883584, 3])

    def test_bad_lines_are_refused_by_number(self):
        for patch, line in (
            ("Thing 0\n", 1), ("Thing 138\n", 1), ("Frame 967\n", 1), ("Frame -1\n", 1), ("Thing two\n", 1), ("Weapon 1\n", 1),
            ("Thing 2\nFar attack frame = 967\n", 2), ("Thing 2\nFar attack frame = -1\n", 2), ("Thing 2\nFar attack frame = 1x\n", 2),
            ("Thing 2\nAlert sound = 109\n", 2), ("Thing 2\nSpeed = -1\n", 2), ("Thing 2\nColour = 1\n", 2), ("Frame 1\nSprite number = 138\n", 2),
            ("Far attack frame = 0\n", 1), ("Text 5 5\nshort", 1), ("Text 5\n", 1), ("\n\n" + "x" * 96 + "\n", 3), ("Thing 2\nSpeed = 99999999999999999999\n", 2),
        ):
            got = self.apply(patch)
            self.assertEqual(got[0], line, (patch, got))
            self.assertTrue(got[5:], patch)


if __name__ == "__main__":
    unittest.main()
