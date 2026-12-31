"""Compiled picture alignment for the position filter: it runs about 15 times per frame, too often for plain numpy to keep up."""

import numpy as np
from numba import njit


@njit(cache=True)
def _sample(img, i, j, fx, fy):
    return (img[i, j] * (1 - fx) + img[i, j + 1] * fx) * (1 - fy) + (img[i + 1, j] * (1 - fx) + img[i + 1, j + 1] * fx) * fy


@njit(cache=True)
def fit(here, forward, left, up, ref, gradx, grady, focal, share, prior, start, rounds):
    """Robust least squares for the motion (forward, left, up) that lines `here` up with `ref`. Returns motion, information, mismatch, and whether enough was in view."""
    rows, cols = here.shape
    m, scale = start.copy(), 10.0
    k = 1 / (share * scale**2)  # neighbouring pixels share errors
    H, cost = np.zeros((3, 3)), 0.0
    for _ in range(rounds):
        H, b = np.zeros((3, 3)), np.zeros(3)
        seen, misfit = 0, 0.0
        for c in range(cols):
            zr, lr = forward[c] + m[0], left[c] + m[1]
            if zr <= 8:
                continue
            x = 159.5 - focal * lr / zr
            if not 2 < x < 316:
                continue
            middle = abs(x - 160)
            j = int(x)
            fx = x - j
            for r in range(rows):
                if not -36 < up[r, c] < 32:
                    continue
                rise = up[r, c] + m[2]
                y = 84 - focal * rise / zr
                if not 2 < y < 130 or (y > 100 and middle < 45) or (y > 80 and middle < 24):  # the gun covers the last two
                    continue
                i = int(y)
                fy = y - i
                e = _sample(ref, i, j, fx, fy) - here[r, c]
                gx, gy = _sample(gradx, i, j, fx, fy), _sample(grady, i, j, fx, fy)
                w = 1 / (1 + (e / scale) ** 2)
                seen += 1
                misfit += 1 - w
                a0 = gx * focal * lr / zr**2 + gy * focal * rise / zr**2
                a1, a2 = -gx * focal / zr, -gy * focal / zr
                H[0, 0] += w * a0 * a0
                H[0, 1] += w * a0 * a1
                H[0, 2] += w * a0 * a2
                H[1, 1] += w * a1 * a1
                H[1, 2] += w * a1 * a2
                H[2, 2] += w * a2 * a2
                b[0] += w * a0 * e
                b[1] += w * a1 * e
                b[2] += w * a2 * e
        if seen < 60:
            return m, H, 0.0, False
        H[1, 0], H[2, 0], H[2, 1] = H[0, 1], H[0, 2], H[1, 2]
        H *= k
        cost = misfit / seen * rows * cols * k * scale**2 / 2
        step = -np.linalg.solve(H + prior, k * b + prior @ (m - start))
        m = m + np.minimum(np.maximum(step, -8), 8)
        if np.abs(step).max() < 0.05:
            break
    return m, H, cost, True
