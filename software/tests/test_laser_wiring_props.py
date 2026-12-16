"""[lasers] channels against an independent truth, with random laser sets, maps, levels and call orders (seeded).

Taken over from the independent review's scripts (board_prop.py, config_prop.py). The truth is written here from the
rules, never from ``channel_of`` / ``channel_scales`` / ``channel_families``: a laser is on the wire the map gives it,
else on its name's wire (first of a family v / h, second v2 / h2, a third none); it takes its own family's level times
its own brightness share; with a map no other wire is lit. A small fake board stands in for the firmware's EMIT (3
levels: the second lasers follow the first; 5 levels: each on its own; firmware before 1.2.0 refuses 5): no thread, no
port; everything above ``Pico._request`` is the real code.
"""
from __future__ import annotations

import random
from types import SimpleNamespace

from ohs.app.config import LasersConfig
from ohs.app.live import with_laser_scales
from ohs.devices.pico import Pico, PicoError, PicoParams, _pct
from ohs.server.devices import DeviceManager

WIRES = ("v", "h", "v2", "h2")
IDX = {"v": 0, "h": 1, "v2": 3, "h2": 4}  # EMIT order: v h d v2 h2


def _fam(n: str) -> int:
    return 0 if n.startswith("vertical") else 1


def _named(lines, n):
    mem = [m for m in lines if (m.startswith("vertical") or m.startswith("horizontal")) and _fam(m) == _fam(n)]
    if n not in mem:
        return None
    i, b = mem.index(n), ("v" if _fam(n) == 0 else "h")
    return b if i == 0 else (b + "2" if i == 1 else None)


def _truth(c: LasersConfig) -> dict:
    if c.channels and c.own_channels:
        return {n: c.channels.get(n, _named(c.lines, n)) for n in c.lines}
    return {n: _named(c.lines, n) for n in c.lines}


def _share(c: LasersConfig, n: str) -> float:
    return min(100.0, max(0.0, float(c.brightness.get(n, 100.0)))) / 100.0


# --------------------------------------------------------------------------- the setting alone
def test_random_settings_put_each_laser_on_the_wire_the_rules_give():
    pool = ["vertical", "horizontal", "vertical_2", "horizontal_2", "vertical_3", "horizontal_3"]
    bad: list = []
    seen = {"no map": 0, "map": 0, "refused": 0}
    for seed in range(1500):
        rng = random.Random(seed)
        lines = rng.sample(pool, rng.choice([2, 3, 4, 4, 5]))
        own = rng.random() < 0.85
        bright = {n: rng.choice([0.0, 10.0, 33.0, 50.0, 80.0, 100.0]) for n in lines if rng.random() < 0.6}
        kind = rng.choice(["none", "none", "part", "full", "dup", "junk", "ghost"])
        if kind == "none":
            chans: dict = {}
        elif kind == "part":
            pk = rng.sample(lines, rng.randint(1, min(4, len(lines))))
            chans = dict(zip(pk, rng.sample(WIRES, len(pk))))
        elif kind == "full":
            chans = dict(zip(lines, rng.sample(WIRES, 4)[:len(lines)]))
        elif kind == "dup":
            chans = {lines[0]: "h", lines[1]: "h"}
        elif kind == "junk":
            chans = {rng.choice(lines): rng.choice(["V", "x", "v3", "", None, 3])}
        else:
            chans = {"ghost": "v"}
        base = LasersConfig(lines=lines, own_channels=own, brightness=dict(bright))
        if base.problems():  # the laser set itself is refused: not about the map
            continue
        c = LasersConfig(lines=lines, own_channels=own, brightness=dict(bright), channels=dict(chans))
        of = [c.channel_of(n) for n in lines]
        if not chans:
            seen["no map"] += 1
            if (of, c.channel_scales(), c.channel_families(), c.wired()) != (
                    [base.channel_of(n) for n in lines], base.channel_scales(), base.channel_families(), False):
                bad.append(("no map differs from no setting", seed))
            continue
        if c.problems():
            seen["refused"] += 1
            if of != [_named(lines, n) for n in lines] or c.wired():
                bad.append(("a refused map moves a laser", seed, lines, chans, of))
            continue
        seen["map"] += 1
        if not own:
            bad.append(("a map accepted without own_channels", seed))
            continue
        truth = _truth(c)
        if of != [truth[n] for n in lines] or not c.wired():
            bad.append(("channel_of differs from the rules", seed, lines, chans, of))
        used = [w for w in truth.values() if w]
        if len(set(used)) != len(used):
            bad.append(("two lasers on one wire accepted", seed, lines, chans))
        scales, fams = c.channel_scales(), c.channel_families()
        for i, w in enumerate(WIRES):
            on = [n for n in lines if truth[n] == w]
            if abs(scales[i] - (_share(c, on[0]) if on else 0.0)) > 1e-9:
                bad.append(("share of wire", w, seed, lines, chans, scales))
            if fams[i] != (_fam(on[0]) if on else (0, 1, 0, 1)[i]):
                bad.append(("family of wire", w, seed, lines, chans, fams))
    assert min(seen.values()) > 50, seen
    assert bad == [], bad[:5]


