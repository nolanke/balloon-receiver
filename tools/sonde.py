"""Weather balloons (radiosondes) on 400 to 406 MHz.

The band is looked at in three parts, most often when they go up, see pause(): sonde/sonde_rx.c says where a signal is, dft_detect of radiosonde_auto_rx whether it is a balloon and of which maker. A balloon is then received until it is
gone: sonde_rx -> fsk_demod -> the decoder of its maker (third_party/radiosonde, GPL v3), which gives a line of JSON for each frame whose check sum is right. Several take turns; their decoders stay, as an RS41 tells its
calibration in 51 parts, a second each, and there is no temperature without it.
In the data folder: sonde.json, "on" and the balloons; the folder sonde, a file a flight, a line each STEP seconds: [time, lat, lon, m, m/s up, m/s along, degrees C, % humidity].
Standard library only."""
import collections, json, math, os, queue, re, subprocess, threading, time
import machine

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SOON, WITH, SELDOM = 300, 600, 1200                                     # s between two looks: when they go up, with one in the air, else
TURN, STEP, GONE, NEVER, SILENT = 40, 10, 240, 90, 12                   # s; GONE, NEVER: listened without a frame, after some or after none; SILENT: no samples
PARTS, WIDE, LOOK = (401100000, 403100000, 405000000), 2400000, 6       # Hz, samples/s, s
LOW, HIGH, BESIDE = 400050000, 406000000, 50000                         # BESIDE: the dongle's own direct current stays away from the balloon
NOW, FLIGHT, MOST = 60, 43200, 500                                      # s until it is no longer "now"; a number heard later than that flies again; balloons in the list
BY = 5                                                                  # kHz
FSK = "--cs16 -s".split()
# type: samples/s of the dongle, 1/n of them for the decoder, baud, options of fsk_demod, the decoder. Rates and options as radiosonde_auto_rx has them.
TYPES = {"RS41": (240000, 5, 4800, "-b -5000 -u 5000 --mask 5000 --nsym=300 -p 5", "rs41 --ptu2 --json --softin -i"),
         "DFM": (250000, 5, 2500, "-b -5000 -u 5000 -i", "dfm -vv --ecc --json --dist --auto --softin"),
         "M10": (240000, 5, 9600, "-b -10000 -u 10000 -p 5", "m10 --json --ptu -vvv --softin -i"),
         "LMS6": (240000, 5, 4800, "-b -10000 -u 10000", "lms6 --json --softin --vit2 -i"),
         "IMET5": (240000, 5, 4800, "-b -10000 -u 10000", "imet54 --ecc --json --softin -i --ptu"),
         "MRZ": (240000, 5, 2400, "-b -10000 -u 10000", "mrz --auto --json --softin --ptu"),
         "MEISEI": (240000, 5, 2400, "-b -15000 -u 15000", "meisei --softin --json --ptu --ecc"),
         "WXR301": (288000, 3, 4800, "-b -40000 -u 40000 --mask 50000", "wxr --softin -i --json"),
         "WXRPN9": (300000, 3, 5000, "-b -40000 -u 40000 --mask 50000", "wxr --softin -i --json --pn9"),
         "IMET4": (240000, 5, 0, "", "imet4 --iq 0.0 --lpIQ --dc - 48000 16 --json")}
SAID = (("RS41", "RS41"), ("DFM", "DFM"), ("M10", "M10"), ("M20", "M10"), ("IMET5", "IMET5"), ("IMET4", "IMET4"), ("IMET1", "IMET4"), ("LMS6", "LMS6"), ("MRZ", "MRZ"), ("MEISEI", "MEISEI"), ("WXR301", "WXR301"), ("WXRPN9", "WXRPN9"))
MAKERS = {"RS41": "Vaisala RS41", "DFM": "Graw DFM", "M10": "Meteomodem M10", "M20": "Meteomodem M20", "LMS": "Lockheed Martin LMS6", "IMET5": "InterMet iMet-54", "IMET": "InterMet iMet-4", "MRZ": "Meteo-Radiy MRZ", "MEISEI": "Meisei", "WXR301": "Weathex WxR-301D"}


