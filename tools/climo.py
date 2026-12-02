"""Builds model/climo.json: normal ACE (1991-2020 average) per basin and the
share of it a normal season has reached by each day of the year, from NOAA's
HURDAT2 best tracks.

python climo.py   (downloads the two HURDAT2 files)
"""
import json
import urllib.request
from datetime import date
from pathlib import Path

FILES = {"AL": "https://www.nhc.noaa.gov/data/hurdat/hurdat2-1851-2025-092326.txt",
         "EP": "https://www.nhc.noaa.gov/data/hurdat/hurdat2-nepac-1949-2025-092926.txt"}
Y0, Y1 = 1991, 2020


def daily_ace(text, basin):
    by_year = {}
    sid = None
    for line in text.splitlines():
        f = [x.strip() for x in line.split(",")]
        if f[0][:2].isalpha():
            sid = f[0]
            continue
        if sid is None or not sid.startswith(basin):
            continue
        d, hm, st = f[0], f[1], f[3]
        y = int(d[:4])
        if y < Y0 or y > Y1 or hm not in ("0000", "0600", "1200", "1800"):
            continue
        kt = int(f[6])
        lon = float(f[5][:-1]) * (-1 if f[5].endswith("W") else 1)
        if st not in ("TS", "HU", "SS") or kt < 35:
            continue
        if basin == "EP" and lon < -140:
            continue  # Central Pacific
        doy = date(y, int(d[4:6]), int(d[6:8])).timetuple().tm_yday
        by_year.setdefault(y, [0.0] * 367)[doy] += kt * kt / 1e4
    return by_year


def main():
    out = {}
    for b, url in FILES.items():
        text = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "tropical-update-data"}), timeout=120).read().decode("latin-1")
        years = daily_ace(text, b)
        n = Y1 - Y0 + 1
        mean = [sum(years.get(y, [0.0] * 367)[k] for y in range(Y0, Y1 + 1)) / n for k in range(367)]
        total = sum(mean)
        run, share = 0.0, []
        for k in range(367):
            run += mean[k]
            share.append(round(run / total, 4))
        out[b] = {"normal": round(total, 1), "years": f"{Y0}-{Y1}", "share": share}
        print(b, round(total, 1), "Sep 1 share", share[244], "Oct 1", share[274])
    Path(__file__).resolve().parent.parent.joinpath("model", "climo.json").write_text(json.dumps(out, separators=(",", ":")), encoding="utf-8")


if __name__ == "__main__":
    main()
