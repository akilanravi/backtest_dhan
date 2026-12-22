import numpy as np

import podcast as p
from test_all import market


def arr(*v):
    return np.array(v, float)


def test_step_stop_and_trail():
    O = arr(100, 100, 100); H = arr(105, 101, 101); L = arr(99, 80, 99)
    assert p.step_exit(O, H, L, O, 0, 3)[1:] == (85, "STOP")
    O = arr(100, 120, 120); H = arr(116, 121, 121); L = arr(99, 119, 90)        # +15% lifts the stop to 97.75
    j, px, why = p.step_exit(O, H, L, O, 0, 3)
    assert (j, round(px, 2), why) == (2, 97.75, "STOP")
    O = arr(100, 80, 80)                                                          # gap below the stop fills at the open
    assert p.step_exit(O, O, O, O, 0, 3)[1] == 80


def test_signals_never_see_the_future():
    spot, opts = market(days=12)
    daily = spot.groupby(spot.ts.dt.normalize()).agg(high=("high", "max"), low=("low", "min"), close=("close", "last")).rename_axis("date").reset_index()
    full = p.bars3(spot, daily)
    cut = 375 * 8 + 150
    part = p.bars3(spot[:cut], daily)
    a, b = p.signals(full), p.signals(part)
    for k in a:
        for x, y in zip(a[k], b[k]):
            assert (x[:len(part)] == y).all()
    t, _, n = p.run(full, opts.items())
    assert n == 12 and set(t.id) >= {"RND"}
    assert (t.out_min >= t.in_min).all() and np.allclose(t.gross - t.costs, t.net, atol=.02)
    for _, g in t.groupby(["id", "seed", "date"]):
        assert (g.in_min.to_numpy()[1:] > g.out_min.to_numpy()[:-1]).all()         # one position at a time
