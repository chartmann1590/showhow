"""Tell a change of light from a change of content.

Edited tutorials dim everything except the part they talk about, and dialogs dim the page behind them. Each
pixel then becomes darker or lighter by the same rule, and nothing on the screen has really changed.
"""
import numpy as np

STEP = 16  # difference in brightness that counts


def relit(old: np.ndarray, new: np.ndarray) -> np.ndarray:
    """The old grey picture as it would look in the light of the new one, or as it was when the light is the same."""
    a, b = old.astype(np.float32), new.astype(np.float32)
    moved = np.abs(b - a) > STEP
    if moved.mean() < 0.02:
        return old
    ys, xs = np.flatnonzero(moved.any(1)), np.flatnonzero(moved.any(0))
    if np.ptp(np.percentile(ys, [5, 95])) < 0.45 * a.shape[0] or np.ptp(np.percentile(xs, [5, 95])) < 0.45 * a.shape[1]:
        return old
    was, now = a[moved], b[moved]
    low, high = was <= np.median(was), was > np.median(was)
    gain, base = float(np.median(now) / max(1.0, np.median(was))), 0.0
    if low.any() and high.any():
        x0, x1, y0, y1 = (float(np.median(v)) for v in (was[low], was[high], now[low], now[high]))
        if x1 - x0 > 25:
            gain = (y1 - y0) / (x1 - x0)
            base = y0 - gain * x0
    if not 0.15 < gain < 6 or (np.abs(now - gain * was - base) < STEP).mean() < 0.8:
        return old
    lit = np.clip(gain * a + base, 0, 255)
    # A spotlight leaves part of the screen as it was.
    return np.where(np.abs(b - lit) < np.abs(b - a), lit, a).astype(old.dtype)