# --------------------------------------------------------------------------- the board
class _Board(Pico):
    """The firmware's EMIT, in memory: 3 levels set V, H, dots and the second lasers follow; 5 set all five; firmware
    before 1.2.0 refuses 5. ``fault``: "drop" (the line never arrives) or "lost" (it arrives, its reply is lost)."""

    def __init__(self, version: str) -> None:
        super().__init__(PicoParams(), transport=object())
        self.hello = {"version": version}
        self._connected = True
        self.old = version < "1.2.0"
        self.duty = [0, 0, 0, 0, 0]
        self.fault: str | None = None
        self.five_to_old = 0

    def _request(self, cmd, expect, timeout=None, accept=None):
        if self.fault == "drop":
            self.fault = None
            raise TimeoutError("no reply (dropped)")
        vals = [max(0, min(100, int(x))) for x in cmd.split()[1:]]
        if len(vals) == 5 and self.old:
            self.five_to_old += 1
            return ("E EMIT bad args", 0.0, 0.0)
        self.duty = vals[:3] + vals[:2] if len(vals) == 3 else vals
        reply = "OK EMIT " + " ".join(str(x) for x in (self.duty[:3] if len(vals) == 3 else self.duty))
        if self.fault == "lost":
            self.fault = None
            raise TimeoutError("reply lost")
        return (reply, 0.0, 0.0)


def _config(rng, pool, own=None):
    lines = rng.sample(pool, rng.choice([2, 3, 4, 4, 5]))
    own = (rng.random() < 0.85) if own is None else own
    kind = rng.choice(["none", "part", "part", "full", "full"])
    bright = {n: float(rng.choice([0, 10, 33, 50, 80, 100])) for n in lines if rng.random() < 0.6}
    if kind == "none":
        ch: dict = {}
    elif kind == "part":
        pk = rng.sample(lines, rng.randint(1, min(4, len(lines))))
        ch = dict(zip(pk, rng.sample(WIRES, len(pk))))
    else:
        ch = dict(zip(lines, rng.sample(WIRES, 4)[:len(lines)]))
    return LasersConfig(lines=lines, own_channels=own, brightness=bright, channels=ch)


def _valid_config(rng, pool, own=None):
    c = _config(rng, pool, own)
    while c.problems():
        c = _config(rng, pool, own)
    return c


def _expect(c, lv, lh, d, names):
    tr, e = _truth(c), [0, 0, d, 0, 0]
    for n in c.lines:
        if tr[n] is not None and (names is None or n in names):
            e[IDX[tr[n]]] = _pct((lv if _fam(n) == 0 else lh) * _share(c, n))
    if not (c.channels or not c.own_channels or names is not None):  # no map: an unused wire follows its pair (as before)
        for w, f in (("v2", 0), ("h2", 1)):
            first = next((n for n in c.lines if _fam(n) == f), None)
            if w not in tr.values() and first:
                e[IDX[w]] = _pct((lv if f == 0 else lh) * _share(c, first))
    return e


POOL = ["vertical", "horizontal", "vertical_2", "horizontal_2", "vertical_3"]


