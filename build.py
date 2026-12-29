"""Builds the receiver's programs into the folder build: ours, and the decoders of radiosonde_auto_rx, a program each. Needs gcc or clang, or the compiler in CC. python3 build.py"""
import os, shlex, shutil, subprocess, sys

ROOT = os.path.dirname(os.path.abspath(__file__))
T = "third_party/radiosonde/"
MOD = ["sonde/bytes.c", T + "demod_mod.c"]
JOBS = {"rx": ["sonde/sonde_rx.c"],
        "find": ["sonde/bytes.c", T + "dft_detect.c"],
        "fsk": ["sonde/bytes.c"] + [T + x + ".c" for x in ("fsk_demod", "fsk", "modem_stats", "kiss_fftr", "kiss_fft")],
        "rs41": MOD + [T + "rs41mod.c", T + "bch_ecc_mod.c"],
        "dfm": MOD + [T + "dfm09mod.c"],
        "m10": MOD + [T + "m10m20mod.c"],
        "imet54": MOD + [T + "imet54mod.c"],
        "lms6": MOD + [T + "lms6Xmod.c", T + "bch_ecc_mod.c"],
        "mrz": MOD + [T + "mp3h1mod.c"],
        "meisei": MOD + [T + "meisei100mod.c", T + "bch_ecc_mod.c"],
        "imet4": ["sonde/bytes.c", T + "imet4iq.c"],
        "wxr": ["sonde/bytes.c", T + "weathex301d.c"]}


def main():
    cc = shlex.split(os.environ.get("CC", ""), posix=os.name != "nt") or [c for c in ("gcc", "clang") if shutil.which(c)][:1]
    if not cc:
        sys.exit("No C compiler found. Install gcc or clang, or set CC.")
    os.makedirs(os.path.join(ROOT, "build"), exist_ok=True)
    for name, source in JOBS.items():
        how = ["-ffast-math", "-Wall", "-Wextra"] if name == "rx" else ["-w", "-I" + T, '-DVER_JSN_STR="1"']
        c = cc + ["-std=gnu99", "-O3"] + how + source + ["-o", os.path.join("build", "sonde_" + name + (".exe" if os.name == "nt" else ""))] + ([] if os.name == "nt" else ["-lm"])
        print(" ".join(c), flush=True)
        if subprocess.call(c, cwd=ROOT):
            sys.exit("The build of %s failed." % name)


if __name__ == "__main__":
    main()
