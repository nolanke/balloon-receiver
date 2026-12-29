"""Tests of sonde/sonde_rx.c, tools/sonde.py and the decoders of third_party/radiosonde with a made-up balloon, an RS41; no dongle is opened. python3 build.py, then python3 tests/sonde_test.py."""
import array, json, math, os, random, struct, subprocess, sys, tempfile, threading, time, types
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tools")]
import balloons, sonde, sondehub                                  # noqa: E402

MASK = bytes.fromhex("96833e51b14908983205590ef944c6262160c2ea795d6da15469470cdce85cf1"
                     "f776827f0799a22c937c3063f5102e61d0bcb4b606aaf423786e3baebf7b4cc1")                    # as in rs41mod.c
SEND = """import sys, time
b, rate = open(sys.argv[1], 'rb').read(), int(sys.argv[2])
i = 0
while True:
    x = b[i:i + rate // 5]; i += len(x)
    if not x and len(sys.argv) > 3: sys.exit('gone')
    if not x: i = 0; continue
    sys.stdout.buffer.write(x); sys.stdout.buffer.flush(); time.sleep(0.02)
"""
EXP = [1]
while len(EXP) < 255:
    EXP.append(EXP[-1] << 1 ^ (0x11D if EXP[-1] & 128 else 0))
LOG = {v: i for i, v in enumerate(EXP)}


def times(a, b):
    return EXP[(LOG[a] + LOG[b]) % 255] if a and b else 0


def parity(message):
    """24 bytes, Reed-Solomon 255, 231; the lowest power first, as is the message."""
    g = [1]
    for i in range(24):
        g = [times(EXP[i], a) ^ b for a, b in zip(g + [0], [0] + g)]
    r = [0] * 24
    for m in reversed(message + [0] * (231 - len(message))):
        t = m ^ r[-1]
        r = [times(t, g[i]) ^ (r[i - 1] if i else 0) for i in range(24)]
    return r


def crc(b):
    r = 0xFFFF
    for x in b:
        r ^= x << 8
        for _ in range(8):
            r = (r << 1 ^ 0x1021 if r & 0x8000 else r << 1) & 0xFFFF
    return r


def rs41(number, n, lat, lon, alt):
    """A frame, 320 bytes: what rs41mod.c reads, and no temperature."""
    p, l, e2 = math.radians(lat), math.radians(lon), 0.00669437999014
    N = 6378137 / math.sqrt(1 - e2 * math.sin(p) ** 2)
    at = (N + alt) * math.cos(p) * math.cos(l), (N + alt) * math.cos(p) * math.sin(l), (N * (1 - e2) + alt) * math.sin(p)
    up = [5 * x for x in (math.cos(p) * math.cos(l), math.cos(p) * math.sin(l), math.sin(p))]
    f = bytearray([0x86, 0x35, 0xF4, 0x40, 0x93, 0xDF, 0x1A, 0x60]) + bytes(48) + b"\x0f"
    for kind, body in ((0x79, struct.pack("<H8sB", n, number.encode(), 27) + bytes(40 - 11)), (0x7A, bytes(42)), (0x7C, struct.pack("<HI", 2400, 172800000 + 1000 * n) + bytes(24)), (0x7D, bytes(89)),
                       (0x7B, struct.pack("<3i3hBBB", *(round(100 * x) for x in at), *(round(100 * x) for x in up), 9, 10, 15)), (0x76, bytes(17))):
        f += bytes([kind, len(body)]) + body + struct.pack("<H", crc(body))
    assert len(f) == 320
    f[8:32], f[32:56] = parity(list(f[56::2])), parity(list(f[57::2]))
    return bytes(x ^ MASK[i % 64] for i, x in enumerate(f))


def samples(frames, rate, hz, amp, rnd, noise=12.0, seconds=None, more=()):
    """cu8: 4800 baud, 2400 Hz to each side, a second for a frame; more: [(Hz, amplitude)], carriers."""
    n = int((seconds or len(frames)) * rate)
    pool = [rnd.gauss(0, noise) for _ in range(131072)]
    k = rnd.randrange(131072)
    out, ph, per = bytearray(2 * n), 0.0, rate / 4800
    bits = [[b >> i & 1 for b in f for i in range(8)] for f in frames]
    step, others = [2 * math.pi * (hz + d) / rate for d in (-2400, 2400)], [(2 * math.pi * h / rate, a) for h, a in more]
    for i in range(n):
        s, t = divmod(i, rate)
        j = int(t / per)
        w = bits[s][j] if j < 2560 else j & 1
        ph += step[w]
        a, b = amp * math.cos(ph), amp * math.sin(ph)
        for h, g in others:
            a += g * math.cos(h * i)
            b += g * math.sin(h * i)
        q = i * 2 + k + (i >> 15) * 77
        a, b = 127.9 + a + pool[q & 131071], 127.9 + b + pool[q + 1 & 131071]
        out[2 * i], out[2 * i + 1] = 0 if a < 0 else 255 if a > 255 else int(a), 0 if b < 0 else 255 if b > 255 else int(b)
    return bytes(out)


