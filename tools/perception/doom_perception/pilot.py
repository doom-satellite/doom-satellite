"""Rule-based pilot: explore, fight, use doors, press the exit switch. It sees only perception facts, HUD numbers and a pose estimate."""

import numpy as np

from .env import DOWN, FIRE, LEFT, RIGHT, SHIFT, STRAFE_L, STRAFE_R, UP, USE
from .labels import COLUMNS
from .world import CELL, DOOR, EXIT, LOCKED, OFF, SWITCH, World

FIRE_DEG = 5.0
ENGAGE_UNITS = 900.0
CENTRE = slice(COLUMNS // 2 - 4, COLUMNS // 2 + 4)


def wrap(a):
    return (a + np.pi) % (2 * np.pi) - np.pi


class Pilot:
    def __init__(self, pose, seed=0, delay_frames=2):
        self.world = World(*pose[:2])
        self.rng = np.random.default_rng(seed)
        self.delay = delay_frames
        self.t = 0
        self.goal, self.path, self.goal_kind = None, [], ""
        self.sent = []  # turn direction of the last few frames, still in flight
        self.track, self.pushed = [], []
        self.unstick = 0
        self.engaged = 0
        self.ignore_until = 0
        self.door_tries = 0
        self.at_wall, self.at_door = 0, 0
        self.use_until, self.use_again = -1, 0  # pressing Use on an opening door closes it, so press once and wait
        self.given_up = []

    def step(self, pose, percept, hud):
        """One frame. Returns the set of keys to hold."""
        self.t += 1
        self.world.update(pose, percept["block"], percept["block_kind"], percept.get("block_sd"))
        if "slime" in percept:
            self.world.see_slime(pose, percept["slime"], percept["block"])
        self.track.append(np.array(pose[:2]))
        self._feel(pose)
        keys = self._fight(pose, percept, hud)
        if keys is None:
            keys = self._travel(pose, percept)
        ahead = float(np.median(percept["block"][CENTRE]))
        if USE in keys and ahead < 64:  # only the wall straight ahead has been tried
            self.world.mark(self.world.tried, self.track[-1] + (ahead + 3) * np.array([np.cos(pose[2]), np.sin(pose[2])]))
        turn = (LEFT in keys) - (RIGHT in keys)
        self.sent = (self.sent + [turn])[-self.delay :]
        self.pushed.append(self._push(pose[2], keys))
        return keys

    @staticmethod
    def _push(heading, keys):
        ahead, left = (UP in keys) - (DOWN in keys), (STRAFE_L in keys) - (STRAFE_R in keys)
        c, s = np.cos(heading), np.sin(heading)
        return np.array([ahead * c - left * s, ahead * s + left * c])

    def _feel(self, pose):
        """Notice walls by touch: a third of a second of pushing one way without getting anywhere."""
        n = 10
        if len(self.track) <= n + self.delay or self.t % 3:
            return
        push = np.array(self.pushed[-n - self.delay : -self.delay])
        gone = self.track[-1] - self.track[-1 - n]
        for axis in (0, 1):
            p = push[:, axis]
            if np.abs(p).min() > 0.35 and (p > 0).all() | (p < 0).all() and gone[axis] * np.sign(p[0]) < 0.8 * np.abs(p).sum():
                side = np.zeros(2)
                side[axis] = np.sign(p[0])
                if self.world.touch(self.track[-1], side):
                    self.path = []
                    if self.t >= self.use_again:  # it may be a door that was not recognised
                        self.use_until, self.use_again = self.t + 3, self.t + 80

    def _turn(self, error, fine=False):
        """Hold a turn key only while the turn already on its way falls short of the target."""
        pending = sum(self.sent) * np.radians(2.05 if fine else 3.0)
        left = error - pending
        if abs(left) < np.radians(1.2 if fine else 3.5):
            return set()
        return {LEFT if left > 0 else RIGHT}

    def _fight(self, pose, percept, hud):
        foes = [o for o in percept["objects"] if o["cls"] < 5 and o["depth"] < ENGAGE_UNITS]
        if not foes or self.t < self.ignore_until or hud.get("ammo") == 0:
            self.engaged = max(0, self.engaged - 2)
            return None
        self.engaged += 1
        if self.engaged > 240:  # eight seconds without a result: move on, look again later
            self.engaged, self.ignore_until = 0, self.t + 150
            return None
        foe = min(foes, key=lambda o: o["depth"] * (1 + 0.02 * abs(o["x"] - 159.5)))
        error = np.arctan((159.5 - foe["x"]) / 160)
        keys = self._turn(error, fine=True)
        if abs(error) < max(np.radians(FIRE_DEG), 0.35 * foe["width"] / 160):
            keys |= {FIRE}
        if foe["depth"] < 500 and self.t // 25 % 3:
            keys |= {STRAFE_L if self.t // 25 % 2 else STRAFE_R}
        return keys

    def _choose(self, pose):
        clusters, probes, reach, route = self.world.plan(pose)
        options = []
        for kinds, name, votes, bonus in (((EXIT, SWITCH), "switch", 6, -50), ((DOOR, LOCKED), "door", 3, 10)):
            for xy in self.world.landmarks(kinds, votes, self.world.tried if name == "switch" else self.world.shut):
                r = reach(xy)
                if r and (name == "switch" or not self.world.been(xy)):
                    options.append((r[0] + bonus, name, xy, r[1]))
        for d, size, cell in clusters:
            options.append((d - min(size, 12), "explore", self.world.centre(cell), cell))
        for d, xy, cell in probes:
            options.append((d + 150, "probe", xy, cell))
        self.given_up = [(g, t) for g, t in self.given_up if self.t - t < 1800]  # worth another look after a minute
        options = [
            (c + 400 * sum(np.hypot(*(xy - g)) < 48 for g, _ in self.given_up), n, xy, cell) for c, n, xy, cell in options
        ]
        if not options:
            self.goal, self.path = None, []
            return
        if self.goal is not None:  # stay with the current choice unless another is clearly better
            options = [(c - (25 if np.hypot(*(xy - self.goal)) < 80 else 0), n, xy, cell) for c, n, xy, cell in options]
        _, self.goal_kind, self.goal, cell = min(options, key=lambda o: o[0])
        self.path = route(cell)

    def _use(self, kind):
        if self.t < self.use_again:
            return
        self.use_until, self.use_again = self.t + 3, self.t + (80 if kind in (DOOR, LOCKED) else 25)
        self.door_tries += 1
        if self.door_tries > 6 and self.goal is not None:
            self.given_up, self.door_tries = (self.given_up + [(self.goal, self.t)])[-12:], 0

    def _travel(self, pose, percept):
        xy, heading = np.array(pose[:2]), pose[2]
        if self.unstick > 0:
            self.unstick -= 1
            return self.unstick_keys
        if self.t % 10 == 1 or not self.path:
            self._choose(pose)
        if len(self.track) > 50 and np.hypot(*(self.track[-1] - np.array(self.track[-45]))) < 12 and self.t % 45 == 0:
            self.unstick = int(self.rng.integers(8, 20))
            self.unstick_keys = set(
                [(DOWN, LEFT), (DOWN, RIGHT), (UP, STRAFE_L), (UP, STRAFE_R), (STRAFE_L, LEFT), (STRAFE_R, RIGHT)][self.rng.integers(6)]
            )
            c = self.world.cell(xy + 24 * np.array([np.cos(heading), np.sin(heading)]))
            self.world.penalty[c[0] - 1 : c[0] + 2, c[1] - 1 : c[1] + 2] += 8
            if self.goal is not None:
                self.given_up = (self.given_up + [(self.goal, self.t)])[-12:]
        if self.goal is None or not self.path:
            return {LEFT}
        keys = set()
        ahead = float(np.median(percept["block"][CENTRE]))
        kind = np.bincount(percept["block_kind"][CENTRE], minlength=6).argmax()
        # Follow the path a little way ahead of the player.
        d = np.hypot(*(np.array(self.path) - xy).T)
        i = int(d.argmin())
        while i < len(self.path) - 1 and d[i] < 56:
            i += 1
        aim = self.path[i]
        remaining = np.hypot(*(self.goal - xy))
        if self.goal_kind in ("switch", "door") and remaining < 90:
            aim = self.goal
            if self.goal_kind == "door":
                if ahead < 64:
                    self._use(kind)
                self.at_door += 1
                if self.at_door > 240:  # eight seconds and still shut: only a wall, or locked
                    self.world.mark(self.world.shut, self.goal, radius=2)
                    self.path, self.at_door = [], 0
        if self.goal_kind == "probe" and remaining < 72:
            aim = self.goal
        error = wrap(np.arctan2(*(aim - xy)[::-1]) - heading)
        if self.goal_kind in ("switch", "probe") and remaining < 100:
            self.at_wall += 1
            if ahead < 60 and abs(error) < np.radians(15) and self.t >= self.use_again:
                self.use_until, self.use_again = self.t + 3, self.t + 15
                self.path, self.at_wall = [], 0
            elif self.at_wall > 120:  # cannot get in front of it
                self.world.mark(self.world.tried, self.goal)
                self.path, self.at_wall = [], 0
        if kind in (DOOR, LOCKED) and ahead < 64:
            self._use(kind)
        if self.t <= self.use_until:
            keys |= {USE}
        keys |= self._turn(error)
        if kind in (DOOR, LOCKED) and ahead < 64 and abs(error) < np.radians(30):
            return keys  # stand still and let the door open
        if abs(error) < np.radians(35) and (ahead > 30 or abs(error) > np.radians(12)):
            keys |= {UP}
            if abs(error) < np.radians(15) and ahead > 200:
                keys |= {SHIFT}
        near = percept["block"] / np.cos(OFF)
        if near[:24].min() < 26 and near[-24:].min() > 40:
            keys |= {STRAFE_R}
        elif near[-24:].min() < 26 and near[:24].min() > 40:
            keys |= {STRAFE_L}
        return keys


__all__ = ["Pilot", "CELL"]
