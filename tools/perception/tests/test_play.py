"""Going from a finished level into the next one, from pictures alone."""

import unittest
from unittest import mock

import numpy as np

from doom_perception import play
from doom_perception.env import STRAFE_L, USE

HAD = {"health": 80, "ammo": 30, "armor": 0}
GONE = {"health": None, "ammo": None, "armor": None}


def picture(numbers, view=0):
    """A frame the stand-in status bar reader below can read, with a view that differs wherever `view` does."""
    frame = np.full((200, 320), view, np.uint8)
    frame[199, :3] = [255 if numbers[k] is None else numbers[k] for k in ("health", "ammo", "armor")]
    return frame


class Hud:
    def read(self, frame):
        return {k: None if v == 255 else int(v) for k, v in zip(("health", "ammo", "armor"), frame[199, :3])}


class Frames:
    restarts = 0


class NextLevel(unittest.TestCase):
    def run_with(self, pictures, restart_at=None):
        """Feed one picture per wait, the last one for ever. Returns the result and the keys tapped."""
        frames, tapped, left = Frames(), [], list(pictures)

        def wait(_, seconds):
            frames.restarts += len(left) == restart_at
            return left.pop(0) if len(left) > 1 else left[0]

        with mock.patch.object(play, "wait", wait), mock.patch.object(play, "tap", lambda keys, frames, key: tapped.append(key)):
            return play.next_level(None, frames, Hud(), HAD), tapped

    def level(self, numbers=HAD, moving=False, answers=True):
        """What the waits of `level_started` see: the wipe, four views, and one after the step aside."""
        views = [picture(numbers, i if moving else 0) for i in range(5)]
        return [*views, picture(numbers, 9 if answers else views[-1][0, 0])]

    def test_use_until_the_status_bar_is_back_then_a_level_that_waits_for_keys(self):
        result, tapped = self.run_with([picture(GONE)] * 3 + [picture(HAD)] + self.level())
        self.assertEqual((result, tapped), ("started", [USE] * 4 + [STRAFE_L]))

    def test_gives_up_after_a_bounded_number_of_presses(self):
        result, tapped = self.run_with([picture(GONE)])
        self.assertEqual((result, tapped), ("no next level", [USE] * play.SCREENS))

    def test_lost_pictures_are_waited_out(self):
        result, _ = self.run_with([None] * 5 + [picture(HAD)] + self.level())
        self.assertEqual(result, "started")
        self.assertEqual(self.run_with([None])[0], "no next level")
        self.assertEqual(self.run_with([picture(HAD)] + self.level()[:-1] + [None])[0], "no next level")

    def test_a_demo_is_not_a_level(self):
        for pictures in (self.level(moving=True), self.level(answers=False), self.level({**HAD, "health": 100}), self.level({**HAD, "ammo": 50})):
            self.assertEqual(self.run_with([picture(HAD), *pictures])[0], "no next level")

    def test_death_is_not_a_level(self):
        self.assertEqual(self.run_with([picture({**HAD, "health": 0})])[0], "no next level")

    def test_dying_while_the_start_is_checked_is_death(self):
        self.assertEqual(self.run_with([picture(HAD), *self.level(moving=True), picture({**HAD, "health": 0})])[0], "died")

    def test_what_the_step_aside_picks_up_does_not_count(self):
        *still, moved = self.level()
        self.assertEqual(self.run_with([picture(HAD), *still, picture({**HAD, "ammo": 40}, 9)])[0], "started")

    def test_a_restart_ends_it_whenever_it_comes(self):
        pictures = [picture(GONE)] * 3 + [picture(HAD)] + self.level()
        for at in range(2, len(pictures) + 1):
            self.assertEqual(self.run_with(pictures, restart_at=at)[0], "game restarted")

    def test_never_a_key_but_use_and_the_step_aside(self):
        for pictures in ([picture(GONE)], [picture(HAD)] + self.level(), [None]):
            self.assertLessEqual(set(self.run_with(pictures)[1]), {USE, STRAFE_L})


class Carried(unittest.TestCase):
    def test_digits_lost_as_the_last_picture_melts_are_not_missed(self):
        had = play.most([HAD, {**HAD, "health": 8}, {**HAD, "health": None, "ammo": 3}])
        self.assertEqual(had, HAD)

    def test_same_or_less_is_believed(self):
        self.assertTrue(play.carried(HAD, HAD))
        self.assertTrue(play.carried({**HAD, "health": 60}, HAD))
        self.assertTrue(play.carried({**HAD, "ammo": None}, {**HAD, "ammo": None}))

    def test_more_or_nothing_is_not(self):
        for numbers in ({**HAD, "health": 81}, {**HAD, "ammo": 31}, {**HAD, "health": 0}, GONE):
            self.assertFalse(play.carried(numbers, HAD))
        self.assertFalse(play.carried(HAD, GONE))


if __name__ == "__main__":
    unittest.main()
