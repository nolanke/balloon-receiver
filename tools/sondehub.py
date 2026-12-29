"""Sends the weather balloons that tools/sonde.py hears to SondeHub (https://sondehub.org). Off until sondehub.json says otherwise.

sondehub.json in the data folder: {"on", "call", "lat", "lon", "alt", "antenna", "map", "email"}. What is sent: what the balloon said, its frequency, the time, the callsign, the text about the antenna, and, only with
"map", the place that the user typed; never one that this program knows from elsewhere. email: only for SondeHub's own people, by their word. All of it is public there but the address (CC BY-SA 2.0).
The interface: PUT https://api.v2.sondehub.org/sondes/telemetry, a list, gzip; /listeners, the station, not packed (else 500, seen on 2026-12-29); as radiosonde_auto_rx has it. No account.
They take nothing from a program that they have not checked (403; github.com/projecthorus/sondehub-infra/wiki/Sonde-Telemetry-Validation): then nothing more is sent for a day, and what would have been sent is
kept in the folder sonde, sondehub-DAY.jsonl, a line each: the sample that they ask for. Never use the name of another program to get in; the user writes to them.
A frame whose own time is not now is not sent: it would be from a recording, or a test. Standard library only."""
import calendar, collections, email.utils, gzip, json, math, os, re, threading, time, urllib.error, urllib.request

URL = "https://api.v2.sondehub.org/"
CLIENT = "C6472-2m-monitor", "1.0"
EACH, STATION, OLD, NOW, REST = 30, 6 * 3600, 600, 120, 86400        # s: between two parcels (they ask for 15 or more, 30 for DFM), between two words about the station, a frame is given up, its clock may be off (GPS is 18 s ahead); after a refusal
UNKNOWN = "SondeHub has not approved this program yet, so it takes nothing from it. What would be sent is kept as the sample that they ask for."
CALL = re.compile(r"[A-Z0-9][A-Z0-9/_-]{2,14}")
# type of the decoder: maker, name there, where the number begins: None: all of it
KINDS = {"RS41": ("Vaisala", "RS41", None), "DFM": ("Graw", "DFM", "-"), "M10": ("Meteomodem", "M10", 4), "M20": ("Meteomodem", "M20", 4), "LMS": ("Lockheed Martin", "LMS6-403", "-"), "IMET5": ("Intermet Systems", "iMet-5x", "-"),
         "MEISEI": ("Meisei", None, "-"), "MRZ": ("Meteo-Radiy", "MRZ", 4), "WXR301": ("Weathex", "WxR-301D", "-")}        # not iMet-4: it has no number of its own
SAME = ("frame", "lat", "lon", "alt", "vel_h", "vel_v", "heading", "sats", "batt", "ref_position", "ref_datetime", "rs41_mainboard")
FRESH = {"on": False, "call": "", "lat": None, "lon": None, "alt": 0, "antenna": "", "map": False, "email": ""}