def main():
    ok, rnd = True, random.Random(5)

    def check(what, fine):
        nonlocal ok
        ok &= bool(fine)
        print("Balloons, %s: %s" % (what, "OK" if fine else "WRONG"), flush=True)
    if not all(os.path.isfile(sonde.program(n)) for n in ("rx", "find", "fsk", *(t[4].split()[0] for t in sonde.TYPES.values()))):
        print("Build it first: python3 build.py")
        return False
    km, head, high = sonde.way((53.0, -7.0), (54.0, -7.0), 10000)
    check("distance, direction, height above the horizon", abs(km - 111.2) < 0.2 and abs(head) < 0.1 and abs(high - 4.76) < 0.15 and abs(sonde.way((0, 0), (0, 1))[1] - 90) < 0.1 and sonde.way((53, -7), (58, 0), 1000)[2] < 0)
    at = lambda h, m: 1798416000 + h * 3600 + m * 60                                         # noqa: E731; a midnight, UTC
    check("looks most often when they go up", [sonde.pause(at(*x), []) for x in ((22, 59), (23, 0), (1, 59), (2, 0), (10, 59), (11, 1), (13, 59), (14, 1))] == [1200, 300, 300, 1200, 1200, 300, 300, 1200] and sonde.pause(at(23, 0), [1]) == 600)
    # what is believed
    good = {"type": "RS41", "id": "T1234567", "lat": 54.0, "lon": -5.0, "alt": 9000.0, "vel_v": 5.04, "vel_h": 20, "heading": 90, "sats": 9, "temp": -40.04, "humidity": 12.3, "subtype": "RS41-SG"}
    bad = [dict(good, lat=0.0, lon=0.0), dict(good, sats=3), dict(good, alt=60000), dict(good, id="xxx"), dict(good, id="D0-0000"), dict(good, lat=10.0), dict(good, lat=None), dict(good, lon=float("nan")), dict(good, id="../../x"), {}]
    now = [1.8e9]
    clock = types.SimpleNamespace(time=lambda: now[0], sleep=lambda s: None)
    with tempfile.TemporaryDirectory() as d:
        s = sonde.Sonde(d, [53.0, -7.0], clock)
        check("nothing that cannot be", not any(s.message(x, 403000) for x in bad) and s.list == {} and not os.path.exists(s.folder))
        for i in range(31):
            s.message(dict(good, alt=9000 + 5 * i, lon=-5 + i / 3000), 403000.04, -30.0)
            now[0] += 1
        x = s.shown()["list"][0]
        print(x)
        check("the balloon", x["id"] == "T1234567" and x["type"] == "Vaisala RS41" and x["count"] == 31 and x["alt"] == x["top"] == 9150 and x["up"] == 5.0 and x["kmh"] == 72 and x["temp"] == -40.0 and x["now"] and x["khz"] == 403000.0 and x["sub"] == "RS41-SG" and 170 < x["km"] < 175)
        check("its flight, a line each 10 s", [v[3] for v in s.track(x["key"])] == [9000, 9050, 9100, 9150] and s.track("../sonde") == [])
        check("a leap is not believed, unless it stays there", [s.message(dict(good, lat=56.0), 403000) for _ in range(6)] == [False] * 4 + [True] * 2)
        now[0] += 13 * 3600
        s.message(good, 403000)
        check("the same number a day later is another flight", len(s.list) == 2 and s.shown()["list"][1]["now"] is False)
        s.choose(False)
        t = sonde.Sonde(d, None, clock)
        check("kept, and off is remembered", len(t.list) == 2 and t.on is False and not t.ready() and "km" not in t.shown()["list"][0])
        open(s.path, "w").write('{"on": 3')
        check("a damaged file does not matter", sonde.Sonde(d).on and sonde.Sonde(d).list == {})
        check("much of a flight at once is thinned, with its end", (lambda k: (open(os.path.join(d, "sonde", k + ".jsonl"), "w").writelines("[%d, 54, -5, 1, 1, 1, 1, 1]\n" % i for i in range(5001)), t.track(k))[1])(next(iter(t.list)))[-1][0] == 5000)
    # the programs
    frames = [rs41("T7654321", 100 + i, 53.9 + i / 3000, -5.5, 12000 + 5 * i) for i in range(12)]
    near = samples(frames, 240000, sonde.BESIDE, 14, rnd)
    wide = samples(frames, sonde.WIDE, 400000, 5, rnd, seconds=2, more=[(-300000, 3)]) * 3
    p = subprocess.run([sonde.program("rx"), "-s", "-r", str(sonde.WIDE)], input=wide, stdout=subprocess.PIPE).stdout.decode().splitlines()
    print(p)
    at = [float(x.split()[1]) for x in p]
    check("both signals are found, and little else", len(at) <= 5 and sorted(round(x / 5000) for x in at[:2]) == [-60, 80])
    check("which is a balloon", sonde.Sonde.which(wide, 400000)[0] == "RS41" and sonde.Sonde.which(wide, -300000) == (None, 0) and sonde.Sonde.which(wide, 700000) == (None, 0))
    with tempfile.TemporaryDirectory() as d:
        put = lambda name, x: open(os.path.join(d, name), "wb").write(x)                    # noqa: E731
        empty = bytes(127 + (rnd.random() < 0.5) + (rnd.random() < 0.2) for _ in range(480000)) * 60
        put("send.py", SEND.encode()), put("near", near), put("wide", wide), put("empty", empty)
        asked, end = [], []

        def source(hz, rate):
            asked.append((hz, rate))
            return [sys.executable, os.path.join(d, "send.py"), os.path.join(d, ("wide" if hz == sonde.PARTS[1] else "empty") if rate == sonde.WIDE else "near" if rate == 240000 else "empty"), str(rate), *end]
        listing = "Found 2 device(s):\n  0:  A, B, SN: 00000001\n  1:  C, D, SN: 77777777\n"

        def no(*a):
            try:
                return balloons.index(*a) is None
            except RuntimeError:
                return True
        check("the dongle by its number, never a guess", balloons.index("00000001", listing) == 0 and balloons.index("77777777", listing) == 1 and balloons.index(None, listing[:47]) == 0 and no(None, listing) and no("5", listing) and no(None, ""))
        s, hub, stop, said = sonde.Sonde(d, [53.0, -7.0]), sondehub.Hub(d), threading.Event(), []
        s.report = hub.add
        t = threading.Thread(target=balloons.receive, args=(s, source, stop))
        u = threading.Thread(target=balloons.follow, args=(s, hub, stop, said.append, 1))
        u.start()
        t.start()
        until = time.monotonic() + 45
        while time.monotonic() < until and not (s.list and next(iter(s.list.values()))["count"] >= 6):
            time.sleep(0.3)
        x = s.shown()
        print(x, asked)
        v = x["list"][0] if x["list"] else {"id": None}
        check("found, followed and read", v["id"] == "T7654321" and abs(v["lat"] - 53.9) < 0.01 and 11990 < v["alt"] < 12100 and v["up"] == 5.0 and v["temp"] is None and x["following"] == 1 and x["doing"]["id"] == "T7654321" and
              [a[0] for a in asked[:3]] == list(sonde.PARTS) and abs(asked[3][0] + sonde.BESIDE - 403500000) < 2500)
        time.sleep(1.5)
        print("\n".join(said))
        check("said in words", any("Vaisala RS41 T7654321  403.500 MHz  53.9" in x for x in said) and sum("looked at the band: 1 received" in x for x in said) == 1)
        began, chain = time.monotonic(), s.chains[0]
        stop.set()
        t.join(8), u.join(8)
        check("ended: the dongle and the decoders are let go", not t.is_alive() and not u.is_alive() and time.monotonic() - began < 6 and s.chains == [] and not chain.alive() and sonde.Sonde(d).on and len(sonde.Sonde(d).list) == 1)
        end.append("x")
        put("wide", b""), put("empty", b"")
        stop.clear()
        s.next = 0
        t = threading.Thread(target=balloons.receive, args=(s, source, stop))
        t.start()
        time.sleep(4)
        n = len(asked)
        time.sleep(2)
        check("a dongle that ends: said, and not tried again at once", s.error and "no samples" in s.error and not s.ready() and len(asked) == n)
        stop.set()
        t.join(8)
    print("ALL PASSED" if ok else "SOME WRONG")
    return ok


if __name__ == "__main__":
    sys.exit(not main())
