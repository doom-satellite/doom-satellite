import os
import unittest

from doom_perception import games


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


if __name__ == "__main__":
    unittest.main()