def pause(now, following):
    """Seconds until the next look. They are for the weather at 00 and 12 UTC, go up some 45 minutes before that and are heard for up to two hours or so (SondeHub's list of the places)."""
    return WITH if following else SOON if (now / 3600 + 1) % 12 < 3 else SELDOM


def program(name):
    return os.path.join(ROOT, "build", "sonde_" + name + (".exe" if os.name == "nt" else ""))


def number(d, k):
    v = d.get(k)
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) else None


def way(a, b, height=0):
    """(km, degrees from north, degrees above the horizon) from a to b, height in m; the earth bends, the radio a little with it."""
    p, q, l = math.radians(a[0]), math.radians(b[0]), math.radians(b[1] - a[1])
    c = 2 * math.asin(math.sqrt(math.sin((q - p) / 2) ** 2 + math.cos(p) * math.cos(q) * math.sin(l / 2) ** 2))
    head = math.degrees(math.atan2(math.sin(l) * math.cos(q), math.cos(p) * math.sin(q) - math.sin(p) * math.cos(q) * math.cos(l))) % 360
    w = c * 3 / 4                                       # as if the earth had 4/3 of its radius
    r = 6371 * 4 / 3
    return 6371 * c, head, math.degrees(math.atan2((r + height / 1000) * math.cos(w) - r, (r + height / 1000) * math.sin(w))) if c else 90.0


def fault(d, last, now, here):
    """Why a frame cannot be true, or None. last: the balloon's entry before."""
    lat, lon, alt = number(d, "lat"), number(d, "lon"), number(d, "alt")
    if not re.fullmatch(r"[\w.-]{3,40}", str(d.get("id", ""))) or re.search(r"xxx|-0+$", str(d["id"]), re.I):
        return "no number"                              # M10 and DFM tell theirs in parts
    if None in (lat, lon, alt) or not (-90 <= lat <= 90 and -180 <= lon <= 180) or abs(lat) + abs(lon) < 0.01 or not -500 < alt < 50000:
        return "no place"
    if number(d, "sats") is not None and d["sats"] < 4:
        return "too few satellites"
    if here and way(here, (lat, lon))[0] > 900:
        return "beyond the horizon"
    if last and now - last["last"] < 900 and way((last["lat"], last["lon"]), (lat, lon))[0] > 5 + 0.15 * (now - last["last"]):
        return "a leap"
    return None


