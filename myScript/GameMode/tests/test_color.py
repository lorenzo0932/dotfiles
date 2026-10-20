"""Regressione numerica di dominant_hsv (nuova float32 vs vecchia float64).

La vecchia implementazione e' copiata qui sotto: il test non dipende dal repo
dotfiles ne' da git. Se cambia l'algoritmo, questo test va aggiornato solo se
il cambiamento e' voluto.
"""
import colorsys
import unittest

import numpy as np

from support import import_portal

sp = None
CASES = []


def setUpModule():
    global sp, CASES
    sp = import_portal()
    rng = np.random.default_rng(1234)
    CASES = [
        ("rosso", np.tile([220, 20, 20], (180, 320, 1)).astype(np.uint8)),
        ("verde", np.tile([20, 220, 20], (180, 320, 1)).astype(np.uint8)),
        ("blu", np.tile([20, 20, 220], (180, 320, 1)).astype(np.uint8)),
        ("grigio", np.tile([128, 128, 128], (180, 320, 1)).astype(np.uint8)),
    ]
    bimodal = np.zeros((180, 320, 3), np.uint8)
    bimodal[:, :160] = [220, 60, 30]
    bimodal[:, 160:] = [30, 60, 220]
    CASES.append(("bimodale", bimodal))
    for i in range(6):
        CASES.append((f"random{i}",
                      rng.integers(0, 256, (180, 320, 3), dtype=np.uint8)))
    yy, xx = np.indices((180, 320))
    grad = np.stack([(xx * 255 // 320), (yy * 255 // 180),
                     ((xx + yy) * 255 // 500)], axis=-1).astype(np.uint8)
    CASES.append(("gradiente", grad))
    # bordo colorato: esercita la maschera EDGE_WEIGHT
    edge = np.zeros((180, 320, 3), np.uint8)
    edge[:12, :] = [230, 30, 30]
    edge[-12:, :] = [30, 30, 230]
    edge[:, :12] = [30, 230, 30]
    edge[:, -12:] = [230, 230, 30]
    CASES.append(("bordo", edge))


def old_dominant_hsv(rgb, st):
    """Copia fedele della versione float64 precedente (git main)."""
    edge_weight = sp.EDGE_WEIGHT
    edge_floor = sp.EDGE_FLOOR
    edge_power = sp.EDGE_POWER
    dominance = sp.DOMINANCE
    f = rgb.astype(np.float64) / 255.0
    r, g, b = f[..., 0], f[..., 1], f[..., 2]
    mx = np.maximum(np.maximum(r, g), b)
    mn = np.minimum(np.minimum(r, g), b)
    d = mx - mn
    hue = np.zeros_like(r)
    sat = np.zeros_like(r)
    m = d > 0
    if m.any():
        denom = np.where(mx[m] == 0, 1.0, mx[m])
        sat[m] = d[m] / denom
        hr = np.zeros_like(r)
        hr[m] = ((g[m] - b[m]) / d[m]) % 6
        hg = np.zeros_like(r)
        hg[m] = ((b[m] - r[m]) / d[m] + 2)
        hb = np.zeros_like(r)
        hb[m] = ((r[m] - g[m]) / d[m] + 4)
        hue[m] = np.where(mx[m] == r[m], hr[m],
                          np.where(mx[m] == g[m], hg[m], hb[m])) / 6.0
    val = mx
    energy = sat * val
    scene_v = float(val.mean())
    if energy.sum() < 0.012 * r.size:
        return None
    if edge_weight:
        h_frame, w_frame = r.shape
        if st["edge_mask_shape"] != (h_frame, w_frame):
            yy, xx = np.indices((h_frame, w_frame))
            dy = np.abs(yy - h_frame / 2.0) / (h_frame / 2.0)
            dx = np.abs(xx - w_frame / 2.0) / (w_frame / 2.0)
            dist = np.maximum(dx, dy)
            st["edge_mask"] = (edge_floor + (1.0 - edge_floor) *
                               (dist ** edge_power))
            st["edge_mask_shape"] = (h_frame, w_frame)
        energy = energy * st["edge_mask"]
    nbins = 18
    bi = (hue * nbins).astype(np.int64).ravel() % nbins
    bsum = np.bincount(bi, weights=energy.ravel(), minlength=nbins)
    best = int(np.argmax(bsum))
    if dominance > 1.0:
        ang = np.abs((np.arange(nbins) - best + nbins // 2) % nbins
                     - nbins // 2)
        rival = bsum[ang >= 4]
        if rival.size and rival.max() > bsum[best] / dominance:
            return None, scene_v
    dist = np.abs((np.arange(nbins) - best + nbins // 2) % nbins - nbins // 2)
    w = np.exp(-(dist ** 2) / (2 * 2.0 ** 2))
    theta = (np.arange(nbins) + 0.5) / nbins * 2.0 * np.pi
    sin_s = float(np.sum(bsum * w * np.sin(theta)))
    cos_s = float(np.sum(bsum * w * np.cos(theta)))
    th = (np.arctan2(sin_s, cos_s) % (2.0 * np.pi)) / (2.0 * np.pi)
    mbin = (hue * nbins).astype(np.int64).ravel() % nbins == best
    mbin = mbin.reshape(r.shape)
    r_m = float(r[mbin].mean())
    g_m = float(g[mbin].mean())
    b_m = float(b[mbin].mean())
    _, ts, _ = colorsys.rgb_to_hsv(max(0.0, min(1.0, r_m)),
                                   max(0.0, min(1.0, g_m)),
                                   max(0.0, min(1.0, b_m)))
    return th, ts, scene_v, f"h{int(th * 360)}"


class DominantHsvRegression(unittest.TestCase):
    def setUp(self):
        sp.s["edge_mask"] = None
        sp.s["edge_mask_shape"] = (0, 0)

    def assert_same(self, old, new, name):
        if old is None or new is None:
            self.assertIsNone(old, name)
            self.assertIsNone(new, name)
            return
        if old[0] is None or new[0] is None:
            self.assertIsNone(old[0], name)
            self.assertIsNone(new[0], name)
            self.assertAlmostEqual(old[1], new[1], places=5, msg=name)
            return
        for i, what in enumerate(("hue", "sat", "scene_v")):
            self.assertAlmostEqual(old[i], new[i], places=4,
                                   msg=f"{name}: {what}")

    def test_matches_old_implementation(self):
        for name, frame in CASES:
            with self.subTest(case=name):
                st = {"edge_mask": None, "edge_mask_shape": (0, 0)}
                old = old_dominant_hsv(frame, st)
                sp.s["edge_mask"] = None
                sp.s["edge_mask_shape"] = (0, 0)
                new = sp.dominant_hsv(frame)
                self.assert_same(old, new, name)

    def test_static_screen_is_skipped(self):
        self.assertIsNone(sp.dominant_hsv(np.zeros((180, 320, 3), np.uint8)))


if __name__ == "__main__":
    unittest.main()
