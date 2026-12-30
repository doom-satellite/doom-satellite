"""Where the player is, from the keys we sent and the pictures we got back.

The engine moves the player by exact rules, one tic per picture, so the only things unknown each frame are small: whether
the newest key change had arrived, and whether the player bumped into something. A small bank of Kalman filters carries the likely
answers. Each new picture is lined up against the previous one to weigh and correct them.
Turns come in whole steps of 1.76 degrees, so the heading of the right filter is exact.
"""

from collections import deque
from dataclasses import dataclass, field, replace

import numpy as np
from scipy import ndimage

from .env import DOWN, LEFT, RIGHT, SHIFT, STRAFE_L, STRAFE_R, UP, key_events
from .labels import COLUMN_X

TURN = 2 * np.pi * 320 / 65536
FRICTION = 0xE800 / 65536
THRUST = 2048 / 65536
FOCAL = 160.0
SLOW_TURN_TICS = 6
COLS = np.arange(4, 317, 4)
TAN = (159.5 - COLS) / FOCAL
ROWS = np.array([44, 52, 60, 66, 72, 78, 84, 90, 96, 102, 108])
UP_ROW = (84.0 - ROWS)[:, None]
LOG_WRONG_STEP = -5.0
LOG_SURE = 2.0  # how far ahead the best heading must be before its picture goes on the map
SQUARE_SPREAD = np.radians(1.5)  # how well a wall's direction can be read from one picture
LOG_LATE = (np.log(0.7), np.log(0.3))
LOG_BUMP_NEAR, LOG_BUMP_FAR = -3.5, -7.0
LOG_THROUGH_WALL = -8.0
MAP_SHARE = 12.0
LOG_FREED = -3.0  # undoing an earlier bump that never happened
LOG_SLIDE_HIT, LOG_SLIDE_CLEAR = -0.7, -6.0
PLAYER_HALF_WIDTH = 16.0
NOISE_FREE, NOISE_BUMP = 0.15, 5.0  # map units per frame


def rotation(a):
    c, s = np.cos(a), np.sin(a)
    return np.array([[c, -s], [s, c]])


class WallMap:
    """Signed distance to the nearest seen wall, on an 8-unit grid built from obstacle scans."""

    CELL, N, REACH = 8.0, 1400, 40.0
    TANGENT = (159.5 - COLUMN_X) / FOCAL

    def __init__(self, centre):
        self.origin = np.asarray(centre) - self.N * self.CELL / 2
        self.dist = np.zeros((self.N, self.N), np.float32)
        self.weight = np.zeros((self.N, self.N), np.float32)

    def look(self, pts):
        """Distance, its gradient, and whether the map knows anything, at each point."""
        g = (pts - self.origin) / self.CELL - 0.5
        i = np.floor(g).astype(int)
        ok = np.all((i > 0) & (i < self.N - 2), axis=1)
        x, y = np.where(ok[:, None], i, 1).T
        u, v = (g - i).T
        d, w = self.dist, self.weight
        a, b, c, e = d[x, y], d[x + 1, y], d[x, y + 1], d[x + 1, y + 1]
        ok &= np.minimum.reduce([w[x, y], w[x + 1, y], w[x, y + 1], w[x + 1, y + 1]]) > 0.5
        value = (a * (1 - u) + b * u) * (1 - v) + (c * (1 - u) + e * u) * v
        grad = np.stack([(b - a) * (1 - v) + (e - c) * v, (c - a) * (1 - u) + (e - b) * u], 1) / self.CELL
        return value, grad, ok

    def add(self, p, heading, z, sd):
        """Blend one scan in. Far and uncertain walls count for little, so a close look later replaces them."""
        local = np.stack([z, z * self.TANGENT], 1)
        r = np.linalg.norm(local, axis=1)
        u = local @ rotation(heading).T / r[:, None]
        t = np.arange(-self.REACH, self.REACH + 1, self.CELL / 2)
        n = np.arange(len(z))
        q = local[np.minimum(n + 2, len(z) - 1)] - local[np.maximum(n - 2, 0)]
        facing = np.clip(np.abs(q[:, 0] * local[:, 1] - q[:, 1] * local[:, 0]) / (np.linalg.norm(q, axis=1) * r + 1e-6), 0.15, 1)
        pts = p + u[:, None] * (r[:, None] + t)[..., None]
        value = np.broadcast_to(-t * facing[:, None], pts.shape[:2])
        w = np.broadcast_to((1 / (1 + (z * sd / 6) ** 2))[:, None], value.shape)
        g = np.floor((pts - self.origin) / self.CELL).astype(int)
        ok = np.all((g >= 0) & (g < self.N), axis=2) & (r[:, None] < 900)
        cells, inv = np.unique(g[..., 0][ok] * self.N + g[..., 1][ok], return_inverse=True)
        sw, sv = np.bincount(inv, w[ok]), np.bincount(inv, (w * value)[ok])
        d, W = self.dist.reshape(-1), self.weight.reshape(-1)
        d[cells] = (d[cells] * W[cells] + sv) / (W[cells] + sw + 1e-9)
        W[cells] = np.minimum(W[cells] + sw, 40)


