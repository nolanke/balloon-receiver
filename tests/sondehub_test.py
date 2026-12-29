"""Tests of tools/sondehub.py against a made-up server on this computer; nothing is sent to SondeHub. python3 tests/sondehub_test.py"""
import gzip, http.server, json, os, sys, tempfile, threading, time, types
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "tools")]
import sonde, sondehub                                  # noqa: E402


def main():
    ok, got, answer, refuse = True, [], [200, b"^v^ Telemetry logged"], []

    def check(what, fine):
        nonlocal ok
        ok &= bool(fine)
        print("SondeHub, %s: %s" % (what, "OK" if fine else "WRONG"), flush=True)

    class Server(http.server.BaseHTTPRequestHandler):
        def do_PUT(self):
            b = self.rfile.read(int(self.headers["Content-Length"]))
            packed = self.headers.get("Content-Encoding") == "gzip"
            got.append((self.path, json.loads(gzip.decompress(b) if packed else b), dict(self.headers)))
            if packed == (self.path == "/listeners"):           # as the real one does
                answer[0] = 500
            self.send_response(answer[0] if self.path != "/listeners" or not refuse else 500)
            if answer[0] == 302:
                self.send_header("Location", "/elsewhere")
            self.send_header("Content-Length", str(len(answer[1])))
            self.end_headers()
            self.wfile.write(answer[1])

        def log_message(self, *a):
            pass
    web = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Server)
    threading.Thread(target=web.serve_forever, daemon=True).start()
    now = [1798500000.0]
    clock = types.SimpleNamespace(time=lambda: now[0], sleep=lambda s: None)
    said = lambda more=0: time.strftime("%Y-%m-%dT%H:%M:%S.250Z", time.gmtime(now[0] + 18 + more))          # noqa: E731
    frame = lambda **k: dict({"type": "RS41", "frame": 77, "id": "T1234567", "datetime": said(), "lat": 54.0, "lon": -5.0, "alt": 9000.5, "vel_v": 5.0, "vel_h": 20.0, "heading": 90.0, "sats": 9, "bt": 65535, "batt": 2.7,          # noqa: E731
                                 "temp": -40.0, "humidity": 12.0, "subtype": "RS41-SG", "tx_frequency": 403000, "ref_datetime": "GPS", "ref_position": "GPS", "version": "1"}, **k)
    with tempfile.TemporaryDirectory() as d:
        h = sondehub.Hub(d, "http://127.0.0.1:%d/" % web.server_port, clock)
        h.add(frame(), 403000)
        h.step()
        check("off until it is ticked", got == [] and not h.box and h.shown()["on"] is False)
        bad = [{"on": True}, {"on": True, "call": "A B"}, {"lat": 91, "lon": 0}, {"lat": 53.5}, {"lat": "?", "lon": 1}, {"lat": True, "lon": 1}, {"map": True}, {"alt": None}, {"alt": 99999}, {"email": "x"}, {"antenna": "a\nb"}, {"antenna": "x" * 101}, {"call": 5}, {"key": 1}, [], None]
        check("settings that are not right", all(h.choose(x) for x in bad) and h.conf == sondehub.FRESH and not os.path.exists(h.path))
        check("settings", h.choose({"on": True, "call": " n0call ", "antenna": "Vertical", "lat": 10.5, "lon": -20.25, "alt": 30}) is None and h.conf["call"] == "N0CALL" and sondehub.Hub(d).conf == h.conf)
        h.add(frame(), 403000.04)
        h.step()
        path, (x,), head = got[0]
        print(x)
        check("a frame", len(got) == 1 and path == "/sondes/telemetry" and x["serial"] == "T1234567" and (x["manufacturer"], x["type"], x["subtype"]) == ("Vaisala", "RS41", "RS41-SG") and x["datetime"] == said()[:-1] + "000Z" and x["frequency"] == 403.0 and
              x["tx_frequency"] == 403.0 and x["frame"] == 77 and x["temp"] == -40.0 and x["uploader_callsign"] == "N0CALL" and x["uploader_antenna"] == "Vertical" and "burst_timer" not in x and head["Content-Encoding"] == "gzip" and "GMT" in head["Date"])
        check("without the tick the place is told nowhere", "uploader_position" not in json.dumps(got) and "10.5" not in json.dumps(got))
        del got[:]
        check("the map", h.choose({"map": True, "email": "a@example.org"}) is None)
        h.add(frame(frame=78), 403000)
        h.step()
        h.step()
        check("the frames, then the station, once", [g[0] for g in got] == ["/sondes/telemetry", "/listeners"] and got[1][1]["uploader_position"] == got[0][1][0]["uploader_position"] == [10.5, -20.25, 30] and got[1][1]["uploader_contact_email"] == "a@example.org" and
              "example.org" not in json.dumps(got[0][1]) and h.shown()["sent"] == 2)
        refuse.append(1)
        h.told = 0
        h.add(frame(frame=79), 403000)
        try:
            h.step()
            said_no = ""
        except OSError as e:
            said_no = str(e)
        check("the station refused: the frames go all the same", "station" in said_no and h.shown()["sent"] == 3 and not h.box)
        refuse.clear()
        h.step()
        del got[:]
        for x in (frame(datetime=said(-600)), frame(datetime=said(900)), frame(datetime="junk"), frame(datetime="2026-13-45T00:00:00Z"), frame(encrypted=True), frame(type="IMET", id="IMET4-1"), frame(type="?"), frame(type="DFM", id="DFM")):
            h.add(x, 403000)
        check("not from a recording, nor what they cannot place", not h.box)
        for x in (frame(type="DFM", id="DFM-20012345", subtype="0xA:DFM17"), frame(type="M20", id="M20-812-2-12345", subtype="0x20"), frame(type="MEISEI", id="IMS100-99", subtype="IMS100"), frame(type="IMET5", id="IMET5-55", subtype="IMET54", datetime=said()[11:])):
            x.pop("frame")
            h.add(x, 402000)
        l = [p for _, p in h.box]
        print([(p["type"], p["serial"], p.get("subtype"), p["frame"], p["datetime"]) for p in l])
        check("other makers", [(p["type"], p["serial"], p.get("subtype")) for p in l] == [("DFM", "20012345", "DFM17"), ("M20", "812-2-12345", None), ("iMS-100", "99", None), ("iMet-5x", "55", "IMET54")] and all(p["frame"] == int(now[0] + 18) and p["datetime"][:19] == said()[:19] for p in l))

        def fails():
            try:
                h.step()
            except OSError as e:
                return str(e)
        answer[:] = 503, b"busy"
        check("their trouble: kept, in order", "503" in fails() and [p for _, p in h.box] == l)
        answer[:] = 302, b""
        check("goes nowhere else", "302" in fails() and got[-1][0] == "/sondes/telemetry" and not h.box)
        answer[:] = 202, json.dumps({"errors": [{"error_message": "z-check failed"}], "warnings": []}).encode()
        h.add(frame(), 403000), h.add(frame(frame=79), 403000)
        h.step()
        check("some not taken: said", h.shown()["error"].startswith("1 of 2 not taken: z-check") and h.shown()["sent"] == 4)
        h.add(frame(), 403000)
        now[0] += 700
        answer[:] = 200, b""
        n = len(got)
        h.step()
        check("too late: given up", len(got) == n and not h.box)
        answer[:] = 403, b"This software is unknown to us!"
        h.add(frame(frame=80), 403000)
        h.step()
        n = len(got)
        h.add(frame(frame=81), 403000)
        h.step()
        l = [json.loads(x) for f in os.listdir(h.folder) for x in open(os.path.join(h.folder, f), encoding="utf-8")]
        check("not approved: nothing more is sent, all is kept", len(got) == n and [x["frame"] for x in l] == [80, 81] and l[0]["uploader_callsign"] == "N0CALL" and h.shown()["blocked"] and "approved" in h.shown()["error"] and not h.state()["on"])
        now[0] += sondehub.REST + 1
        answer[:] = 200, b""
        h.add(frame(frame=82), 403000)
        h.step()
        check("tried again a day later", len(got) > n and not h.shown()["blocked"] and h.shown()["last"])
        web.shutdown()
        web.server_close()
        h.add(frame(), 403000)
        check("no server: kept", fails() and len(h.box) == 1)
        check("off: what waited is dropped", h.choose({"on": False}) is None and not h.box)
        s = sonde.Sonde(d, None, clock)
        s.report = lambda x, khz: got.append((x["frame"], khz))
        del got[:]
        s.message(frame(), 403000), s.message(frame(frame=78), 403000), s.message(frame(lat=0, lon=0), 403000)
        check("only what was believed, from the second one on", got == [(78, 403000)])
    print("ALL PASSED" if ok else "SOME WRONG")
    return ok


if __name__ == "__main__":
    sys.exit(not main())
