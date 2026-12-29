"""Receives weather balloons (radiosondes) on 400 to 406 MHz with an RTL-SDR dongle. See README.md. Standard library only."""
import argparse, glob, os, re, shutil, subprocess, sys, threading, time
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "tools"))
import machine, sonde, sondehub                         # noqa: E402

ROOT = os.path.dirname(os.path.abspath(__file__))


def find_rtl():
    for p in [os.environ.get("RTL_SDR"), shutil.which("rtl_sdr")] + glob.glob(os.path.expanduser("~/Downloads/RTL-SDR/x64/rtl_sdr.exe")):
        if p and os.path.isfile(p):
            return p
    raise RuntimeError("rtl_sdr was not found. Install rtl-sdr, or set RTL_SDR to its full path.")


def index(serial, listing):
    """The dongle's number in what rtl_sdr says of itself. By the number, since rtl_sdr takes a serial number such as 00000001 for the number 1, which may be another dongle."""
    all_ = [(int(n), s) for n, s in re.findall(r"^\s*(\d+):.*SN:\s*(\S+)\s*$", listing, re.M)]
    found = [n for n, s in all_ if serial in (None, s)]
    if len(found) == 1:
        return found[0]
    if not all_:
        raise RuntimeError("No dongle is connected.")
    raise RuntimeError(("Say which dongle, with --serial: " if serial is None else "Not exactly one dongle has the serial number %s: " % serial) + ", ".join(s for _, s in all_))


def dongle(serial, gain):
    """samples(hz, rate) for Sonde.receive(): the command that gives them."""
    def samples(hz, rate):
        rtl = find_rtl()
        p = subprocess.run([rtl, "-d", "none-of-them", "-n", "2", "-"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=15, **machine.quiet())
        return [rtl, "-d", str(index(serial, p.stderr.decode("utf-8", "replace"))), "-f", str(hz), "-s", str(rate), "-g", "%g" % gain, "-"]
    return samples


def line(b):
    """A balloon of Sonde.shown() in words."""
    out = ["%s  %s %s  %.3f MHz  %.4f %.4f  %d m" % (b["time"], b["type"], b["id"], b["khz"] / 1000, b["lat"], b["lon"], b["alt"])]
    for k, how in (("up", "%+.1f m/s"), ("kmh", "%d km/h"), ("temp", "%.1f °C"), ("damp", "%.0f %%"), ("km", "%d km away")):
        if b.get(k) is not None:
            out.append(how % b[k])
    return "  ".join(out)


def receive(s, samples, stop):
    """Until stop is set."""
    while not stop.is_set():
        if s.ready():
            try:
                s.receive(samples, lambda: not stop.is_set())
            except (OSError, RuntimeError, subprocess.SubprocessError) as e:
                s.error, s.after = str(e) or type(e).__name__, time.time() + 60
        stop.wait(1)
    s.end()


def follow(s, hub, stop, say, each=10):
    """Tells what is new, a line for each balloon every so many seconds, until stop is set."""
    told, before = {}, {}
    while not stop.wait(0.5):
        x, h = s.shown(), hub.shown()
        for what, now in (("", x["error"]), ("SondeHub: ", h["error"])):
            if now and now != before.get(what):
                say(what + now)
            before[what] = now
        looked = x["looked"], x["following"]
        if x["looked"] and looked[0] != before.get("looked"):
            say("%s  looked at the band: %s" % (x["looked"], "%d received" % looked[1] if looked[1] else "no balloon"))
        before["looked"] = x["looked"]
        for b in x["list"]:
            if b["now"] and b["count"] != told.get(b["key"], (0, 0))[1] and time.monotonic() - told.get(b["key"], (-each, 0))[0] >= each:
                told[b["key"]] = time.monotonic(), b["count"]
                say(line(b))


def place(text):
    try:
        lat, lon = (float(x) for x in text.split(","))
        if -90 <= lat <= 90 and -180 <= lon <= 180:
            return [lat, lon]
    except ValueError:
        pass
    raise argparse.ArgumentTypeError("degrees, such as 53.0,-7.0")


def main():
    a = argparse.ArgumentParser(description="Receives weather balloons on 400 to 406 MHz with an RTL-SDR dongle.")
    a.add_argument("--serial", help="serial number of the dongle; needed if there are several")
    a.add_argument("--gain", type=float, default=40, help="dB (40)")
    a.add_argument("--here", type=place, metavar="LAT,LON", help="where you are, for the distance; it is not sent anywhere (write --here=LAT,LON)")
    a.add_argument("--data", default=os.path.join(ROOT, "data"), help="folder for the flights and the settings")
    o = a.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    os.makedirs(o.data, exist_ok=True)
    s, hub, stop = sonde.Sonde(o.data, o.here), sondehub.Hub(o.data), threading.Event()
    if os.path.exists(hub.path) and hub.conf == sondehub.FRESH:
        sys.exit("sondehub.json is not right: see README.md.")
    s.report = hub.add
    say = lambda x: print(x, flush=True)                # noqa: E731
    say("Upload to SondeHub: %s. Ctrl+C ends." % ("on, as " + hub.conf["call"] if hub.conf["on"] else "off"))
    threading.Thread(target=hub.run, daemon=True).start()
    t = threading.Thread(target=receive, args=(s, dongle(o.serial, o.gain), stop), daemon=True)
    t.start()
    try:
        follow(s, hub, stop, say)
    except KeyboardInterrupt:
        pass
    stop.set()
    t.join(20)


if __name__ == "__main__":
    main()