class Chain:
    """The decoder of one balloon. It stays while the dongle is elsewhere."""
    def __init__(self, hz, kind, told):
        self.hz, self.kind, self.quiet, self.frames, self.level, self.id = hz, kind, 0.0, 0, None, None
        self.rate, d, baud, how, reads = TYPES[kind]
        reads = reads.split()
        lines = [[program("rx"), "-r", str(self.rate), "-f", str(BESIDE), "-d", str(d)]]
        if baud:
            lines.append([program("fsk"), *FSK, *how.split(), "2", str(self.rate // d), str(baud), "-", "-"])
        lines.append([program(reads[0]), *reads[1:]])
        self.run, last = [], subprocess.PIPE
        for i, c in enumerate(lines):
            p = subprocess.Popen(c, stdin=last, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL if i else subprocess.PIPE, **machine.quiet())
            if i:
                last.close()                            # the program before notices if this one ends
            self.run.append(p)
            last = p.stdout
        threading.Thread(target=self._words, args=(told,), daemon=True).start()
        threading.Thread(target=self._levels, daemon=True).start()

    def _words(self, told):
        for x in self.run[-1].stdout:
            x = x.decode("utf-8", "replace").strip()
            if x.startswith("{"):
                told(self, x)

    def _levels(self):
        for x in self.run[0].stderr:
            m = re.match(rb"level (-?[\d.]+)", x)
            self.level = float(m[1]) if m else self.level

    def alive(self):
        return all(p.poll() is None for p in self.run)

    def end(self):
        try:
            self.run[0].stdin.close()
        except OSError:
            pass
        for p in self.run:
            try:
                p.wait(1)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait(3)


class Sonde:
    NAME = "sonde.json"

    def __init__(self, folder, here=None, clock=time):
        """here: [lat, lon] of the station's public locator, or None."""
        self.path, self.folder, self.here, self.clock, self.lock = os.path.join(folder, self.NAME), os.path.join(folder, "sonde"), here, clock, threading.Lock()
        self.on, self.list, self.chains = True, {}, []
        self.error = self.fault = self.doing = self.heard = None         # heard: [time, [[Hz, dB, type or None]]] of the last look
        self.after = self.next = self.saved = 0
        self.odd = collections.Counter()
        self.first = []                                 # kHz: a balloon there does not take turns with others while it is heard
        try:
            with open(self.path, encoding="utf-8") as f:
                d = json.load(f)
            self.on = d["on"] is not False
            self.list = {k: v for k, v in d["list"].items() if {"id", "type", "khz", "first", "last", "count", "lat", "lon", "alt", "top"} <= set(v)}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass

    def choose(self, on):
        """None, or why not."""
        self.on, self.next = on is True, 0
        return self.save()

    def save(self):
        with self.lock:
            for k in sorted(self.list, key=lambda k: self.list[k]["last"])[:-MOST]:
                del self.list[k]                        # the flight itself stays, a file of some 50 kB
            self.saved = self.clock.time()
            try:
                with open(self.path + ".new", "w", encoding="utf-8") as f:
                    json.dump({"on": self.on, "list": self.list}, f, ensure_ascii=False)
                os.replace(self.path + ".new", self.path)
            except OSError as e:
                return "It could not be saved: %s" % e
        return None

    def ready(self):
        """There is a balloon, or it is time to look for one."""
        return self.on and self.clock.time() >= self.after and (bool(self.chains) or self.clock.time() >= self.next)

    # ---- what a balloon says
    def message(self, d, khz, level=None):
        """A frame of a decoder, as a dict. True if it was believed."""
        now, name = self.clock.time(), str(d.get("id", ""))
        with self.lock:
            key = next((k for k, v in self.list.items() if v["id"] == name and now - v["last"] < FLIGHT), None)
            wrong = fault(d, self.list.get(key), now, self.here)
            if wrong:
                self.odd[name if wrong == "a leap" else wrong] += 1
                if wrong != "a leap" or self.odd[name] < 5:
                    return False                        # five of them: then the first place was the wrong one
            self.odd.pop(name, None)
            if not key:
                key = "%s_%s" % (time.strftime("%Y-%m-%d_%H%M", time.localtime(now)), re.sub(r"[^\w-]", "-", name))
                self.list[key] = {"id": name, "type": str(d.get("type", "?"))[:12], "first": now, "count": 0, "top": d["alt"], "at": 0}
            v = self.list[key]
            v.update(khz=round(khz, 1), last=now, count=v["count"] + 1, lat=d["lat"], lon=d["lon"], alt=round(d["alt"]), top=round(max(v["top"], d["alt"])), db=level)
            for a, b in (("up", "vel_v"), ("along", "vel_h"), ("to", "heading"), ("temp", "temp"), ("damp", "humidity"), ("hpa", "pressure"), ("volts", "batt"), ("sats", "sats")):
                x = number(d, b)
                v[a] = round(x, 1) if x is not None else v.get(a) if a in ("temp", "damp", "hpa", "volts") else None
            if d.get("subtype") and not str(d["subtype"]).startswith("0x"):
                v["sub"] = str(d["subtype"])[:20]
            if now - v["at"] >= STEP:
                v["at"] = now
                try:
                    os.makedirs(self.folder, exist_ok=True)
                    with open(os.path.join(self.folder, key + ".jsonl"), "a", encoding="utf-8") as f:
                        f.write(json.dumps([round(now), round(d["lat"], 5), round(d["lon"], 5), v["alt"], v["up"], v["along"], number(d, "temp"), number(d, "humidity")]) + "\n")
                    self.fault = None
                except OSError as e:
                    self.fault = "The flight is not being stored: %s" % e
        return True

    def told(self, chain, x):
        try:
            d = json.loads(x)
        except ValueError:
            return
        if isinstance(d, dict) and self.message(d, chain.hz / 1000, chain.level):
            chain.frames, chain.quiet, chain.id = chain.frames + 1, 0.0, str(d["id"])

    # ---- the dongle
    def receive(self, samples, free):
        """samples(hz, rate): the command that gives them; free(): the dongle is not wanted elsewhere. Until then, or until there is no balloon."""
        for n in ("rx", "find", "fsk", "rs41"):
            if not os.path.isfile(program(n)):
                raise RuntimeError("The balloon receiver is not built: python3 build.py")
        try:
            turn = 0
            while self.on and free():
                if self.clock.time() >= self.next:
                    if not self.search(samples, free):
                        break                           # wanted elsewhere: the look is made up for
                    self.next = self.clock.time() + pause(self.clock.time(), self.chains)
                if not self.chains:
                    break
                turn = (turn + 1) % len(self.chains)
                c = next((c for c in self.chains if any(abs(c.hz / 1000 - k) < BY for k in self.first) and c.frames and c.quiet < 60), self.chains[turn])
                self.follow(c, samples, lambda: self.on and free() and self.clock.time() < self.next)
                if c.quiet > (GONE if c.frames else NEVER) or not c.alive():
                    self.chains.remove(c)
                    c.end()
            self.error = None
        finally:
            self.doing = None
            if not self.on:
                self.end()
            self.save()

    def end(self):
        while self.chains:
            self.chains.pop().end()

    def _dongle(self, command, enough, go, take):
        """Gives take() the samples, as many bytes as enough (None: without end), while go(). True if it got them all."""
        a, q, said = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **machine.quiet()), queue.Queue(200), collections.deque(maxlen=10)
        tied = machine.together(a)                           # noqa: F841; it must not keep the dongle if this program is stopped
        over = threading.Event()

        def read():
            while not over.is_set():
                x = a.stdout.read1(65536)
                try:
                    q.put(x, timeout=SILENT)
                except queue.Full:
                    break
                if not x:
                    break

        def words():
            for x in a.stderr:
                said.append(x.decode("utf-8", "replace").strip())
        threads = [threading.Thread(target=f, daemon=True) for f in (read, words)]
        for t in threads:
            t.start()
        try:
            last, had = time.monotonic(), 0
            while go():
                try:
                    x = q.get(timeout=0.5)
                except queue.Empty:
                    if time.monotonic() - last > SILENT:
                        raise RuntimeError("The dongle stopped sending samples.")
                    continue
                if not x:
                    raise RuntimeError("The balloon receiver got no samples. " + " / ".join(list(said)[-3:]))
                last = time.monotonic()
                if enough is not None:
                    x = x[:enough - had]
                had += len(x)
                take(x)
                if enough is not None and had >= enough:
                    return True
            return False
        finally:
            over.set()
            a.terminate()
            try:
                a.wait(3)
            except subprocess.TimeoutExpired:
                a.kill()
                a.wait(3)

    def search(self, samples, free):
        """Looks at the whole band for balloons that are not received yet. False if the dongle was wanted meanwhile."""
        found = []
        for hz in PARTS:
            self.doing, b = "looking", bytearray()
            if not self._dongle(samples(hz, WIDE), WIDE * 2 * LOOK, lambda: self.on and free(), b.extend):
                return False
            p = subprocess.run([program("rx"), "-s", "-r", str(WIDE)], input=b, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=60, **machine.quiet())
            for x in p.stdout.decode().splitlines():
                at, db = hz + float(x.split()[1]), float(x.split()[2])
                mine = next((c for c in self.chains if abs(c.hz - at) < 6000), None)
                if not LOW <= at <= HIGH or any(abs(f[0] - at) < 6000 for f in found):
                    continue
                if not free():
                    return False
                kind, off = (mine.kind, 0) if mine else self.which(b, at - hz)
                found.append([round(at + off), db, kind])
                if kind in TYPES and not mine:
                    self.chains.append(Chain(round(at + off), kind, self.told))
        self.heard = [self.clock.time(), found]
        return True

    @staticmethod
    def which(b, hz):
        """(type, Hz beside it) of the signal there; (None, 0) if it is no balloon; a type not in TYPES is one that nothing here reads."""
        one = subprocess.run([program("rx"), "-r", str(WIDE), "-f", "%.0f" % hz, "-d", "50"], input=b, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=60, **machine.quiet()).stdout
        for wide in ("15", "32"):
            x = subprocess.run([program("find"), "-t", str(LOOK), "--iq", "--bw", wide, "--dc", "-", "48000", "16"], input=one, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=60, **machine.quiet()).stdout.decode("ascii", "replace")
            m = re.search(r"^\s*([\w-]+)\s*:\s*(-?[\d.]+)(?:\s*,\s*([+-]?[\d.]+)\s*Hz)?", x, re.M)
            if m:
                kind = next((k for n, k in SAID if n in m[1].upper().replace("-", "")), m[1])
                off = float(m[3] or 0)
                return kind, off if abs(off) < 5000 and not kind.startswith("WXR") else 0
        return None, 0

    def follow(self, c, samples, go):
        """One turn of one balloon; without end if it is the only one."""
        self.doing = c
        until = time.monotonic() + (TURN if c.quiet < TURN else TURN / 3) if len(self.chains) > 1 else None              # one that has faded gets less, so that the others get more

        def take(x):
            c.run[0].stdin.write(x)
            c.run[0].stdin.flush()
            c.quiet += len(x) / 2 / c.rate

        def on():
            if self.clock.time() - self.saved > 60:
                self.save()
            return go() and c.alive() and c.quiet <= (GONE if c.frames else NEVER) and (until is None or time.monotonic() < until)
        try:
            self._dongle(samples(c.hz - BESIDE, c.rate), None, on, take)
        except (BrokenPipeError, ValueError):           # its decoder has ended: receive() sees that
            pass

    # ---- the page
    def track(self, key, most=400):
        """[[time, lat, lon, m, m/s up, m/s along, degrees, %]] of a flight, the oldest first."""
        if key not in self.list:
            return []
        out = []
        try:
            with open(os.path.join(self.folder, key + ".jsonl"), encoding="utf-8") as f:
                for x in f:
                    try:
                        v = json.loads(x)
                        if len(v) == 8:
                            out.append(v)
                    except (ValueError, TypeError):
                        pass
        except OSError:
            return []
        n = max(1, math.ceil(len(out) / most))
        return out[:-1:n] + out[-1:]

    def shown(self):
        now, s = self.clock.time(), lambda t: time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t))        # noqa: E731
        with self.lock:
            out, doing = [], self.doing
            for key, v in sorted(self.list.items(), key=lambda x: -x[1]["last"])[:100]:
                d = {k: v.get(k) for k in ("id", "sub", "khz", "count", "lat", "lon", "alt", "top", "to", "temp", "damp", "hpa", "sats")}
                d.update(key=key, type=MAKERS.get(v["type"], v["type"]), time=s(v["last"]), first=s(v["first"]), now=now - v["last"] < NOW, up=v.get("up"), kmh=None if v.get("along") is None else round(v["along"] * 3.6))
                if self.here:
                    km, head, high = way(self.here, (v["lat"], v["lon"]), v["alt"])
                    d.update(km=round(km), head=round(head) % 360, high=round(high, 1))
                out.append(d)
            return {"on": self.on, "error": self.error or self.fault, "doing": "looking" if doing == "looking" else None if doing is None else {"khz": round(doing.hz / 1000, 1), "id": doing.id, "type": MAKERS.get(doing.kind, doing.kind)},
                    "following": len(self.chains), "looked": self.heard and s(self.heard[0]), "unread": sorted({f[2] for f in self.heard[1] if f[2] and f[2] not in TYPES}) if self.heard else [], "here": self.here, "list": out}
