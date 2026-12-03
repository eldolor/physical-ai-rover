import numpy as np
from world.interface import CELL_FREE, CELL_OCCUPIED

def _row_chords(A, O):
    h, w = A.shape
    pa = np.zeros((h, w + 2), bool); pa[:, 1:-1] = A
    po = np.zeros((h, w + 2), bool); po[:, 1:-1] = O
    start = pa[:, 1:-1] & ~pa[:, :-2]
    end = pa[:, 1:-1] & ~pa[:, 2:]
    js, is_ = np.nonzero(start); je, ie = np.nonzero(end)
    val = np.where(po[js, is_] & po[je, ie + 2], (ie - is_ + 1).astype(float), np.inf)
    sid = np.cumsum(start.ravel()).reshape(h, w)
    R = np.full((h, w), np.inf)
    R[A] = val[sid[A] - 1]
    return R

def _jambs(A, O, wall):
    # per free cell on a bounded run along rows: both jambs continue as wall >= `wall` cells beyond the run
    h, w = A.shape
    pa = np.zeros((h, w + 2), bool); pa[:, 1:-1] = A
    po = np.zeros((h, w + 2 + 2 * wall), bool); po[:, 1:w + 1] = O[:, :]  # not used
    start = pa[:, 1:-1] & ~pa[:, :-2]; end = pa[:, 1:-1] & ~pa[:, 2:]
    js, is_ = np.nonzero(start); je, ie = np.nonzero(end)
    ok = np.ones(len(js), bool)
    for k in range(1, wall + 1):
        l = is_ - k; r = ie + k
        ok &= (l >= 0) & (r < w)
        l = np.clip(l, 0, w - 1); r = np.clip(r, 0, w - 1)
        ok &= O[js, l] & O[je, r]
    sid = np.cumsum(start.ravel()).reshape(h, w)
    R = np.zeros((h, w), bool); R[A] = ok[sid[A] - 1]
    return R

def door_mask(free, occ, res, max_door_m=1.05, depth_m=0.45, wall_m=0.0):
    hz = _row_chords(free, occ)
    vt = _row_chords(free.T, occ.T).T
    maxc = max_door_m / res
    dep = max(1, int(round(depth_m / res)))
    h, w = free.shape
    def opens(ch, dj, di):
        out = np.ones((h, w), bool)
        for s in (1, -1):
            found = np.zeros((h, w), bool); alive = np.ones((h, w), bool)
            for k in range(1, dep + 1):
                oj, oi = s * dj * k, s * di * k
                f = np.zeros((h, w), bool); c = np.zeros((h, w))
                ys = slice(max(0, -oj), h - max(0, oj)); xs = slice(max(0, -oi), w - max(0, oi))
                yt = slice(max(0, oj), h - max(0, -oj) if max(0, -oj) else h); xt = slice(max(0, oi), w - max(0, -oi) if max(0, -oi) else w)
                f[ys, xs] = free[yt, xt]; c[ys, xs] = ch[yt, xt]
                alive &= f
                found |= alive & (c > maxc)
            out &= found
        return out
    if wall_m > 0:
        wk = max(1, int(round(wall_m / res)))
        jh = _jambs(free, occ, wk); jv = _jambs(free.T, occ.T, wk).T
    else:
        jh = jv = np.ones((h, w), bool)
    door = free & (((vt <= maxc) & jv & opens(vt, 0, 1)) | ((hz <= maxc) & jh & opens(hz, 1, 0)))
    return door