def moment(text, now):
    """Seconds since 1970 of what a balloon says, or None. Some say only the time of day."""
    m = re.fullmatch(r"(?:(\d{4})-(\d\d)-(\d\d)T)?(\d\d):(\d\d):(\d\d(?:\.\d+)?)Z", str(text))
    if not m:
        return None
    t = int(m[4]) * 3600 + int(m[5]) * 60 + float(m[6])
    if m[1]:
        try:
            return calendar.timegm((int(m[1]), int(m[2]), int(m[3]), 0, 0, 0)) + t if 1 <= int(m[2]) <= 12 and 1 <= int(m[3]) <= 31 else None
        except ValueError:
            return None
    return min((now // 86400 * 86400 + t + 86400 * i for i in (-1, 0, 1)), key=lambda x: abs(x - now))


def iso(t):
    ms = round(t * 1000)
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(ms // 1000)) + ".%06dZ" % (ms % 1000 * 1000)


def parcel(d, khz, now, conf):
    """A frame as SondeHub wants it, or None: not one for them."""
    kind, name = KINDS.get(d.get("type")), str(d.get("id", ""))
    at = moment(d.get("datetime"), now)
    if not kind or d.get("encrypted") or at is None or abs(at - now) > NOW:
        return None
    serial = name if kind[2] is None else name[kind[2]:] if isinstance(kind[2], int) else name.partition("-")[2]
    if not serial:
        return None
    out = {"software_name": CLIENT[0], "software_version": CLIENT[1], "uploader_callsign": conf["call"], "time_received": iso(now), "datetime": iso(at), "manufacturer": kind[0], "type": kind[1], "serial": serial, "frequency": round(khz / 1000, 4)}
    sub = str(d.get("subtype", ""))
    if d["type"] == "MEISEI":
        out["type"] = {"IMS100": "iMS-100", "RS11G": "RS-11G"}.get(sub, sub)
    elif d["type"] == "DFM":
        m = re.search(r"DFM\d\d\w?|PS-?15", sub)
        out.update({"subtype": m[0]} if m else {})
    elif sub and not sub.startswith("0x"):
        out["subtype"] = sub
    out.update({k: d[k] for k in SAME if d.get(k) is not None})
    out.setdefault("frame", int(at))                    # some do not count theirs; seconds do as well
    if isinstance(d.get("temp"), (int, float)) and d["temp"] > -273:
        out["temp"] = d["temp"]
    out.update({k: d[k] for k in ("humidity", "pressure") if isinstance(d.get(k), (int, float)) and d[k] >= 0})
    for a, b, f in (("bt", "burst_timer", lambda x: x), ("aux", "xdata", str), ("rs41_mainboard_fw", "rs41_mainboard_fw", str), ("tx_frequency", "tx_frequency", lambda x: x / 1000)):
        if d.get(a) is not None and not (a == "bt" and d[a] == 65535):
            out[b] = f(d[a])
    if conf["antenna"]:
        out["uploader_antenna"] = conf["antenna"]
    if conf["map"]:
        out["uploader_position"] = [conf["lat"], conf["lon"], conf["alt"]]
    return out


class _Stay(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a):
        return None


class Hub:
    NAME = "sondehub.json"

    def __init__(self, folder, url=URL, clock=time):
        self.path, self.url, self.clock, self.lock = os.path.join(folder, self.NAME), url, clock, threading.Lock()
        self.conf, self.box = dict(FRESH), collections.deque(maxlen=3000)
        self.error, self.last, self.sent, self.day, self.told, self.new = None, None, 0, None, 0, threading.Event()
        self.folder, self.blocked = os.path.join(folder, "sonde"), 0                  # blocked: nothing is sent before then
        try:
            with open(self.path, encoding="utf-8") as f:
                d = json.load(f)
            if not self.wrong(d := {**FRESH, **{k: d[k] for k in FRESH if k in d}}):
                self.conf = d
        except (OSError, ValueError, TypeError):
            pass

    @staticmethod
    def wrong(d):
        """What is not right with settings, in words, or None."""
        num = lambda v, a, b: isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and a <= v <= b            # noqa: E731
        if type(d["on"]) is not bool or type(d["map"]) is not bool or not all(isinstance(d[k], str) and len(d[k]) <= 100 and d[k].isprintable() for k in ("call", "antenna", "email")):
            return "bad request"
        if (d["call"] or d["on"]) and not CALL.fullmatch(d["call"]):
            return "The callsign is not right."
        if d["email"] and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", d["email"]):
            return "The email address is not right."
        if (d["lat"] is None) != (d["lon"] is None) or d["lat"] is not None and not (num(d["lat"], -90, 90) and num(d["lon"], -180, 180)):
            return "The location is not right: degrees, such as 53.5 and -7.5."
        if not num(d["alt"], -500, 9000):
            return "The height is not right: metres above the sea."
        return "The map needs a location." if d["map"] and d["lat"] is None else None

    def choose(self, d):
        """New settings, all or some of them. None, or why not."""
        if not isinstance(d, dict) or not set(d) <= set(FRESH):
            return "bad request"
        d = {**self.conf, **{k: v.strip() if isinstance(v, str) else v for k, v in d.items()}}
        if isinstance(d["call"], str):
            d["call"] = d["call"].upper()
        why = self.wrong(d)
        if why:
            return why
        try:
            with open(self.path + ".new", "w", encoding="utf-8") as f:
                json.dump(d, f, ensure_ascii=False)
            os.replace(self.path + ".new", self.path)
        except OSError as e:
            return "It could not be saved: %s" % e
        with self.lock:
            self.conf, self.told, self.error, self.blocked = d, 0, None, 0
            if not d["on"]:
                self.box.clear()
        self.new.set()
        return None

    def add(self, d, khz):
        """A frame that sonde.py believes."""
        with self.lock:
            if self.conf["on"]:
                now = self.clock.time()
                p = parcel(d, khz, now, self.conf)
                if p:
                    self.box.append((now, p))

    def _put(self, what, data, pack=False):
        """The answer's status and text; OSError if there is none."""
        b, h = json.dumps(data).encode(), {"User-Agent": "/".join(CLIENT), "Content-Type": "application/json", "Date": email.utils.formatdate(usegmt=True)}
        q = urllib.request.Request(self.url + what, gzip.compress(b) if pack else b, {**h, "Content-Encoding": "gzip"} if pack else h, method="PUT")
        try:
            with urllib.request.build_opener(_Stay).open(q, timeout=20) as r:
                return r.status, r.read(100000).decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            return e.code, e.read(1000).decode("utf-8", "replace")

    def step(self):
        """Sends what there is."""
        now = self.clock.time()
        with self.lock:
            c = self.conf
            if not c["on"]:
                return
            ready = [x for x in self.box if now - x[0] < OLD]
            self.box.clear()
        if now < self.blocked:
            return self._keep(ready, now)
        if ready:
            self._frames(ready, now)
        if c["map"] and now >= self.blocked and now - self.told > STATION:
            s, text = self._put("listeners", {"software_name": CLIENT[0], "software_version": CLIENT[1], "uploader_callsign": c["call"], "uploader_position": [c["lat"], c["lon"], c["alt"]], "uploader_antenna": c["antenna"],
                                              **({"uploader_contact_email": c["email"]} if c["email"] else {}), "mobile": False})
            if s == 403:
                return self._refused([], now)
            if s != 200:
                raise OSError("The station was not taken: %d %s" % (s, text[:150]))
            self.told, self.error = now, self.error if ready else None

    def _frames(self, ready, now):
        try:
            s, text = self._put("sondes/telemetry", [p for _, p in ready], True)
        except OSError:
            self._back(ready)
            raise
        if s == 403:
            return self._refused(ready, now)
        if s == 429 or s >= 500:
            self._back(ready)
        if s >= 300:
            raise OSError("%d %s" % (s, text[:150]))
        bad = []
        if s in (201, 202):                             # some of them were not taken
            try:
                bad = [str(e.get("error_message", "?")) for e in json.loads(text).get("errors", [])]
            except (ValueError, AttributeError, TypeError):
                pass
        day = time.strftime("%Y-%m-%d", time.localtime(now))
        self.sent, self.day = (self.sent if self.day == day else 0) + max(0, len(ready) - len(bad)), day
        if len(bad) < len(ready):
            self.last = now
        self.error = "%d of %d not taken: %s" % (len(bad), len(ready), bad[0][:150]) if bad else None

    def _refused(self, ready, now):
        self.blocked, self.error = now + REST, UNKNOWN
        self._keep(ready, now)

    def _keep(self, ready, now):
        if ready:
            os.makedirs(self.folder, exist_ok=True)
            with open(os.path.join(self.folder, time.strftime("sondehub-%Y-%m-%d.jsonl", time.gmtime(now))), "a", encoding="utf-8") as f:
                f.writelines(json.dumps(p, ensure_ascii=False) + "\n" for _, p in ready)

    def _back(self, ready):
        with self.lock:
            if self.conf["on"]:
                self.box.extendleft(reversed(ready))

    def run(self):
        while True:
            try:
                self.step()
            except (OSError, ValueError) as e:          # urllib's are OSErrors
                self.error = str(e) or type(e).__name__
            self.new.wait(EACH if not self.error else 60)
            self.new.clear()

    def state(self):
        return {"on": self.conf["on"] and self.clock.time() >= self.blocked}               # a refusal is no trouble of ours

    def shown(self):
        now = self.clock.time()
        return dict(self.conf, blocked=now < self.blocked, error=self.error if self.conf["on"] else None, sent=self.sent if self.day == time.strftime("%Y-%m-%d", time.localtime(now)) else 0, last=self.last and time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(self.last)))