def test_random_call_orders_light_only_the_wires_of_the_lasers_asked():
    bad: list = []
    for seed in range(120):
        rng = random.Random(seed)
        c = _valid_config(rng, POOL)
        b = _Board("1.4.0")
        with_laser_scales(b, SimpleNamespace(lasers=c))
        dm = object.__new__(DeviceManager)
        dm._conn = SimpleNamespace(pico=b)
        dm._notify = lambda *a, **k: None
        dm._on_change = lambda: None
        asked = None  # (lv, lh, d, names or None, only) the board should show
        for step in range(30):
            op = rng.choice(["all", "all", "only", "only", "off", "reconf", "reconf", "dots"])
            lv, lh, d = rng.choice([0, 20, 60, 100]), rng.choice([0, 30, 75, 100]), rng.choice([0, 0, 40])
            fault = rng.choice([None] * 6 + ["drop", "lost"])
            ctx = (seed, step, op, fault, c.lines, dict(c.channels), dict(c.brightness), c.own_channels)
            before = list(b.duty)
            if op != "reconf":
                names = only = None
                if op == "dots":
                    lv = lh = 0
                if op == "only":
                    names = set(rng.sample(c.lines, rng.randint(1, len(c.lines))))
                    only = tuple(c.channel_of(n) for n in names)
                    if None in only:
                        continue
                if op == "off":
                    lv = lh = d = 0
                b.fault = fault
                try:
                    b.set_emitters(lv, lh, d, only=only)
                    asked = None if op == "off" else (lv, lh, d, names, only)
                except TimeoutError:  # the board never saw it, or has exactly what was asked: nothing else
                    exp = [0] * 5 if op == "off" else _expect(c, lv, lh, d, names)
                    if c.own_channels and b.duty not in (before, exp):
                        bad.append(("after a failed write the board is neither as before nor as asked", ctx, b.duty))
                    b.fault = None
                    b.all_off()
                    asked = None
                    continue
            else:
                nc = _config(rng, POOL, own=c.own_channels if rng.random() < 0.5 else None)
                if nc.problems() or rng.random() < 0.3:
                    nc = LasersConfig(lines=list(c.lines), own_channels=c.own_channels, channels=dict(c.channels),
                                      brightness={n: float(rng.choice([20, 70, 100])) for n in c.lines})
                if nc.problems():
                    continue
                fam_before, wired_before = tuple(b.laser_families), b.laser_wired
                b.fault = fault
                dm.set_laser_scales(nc.channel_scales(), nc.channel_families(), nc.wired())
                b.fault = None
                c = nc
                lit = {i for i, x in enumerate(b.duty) if x and i != 2}
                rewired = tuple(b.laser_families) != fam_before or b.laser_wired != wired_before
                if fault:
                    if rewired and lit:
                        bad.append(("rewired, the write failed, lasers still lit", ctx, b.duty))
                    b.all_off()
                    asked = None
                    continue
                if asked is not None and asked[3] is not None:  # some lasers alone
                    if rewired:
                        if lit:
                            bad.append(("rewired while one laser at a time, something still lit", ctx, b.duty))
                        asked = None
                    else:  # the same wires as asked (one at a share of 0 may light now), each at its laser's level
                        if not lit <= {IDX[w] for w in asked[4]}:
                            bad.append(("one at a time: a new brightness lit another wire", ctx, asked[4], lit))
                        if c.own_channels:  # (shared wires: each pair at its first laser's share, not modelled)
                            exp = _expect(c, asked[0], asked[1], 0, None)
                            bad += [("one at a time: a wire's level", ctx, i, b.duty, exp)
                                    for i in lit if b.duty[i] != exp[i]]
                        continue
            if asked is None:
                if b.duty != [0] * 5:
                    bad.append(("expected every laser off", ctx, b.duty))
                continue
            if not c.own_channels:
                if asked[3] is None and (b.duty[3] != b.duty[0] or b.duty[4] != b.duty[1]):
                    bad.append(("pairs not equal", ctx, b.duty))
                continue
            exp = _expect(c, *asked[:4])
            if b.duty != exp:
                bad.append(("the board differs from the rules", ctx, asked, b.duty, exp))
        b.all_off()
        if b.duty != [0] * 5:
            bad.append(("the last off", seed, b.duty))
    assert bad == [], bad[:5]


def test_random_requests_to_old_firmware_never_light_a_wire_the_wiring_does_not_give():
    """Before 1.2.0 (pairs together): with a wiring every request that lights a laser is refused, nothing sent; without
    one the pairs are lit at their own family's level, as before; a 5-level EMIT is never sent."""
    bad: list = []
    seen = {"refused": 0, "lit": 0}
    for seed in range(150):
        rng = random.Random(seed)
        c = _valid_config(rng, POOL)
        b = _Board("1.1.0")
        with_laser_scales(b, SimpleNamespace(lasers=c))
        for _ in range(10):
            lv, lh = rng.choice([20, 60, 100]), rng.choice([30, 75, 100])
            names = None if rng.random() < 0.6 else {rng.choice(c.lines)}
            only = None if names is None else (c.channel_of(next(iter(names))),)
            if only and None in only:
                continue
            before = list(b.duty)
            ctx = (seed, c.lines, dict(c.channels), dict(c.brightness), c.own_channels, lv, lh, names)
            try:
                b.set_emitters(lv, lh, 0, only=only)
            except PicoError:
                seen["refused"] += 1
                if b.duty != before:
                    bad.append(("refused, but the board changed", ctx))
                continue
            seen["lit"] += 1
            if c.channels and c.own_channels and any(b.duty[i] for i in (0, 1, 3, 4)):  # a wiring: _valid_config
                bad.append(("old firmware lit a laser for a wiring", ctx, b.duty))
            d, fams = b.duty, c.channel_families()
            if d[0] != d[3] or d[1] != d[4]:
                bad.append(("pair unequal", ctx, d))
            if (d[0] and fams[0] != 0) or (d[1] and fams[1] != 1):
                bad.append(("a wire lit at the other family's level", ctx, d))
        b.all_off()
        if b.five_to_old:
            bad.append(("a 5-level EMIT went to old firmware", seed, b.five_to_old))
    assert min(seen.values()) > 50, seen
    assert bad == [], bad[:5]
