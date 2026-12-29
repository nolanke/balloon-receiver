# Weather balloon receiver

Finds weather balloons (radiosondes) on 400 to 406 MHz with an RTL-SDR dongle, follows them, and stores each flight: position, height, speed, temperature and humidity. If you want, it sends them to [SondeHub](https://sondehub.org).

The decoders are those of [radiosonde_auto_rx](https://github.com/projecthorus/radiosonde_auto_rx), unchanged. The search, the tuning, the storage and the upload are written anew.

```
2026-01-01 12:00:10  Vaisala RS41 T1234567  403.000 MHz  54.0000 -5.0000  9150 m  +5.0 m/s  72 km/h  -40.0 °C  12 %  172 km away
```

(An example, not a real balloon.)

## State

- Real balloons received so far: **Vaisala RS41** only.
- Graw DFM, Meteomodem M10 and M20, Lockheed Martin LMS6, InterMet iMet-4 and iMet-54, Meteo-Radiy MRZ, Meisei and Weathex WxR-301D are built in, with the settings of radiosonde_auto_rx, but have not been tried on a real signal.
- **SondeHub has not approved this program yet**, and refuses what it sends. See below.
- Used on Windows. It is written for Linux too, but has not been run there yet.

If you want something that is proven, use radiosonde_auto_rx.

## What you need

- Python 3.9 or later. Nothing else to install for it.
- A C compiler: gcc or clang, or another one named in `CC`.
- An RTL-SDR dongle that nothing else is using, an antenna for 400 MHz, and the `rtl_sdr` program (or its full path in `RTL_SDR`).
- A clock that is right to a few seconds.

## Use

```
python3 build.py
python3 balloons.py
python3 balloons.py --serial 00000001 --gain 40 --here=53.0,-7.0
```

With several dongles you must say which one. `--here` is only for the distance and to leave out impossible positions.

Balloons go up about 45 minutes before 00 and 12 UTC, so the program looks at the band every 5 minutes from 23 to 02 and from 11 to 14 UTC, every 10 minutes while it receives one, and otherwise every 20. Several balloons take turns.

The folder `data` holds `sonde.json`, the list of balloons, and `sonde`, a file for each flight with a line every 10 s: time, latitude, longitude, height in m, m/s up, m/s along, °C, % humidity. Git ignores this folder.

## SondeHub

Off unless you turn it on, with a file `data/sondehub.json`:

```json
{"on": true, "call": "N0CALL", "antenna": "Vertical", "lat": 53.0, "lon": -7.0, "alt": 100, "map": false, "email": ""}
```

It sends your callsign, the text about your antenna and what the balloon said. Your position is sent only with `"map": true`. SondeHub publishes all of this. The email address is only for SondeHub's own people, and goes out only with the map.

SondeHub takes data only from programs that it [has checked](https://github.com/projecthorus/sondehub-infra/wiki/Sonde-Telemetry-Validation). When it refuses, the program sends nothing more for a day, and writes what it would have sent to `data/sonde/sondehub-DAY.jsonl`. It names itself `C6472-2m-monitor`, after the receiver that it comes from.

## How it works

| File | |
|---|---|
| `balloons.py` | the program: the dongle, and what you see |
| `tools/sonde.py` | looks at the band, follows the balloons, drops frames that cannot be true, stores the flights |
| `tools/sondehub.py` | the upload |
| `sonde/sonde_rx.c` | finds signals; brings one to the middle, at a lower sample rate |
| `third_party/radiosonde` | which balloon it is, demodulator, decoders |

`rtl_sdr` → `sonde_rx` → `fsk_demod` → the decoder of the maker → JSON, a line for each frame whose check sum is right.

## Tests

```
python3 tests/sonde_test.py
python3 tests/sondehub_test.py
```

They use a made-up balloon and a made-up server. No dongle is opened and nothing is sent.

## Licence

GPL, version 3: see `LICENSE`. The files in `third_party/radiosonde` keep their own licences, listed there. The code comes from my monitor of the 2m band.