@dataclass
class Guess:
    p: np.ndarray
    v: np.ndarray
    h: int
    P: np.ndarray
    used: int = -1  # index of the newest key state that has reached the engine
    down: frozenset = frozenset()  # keys the engine considers down
    queue: tuple = ()  # key events it has received but not read
    turning: int = 0  # tics the turn key has been down
    free: np.ndarray = field(default_factory=lambda: np.zeros(2))  # speed from the keys alone, as if nothing had ever been hit
    score: float = 0.0


class Localizer:
    def __init__(self, pose, pal, beam=8, use_map=True):
        self.lum = (np.asarray(pal, np.float32) @ np.array([0.3, 0.59, 0.11], np.float32)).astype(np.float32)
        self.a0 = float(pose[2])
        self.bank = [Guess(np.array(pose[:2], float), np.zeros(2), 0, np.eye(4) * 1e-2)]
        self.keys = deque(maxlen=8)
        self.count = 0  # key states sent so far
        self.prev = None
        self.beam = beam
        self.map = WallMap(pose[:2]) if use_map else None
        self.frame = 0
        self.solid = deque(maxlen=45)  # obstacle points seen in the last few seconds, in map coordinates

    @property
    def pose(self):
        g = self.bank[0]
        return np.array([*g.p, self.a0 + g.h * TURN])

    def sent(self, keys):
        self.keys.append((self.count, frozenset(keys)))
        self.count += 1

    # The engine's movement rules --------------------------------------------------------------------------------------
    def _tics(self, g, queue, n):
        """Run n tics of the engine's player movement. Returns displacement and the changed fields."""
        moved, v, free, h, age, down, queue = np.zeros(2), g.v, g.free, g.h, g.turning, set(g.down), list(queue)
        for _ in range(n):
            while queue:  # each tic reads key events up to and including one release
                pressed, k = queue.pop(0)
                (down.add if pressed else down.discard)(k)
                if not pressed:
                    break
            run = SHIFT in down
            forward = ((UP in down) - (DOWN in down)) * (50 if run else 25) * THRUST
            left = ((STRAFE_L in down) - (STRAFE_R in down)) * (40 if run else 24) * THRUST
            age = age + 1 if (LEFT in down or RIGHT in down) else 0
            h += ((LEFT in down) - (RIGHT in down)) * (1 if age < SLOW_TURN_TICS else 4 if run else 2)
            a = self.a0 + h * TURN
            c, s = np.cos(a), np.sin(a)
            push = np.array([forward * c - left * s, forward * s + left * c])
            v, free = v + push, (free + push) * FRICTION
            moved = moved + v
            v = v * FRICTION
        return moved, dict(v=v, free=free, h=h, turning=age, down=frozenset(down), queue=tuple(queue))

    def _expand(self, g, frames=1):
        """Everything the engine might have done since the last picture, with how likely each is."""
        newest, states, seen = self.count - 1, dict(self.keys), {}
        for late, lp in enumerate(LOG_LATE):
            i = max(newest - late, g.used)
            queue = g.queue
            for j in range(g.used + 1, i + 1):
                queue += tuple(key_events(states.get(j - 1, frozenset()), states[j]))
            if queue in seen:
                seen[queue][1] = np.logaddexp(seen[queue][1], lp)
            else:
                seen[queue] = [i, lp]
        for queue, (i, lp) in seen.items():
            moved, fields = self._tics(g, queue, frames)
            yield moved, frames, dict(fields, used=i), lp

    # Picture against previous picture -----------------------------------------------------------------------------------
    @staticmethod
    def _sample(img, x, y):
        i, j = y.astype(np.int32), x.astype(np.int32)
        fy, fx = (y - i).astype(np.float32), (x - j).astype(np.float32)
        a, b, c, d = img[i, j], img[i, j + 1], img[i + 1, j], img[i + 1, j + 1]
        return (a * (1 - fx) + b * fx) * (1 - fy) + (c * (1 - fx) + d * fx) * fy

    def _align(self, img, depth, ref, turn, move, iterations=4):
        """Fit the motion (forward, left) in the reference frame for a given turn. Returns motion, information, and the mismatch after and before fitting."""
        z = depth
        lat = z * TAN
        c, s = np.cos(turn), np.sin(turn)
        fz, fl = c * z - s * lat, s * z + c * lat
        up = UP_ROW * z[None] / FOCAL
        on_wall = (up > -36) & (up < 32)
        here = img[ROWS][:, COLS]
        prior = np.eye(2) / 6.0**2
        m, scale, first = move.copy(), 10.0, None
        k = 1 / (4 * scale**2)  # neighbouring pixels share errors
        for _ in range(iterations):
            zr, lr = np.maximum(fz + m[0], 8), fl + m[1]
            x = 159.5 - FOCAL * lr / zr
            y = 84 - FOCAL * up / zr
            mask = on_wall & ((x > 2) & (x < 316) & (fz + m[0] > 8))[None] & (y > 2) & (y < 130) & ~((y > 100) & (np.abs(x - 160) < 45)[None])
            seen = mask.sum()
            if seen < 60:
                return move, np.zeros((2, 2)), 40.0, 40.0
            xx, yy = np.broadcast_to(np.clip(x, 2, 316), y.shape), np.clip(y, 2, 130)
            r = (self._sample(ref, xx, yy) - here) * mask
            gx = self._sample(self._gx, xx, yy) * mask
            gy = self._sample(self._gy, xx, yy) * mask
            w = 1 / (1 + (r / scale) ** 2)
            cost = (1 - w)[mask].sum() / seen * mask.size * k * scale**2 / 2
            first = cost if first is None else first
            jz = gx * (FOCAL * lr / zr**2) + gy * (FOCAL * up / zr**2)
            jl = gx * (-FOCAL / zr)
            a, b, d = (w * jz * jz).sum() * k, (w * jz * jl).sum() * k, (w * jl * jl).sum() * k
            H = np.array([[a, b], [b, d]])
            g = k * np.array([(w * jz * r).sum(), (w * jl * r).sum()])
            step = -np.linalg.solve(H + prior, g + prior @ (m - move))
            m = m + np.clip(step, -8, 8)
            if np.abs(step).max() < 0.05:
                break
        return m, H, float(cost), float(first)

    def update(self, frame, percept, frames=1):
        """Use the newest picture, `frames` after the last one. Returns the pose estimate for the moment it was drawn."""
        img = ndimage.uniform_filter(self.lum[frame[:168]], 3)
        depth = np.interp(COLS, COLUMN_X, np.clip(percept["wall"], 8, 4000)).astype(np.float32)
        # Obstacles, not whatever is at eye height, go on the map: eye height changes on every stair.
        z = np.clip(percept["block"], 8, 4000)
        sd = np.clip(percept.get("block_sd", np.full(len(z), 0.03)), 0.02, 0.5)
        self.frame += 1
        if self.prev is None:
            self._remember(img)
            if self.map:
                self.map.add(self.bank[0].p, self.a0, z, sd)
            return self.pose
        near = min([float(z.min()), *(o["depth"] for o in percept.get("objects", ()))]) < 70  # monsters and barrels block the way too
        fits, new = {}, []
        solid = np.concatenate(self.solid) if self.solid else np.zeros((0, 2))
        solid = self._still_there(solid[np.abs(solid - self.bank[0].p).max(1) < 60], z)
        top = self.bank[0]
        freed = [replace(top, v=top.free, score=top.score + LOG_FREED)] if np.abs(top.free - top.v).max() > 0.7 else []
        for g in self.bank + freed:
            R = rotation(self.a0 + g.h * TURN)
            for moved, n, fields, lp in self._expand(g, frames):
                h, local = fields["h"], R.T @ moved
                key = (h - g.h, *np.round(local / 3).astype(int))
                if key not in fits:
                    fits[key] = self._align(img, depth, self.prev, (h - g.h) * TURN, local)
                m, H, cost, first = fits[key]
                score = g.score + lp
                hit = self._touches(solid, g.p, moved)
                new += self._fuse(g, R, moved, n, fields, score + (LOG_THROUGH_WALL if hit else 0), score, m, H, cost, first, near or hit)
                if np.abs(moved).max() < 0.5 or not (near or hit):
                    continue
                for keep in (np.array([1.0, 0.0]), np.array([0.0, 1.0])):  # most walls run along the map axes: one direction stops
                    slid = moved * keep
                    key = (h - g.h, "slide", *np.round(R.T @ slid).astype(int))
                    if key not in fits:
                        fits[key] = self._align(img, depth, self.prev, (h - g.h) * TURN, R.T @ slid, iterations=1)[3]
                    lost = np.abs(moved * (1 - keep)).max()
                    prior = LOG_SLIDE_HIT if hit and not self._touches(solid, g.p, slid) else LOG_SLIDE_CLEAR
                    P = g.P + np.diag([0.3**2 + 0.1 * lost**2 * (1 - keep[0]), 0.3**2 + 0.1 * lost**2 * (1 - keep[1]), 0.05, 0.05])
                    new.append(Guess(p=g.p + slid, P=P, score=score + prior - fits[key], **dict(fields, v=fields["v"] * keep)))
        self.bank = self._prune(new)
        if self.map:
            top = self.bank[0]  # a wrong turn step shows up as walls that sit askew, so keep both neighbours in play
            askew = [replace(top, h=top.h + k, score=top.score + LOG_WRONG_STEP) for k in (-1, 1)]
            slant = self._wall_directions(z)
            self.bank = self._prune([self._match_walls(self._square_up(g, slant), z, sd) for g in self.bank + askew])
            g = self.bank[0]
            if self.frame % 2 == 0 and all(o.h == g.h or o.score < -LOG_SURE for o in self.bank):
                self.map.add(g.p, self.a0 + g.h * TURN, z, sd)
        close = z < 90
        g = self.bank[0]
        self.solid.append(g.p + np.stack([z, z * WallMap.TANGENT], 1)[close] @ rotation(self.a0 + g.h * TURN).T)
        self._remember(img)
        return self.pose

    def _still_there(self, solid, z):
        """Drop remembered obstacles that the current picture looks straight through, such as a door that has opened."""
        g = self.bank[0]
        rel = (solid - g.p) @ rotation(self.a0 + g.h * TURN)
        ahead = np.maximum(rel[:, 0], 1.0)
        column = (159.5 - FOCAL * rel[:, 1] / ahead - COLUMN_X[0]) / 4
        inside = (rel[:, 0] > 8) & (column > 1) & (column < len(z) - 2)
        i = np.clip(np.round(column).astype(int), 1, len(z) - 2)
        beyond = np.minimum(np.minimum(z[i - 1], z[i]), z[i + 1])
        return solid[~(inside & (beyond > ahead * 1.1 + 16))]

    @staticmethod
    def _touches(solid, p, moved):
        """Would the player's box, after this move, cover an obstacle it was clear of before?"""
        if len(solid) == 0:
            return False
        after = np.abs(solid - p - moved).max(1)
        before = np.abs(solid - p).max(1)
        return int(((after < PLAYER_HALF_WIDTH - 3.0) & (after < before - 0.3)).sum()) >= 2

    def _remember(self, img):
        self.prev = img
        self._gy, self._gx = np.gradient(img)

    @staticmethod
    def _fuse(g, R, moved, n, fields, free_score, score, m, H, cost, first, near):
        """Two outcomes: the player moved exactly as the rules say, or something got in the way and the picture has to tell."""
        f = FRICTION**n
        F = np.block([[np.eye(2), n * np.eye(2)], [np.zeros((2, 2)), f * np.eye(2)]])
        P = F @ g.P @ F.T + np.diag([NOISE_FREE**2] * 2 + [1e-3] * 2)
        out = [Guess(p=g.p + moved, P=P, score=free_score - first, **fields)]
        # Prior for a bump: anywhere between standing still and the full step.
        S = np.outer(moved, moved) * 0.35 + NOISE_BUMP**2 * np.eye(2)
        info = R @ H @ R.T
        cov = np.linalg.inv(info + np.linalg.inv(S))
        d = cov @ (info @ (R @ m) + np.linalg.solve(S, 0.7 * moved))
        P = g.P.copy()
        P[:2, 2:] = P[2:, :2] = 0
        P[:2, :2] += cov
        P[2:, 2:] = cov * (f / n) ** 2 + 0.5 * np.eye(2)
        gap = d - 0.7 * moved
        penalty = (LOG_BUMP_NEAR if near else LOG_BUMP_FAR) - 0.5 * gap @ np.linalg.solve(S, gap)
        out.append(Guess(p=g.p + d, P=P, score=score - cost + penalty, **dict(fields, v=d / n * FRICTION)))
        return out

    @staticmethod
    def _wall_directions(z, half=4):
        """Direction of the straight walls in view, in the player's frame, from runs of columns that form a line."""
        x, y = z, z * WallMap.TANGENT
        i = np.arange(half, len(z) - half, 2)[:, None] + np.arange(-half, half + 1)
        px, py = x[i] - x[i].mean(1, keepdims=True), y[i] - y[i].mean(1, keepdims=True)
        xx, yy, xy = (px * px).mean(1), (py * py).mean(1), (px * py).mean(1)
        angle = 0.5 * np.arctan2(2 * xy, xx - yy)
        spread = np.sqrt(((xx - yy) / 2) ** 2 + xy**2)
        thin, long_ = (xx + yy) / 2 - spread, (xx + yy) / 2 + spread
        return angle[(thin < 0.003 * long_) & (x[i].max(1) < 1000)]

    def _square_up(self, g, slant):
        """DOOM levels are mostly drawn on right angles, so walls in view should run along the map's axes."""
        if len(slant) == 0:
            return g
        off = (slant + self.a0 + g.h * TURN + np.pi / 4) % (np.pi / 2) - np.pi / 4
        fit = np.log(0.35 + 0.65 * np.exp(-0.5 * (off / SQUARE_SPREAD) ** 2))
        return replace(g, score=g.score + fit.sum() / 9)

    def _match_walls(self, g, z, sd):
        """Slide the guess so the visible walls lie on the walls already mapped."""
        use = z < 1200
        if use.sum() < 10:
            return g
        rel = np.stack([z, z * self.map.TANGENT], 1)[use] @ rotation(self.a0 + g.h * TURN).T
        prior = np.linalg.inv(g.P[:2, :2])
        d, A = np.zeros(2), prior
        for i in range(5):
            r, G, ok = self.map.look(g.p + d + rel)
            size = np.linalg.norm(G, axis=1)
            ok &= (size > 0.3) & (np.abs(r) < self.map.REACH * 0.9)
            if ok.sum() < 10:
                return g
            G, r = G[ok] / size[ok][:, None], r[ok] / size[ok]
            s = np.sqrt(3.0**2 + (sd[use][ok] * np.abs((rel[ok] * G).sum(1))) ** 2)
            loose = np.sqrt((2 * s) ** 2 + (24 * 0.4**i) ** 2)
            w = 1 / (1 + (r / loose) ** 2) ** 2 / s**2 / MAP_SHARE  # neighbouring columns, and successive pictures, share errors
            A = (G * w[:, None]).T @ G + prior
            step = -np.linalg.solve(A, G.T @ (w * r) + prior @ d)
            d = d + step
            if i > 2 and np.abs(step).max() < 0.05:
                break
        cov = np.linalg.inv(A)
        miss = np.minimum((r / s) ** 2, 9).mean() * len(z) / 2 / MAP_SHARE
        gain = g.P[2:, :2] @ prior
        P = g.P.copy()
        P[:2, :2] = cov
        P[2:, 2:] += gain @ (cov - g.P[:2, :2]) @ gain.T
        P[2:, :2] = gain @ cov
        P[:2, 2:] = P[2:, :2].T
        return replace(g, p=g.p + d, v=g.v + gain @ d, P=P, score=g.score - miss - 0.5 * d @ prior @ d)

    def _prune(self, new):
        new.sort(key=lambda g: -g.score)
        kept = []
        for g in new:
            if g.score < new[0].score - 12 or len(kept) == self.beam:
                break
            if all((g.h, g.turning, g.down, g.queue) != (k.h, k.turning, k.down, k.queue) or np.hypot(*(g.p - k.p)) > 1.5 or np.hypot(*(g.v - k.v)) > 1.0 for k in kept):
                kept.append(g)
        top = kept[0].score
        return [replace(g, score=g.score - top) for g in kept]
