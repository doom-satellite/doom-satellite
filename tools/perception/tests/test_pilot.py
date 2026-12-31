import unittest

import numpy as np

from doom_perception import env, pilot
from doom_perception.labels import COLUMN_X
from doom_perception.localize import Localizer
from doom_perception.world import World

SAFE = {env.UP, env.DOWN, env.LEFT, env.RIGHT, env.STRAFE_L, env.STRAFE_R, env.USE, env.FIRE, env.SHIFT}


def view(distance=200.0, objects=()):
    n = len(COLUMN_X)
    return dict(
        wall=np.full(n, distance), block=np.full(n, distance), block_sd=np.full(n, 0.03), block_kind=np.zeros(n, int), objects=list(objects)
    )


class PilotKeys(unittest.TestCase):
    def fly(self, percept, hud, steps=400):
        p = pilot.Pilot((0.0, 0.0, 0.0))
        return [set(p.step((0.0, 0.0, 0.0), percept, hud)) for _ in range(steps)]

    def test_only_game_keys_are_ever_pressed(self):
        for distance in (20.0, 60.0, 400.0):
            for keys in self.fly(view(distance), dict(health=100, ammo=50, armor=0)):
                self.assertLessEqual(keys, SAFE)

    def test_fires_at_an_enemy_ahead_but_not_without_ammo(self):
        foe = dict(cls=0, depth=200.0, x=159.5, width=40.0)
        self.assertTrue(any(env.FIRE in k for k in self.fly(view(400.0, [foe]), dict(health=100, ammo=50, armor=0), 30)))
        self.assertFalse(any(env.FIRE in k for k in self.fly(view(400.0, [foe]), dict(health=100, ammo=0, armor=0), 30)))


    def test_steps_away_from_a_close_barrel_in_the_line_of_fire(self):
        foe = dict(cls=0, depth=300.0, x=159.5, width=40.0)
        for depth, x, fires in ((60.0, 159.5, False), (250.0, 159.5, True), (60.0, 20.0, True)):
            barrel = dict(cls=pilot.BARREL, depth=depth, x=x, width=30.0)
            keys = self.fly(view(400.0, [foe, barrel]), dict(health=100, ammo=50, armor=0), 30)
            self.assertEqual(any(env.FIRE in k for k in keys), fires)
            self.assertEqual(env.DOWN in keys[-1], not fires)


class Doors(unittest.TestCase):
    """The pilot faces a door 50 units ahead along x, with its goal on the door."""

    def setUp(self):
        self.p = pilot.Pilot((0.0, 0.0, 0.0))
        self.p.t, self.p.goal, self.p.goal_kind, self.p.path = 100, np.array([52.0, 0.0]), "door", [np.array([52.0, 0.0])]
        self.p._use(pilot.DOOR, (0.0, 0.0, 0.0), 50.0)

    def test_walks_through_an_opened_door_and_counts_the_doorway_as_done(self):
        self.assertIsNotNone(self.p.through)
        self.p.t += 40
        self.assertIn(env.UP, self.p._go_through((20.0, 0.0, 0.0), view(300.0), 300.0))
        self.assertIsNone(self.p._go_through((105.0, 0.0, 0.0), view(300.0), 300.0))
        for post in (-34.0, 34.0):
            self.assertTrue(self.p.world.been((52.0, post)))

    def test_writes_off_a_door_that_stays_shut_twice(self):
        for _ in range(2):
            self.p.t += 100
            self.assertIsNone(self.p._go_through((0.0, 0.0, 0.0), view(45.0), 45.0))
            self.p._use(pilot.DOOR, (0.0, 0.0, 0.0), 50.0)
        self.assertTrue(self.p.world.shut[tuple(self.p.world.cell((54.0, 0.0)))])

    def test_writes_off_a_shut_door_it_is_pressed_against(self):
        self.p.through = None
        for _ in range(2):
            self.p.t += 100
            self.p._use(pilot.DOOR, (36.0, 0.0, 0.0), 16.0)
            self.p.t += 76
            self.assertIsNone(self.p._go_through((36.0, 0.0, 0.0), view(16.0), 16.0))
        self.assertTrue(self.p.world.shut[tuple(self.p.world.cell((56.0, 0.0)))])

    def test_ignores_a_door_the_route_does_not_lead_through(self):
        self.p.through, self.p.goal_kind, self.p.path = None, "explore", [np.array([-40.0, 0.0]), np.array([-80.0, 0.0])]
        self.p.t += 100
        self.p._use(pilot.DOOR, (0.0, 0.0, 0.0), 50.0)
        self.assertIsNone(self.p.through)


class Map(unittest.TestCase):
    def test_wall_ahead_is_an_obstacle_and_the_floor_before_it_is_open(self):
        w = World(0.0, 0.0)
        for _ in range(10):
            w.update((0.0, 0.0, 0.0), np.full(len(COLUMN_X), 200.0), np.zeros(len(COLUMN_X), int))
        self.assertGreater(w.odds[tuple(w.cell((203.0, 0.0)))], 0.5)
        self.assertLess(w.odds[tuple(w.cell((100.0, 0.0)))], -0.4)

    def test_a_blurry_distance_puts_no_wall_on_the_map(self):
        w = World(0.0, 0.0)
        n = len(COLUMN_X)
        for _ in range(10):
            w.update((0.0, 0.0, 0.0), np.full(n, 300.0), np.zeros(n, int), np.full(n, 0.5))
        self.assertFalse((w.odds > 0.5).any())

    def test_slime_ahead_costs_more_than_plain_floor_but_can_be_crossed(self):
        n = len(COLUMN_X)
        slime = np.zeros((42, 80))
        slime[:, :40] = 1  # the left half of the picture
        w = World(0.0, 0.0)
        for _ in range(10):
            w.update((0.0, 0.0, 0.0), np.full(n, 400.0), np.zeros(n, int))
            w.see_slime((0.0, 0.0, 0.0), slime, np.full(n, 400.0))
        cost, _ = w.costs()
        left, right = cost[tuple(w.cell((150.0, 60.0)))], cost[tuple(w.cell((150.0, -60.0)))]
        self.assertGreater(right, 0)
        self.assertGreater(left, right + 5)

    def test_slime_behind_a_wall_is_not_put_on_the_map(self):
        w = World(0.0, 0.0)
        w.see_slime((0.0, 0.0, 0.0), np.ones((42, 80)), np.full(len(COLUMN_X), 80.0))
        self.assertLessEqual(w.slime[tuple(w.cell((150.0, 0.0)))], 0)


class Motion(unittest.TestCase):
    """The filter's copy of the engine's movement rules."""

    def run_keys(self, keys, tics):
        where = Localizer((0.0, 0.0, 0.0), np.zeros((256, 3), np.uint8))
        guess = where.bank[0]
        guess.down = frozenset(keys)
        return where._tics(guess, (), tics)

    def test_running_and_walking_top_speed(self):
        for keys, thrust in (({env.UP}, 25), ({env.UP, env.SHIFT}, 50)):
            _, f = self.run_keys(keys, 200)
            self.assertAlmostEqual(f["v"][0], thrust * 2048 / 65536 * 0.90625 / (1 - 0.90625), places=2)

    def test_turning_starts_slowly(self):
        _, slow = self.run_keys({env.LEFT}, 5)
        _, more = self.run_keys({env.LEFT}, 7)
        self.assertEqual((slow["h"], more["h"]), (5, 9))


if __name__ == "__main__":
    unittest.main()
