"""Builds the Tropical Update feed (feed/feed.json) from the National
Hurricane Center's public ATCF files.

  storms  - for each active Atlantic / East Pacific storm:
            models  the newest early-cycle model tracks (0-120 h) and where
                    each brings the center ashore; spread = the two ends
            trend   the last six NHC forecasts: landfall spot/time and peak
            ri      wind change over the last 24 hours (best track)
  season  - per basin: accumulated cyclone energy (ACE) vs the 1991-2020
            normal to date, and every storm's track

Each run first reads NHC's storm list and the file dates, and does the full
build only when something changed or the day's first build after 6 AM
Eastern hasn't happened yet (--force always builds).

python build_feed.py [--force] [--raw DIR --at YYYYMMDDHH] [--out FILE]
--raw/--at replay a past moment from saved a-deck/b-deck files.
"""
import argparse
import calendar
import gzip
import json
import math
import re
import time
import urllib.error
import urllib.request
from email.utils import parsedate_to_datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
STATE = HERE / "state"
FEED = HERE.parent / "feed" / "feed.json"
MORNING_HOUR = 6
UA = {"User-Agent": "tropical-update-data (github.com/cdav23/tropical-update-data)"}
NHC = "https://www.nhc.noaa.gov/CurrentStorms.json"
ATCF = "https://ftp.nhc.noaa.gov/atcf/"
BASINS = {"al": "AL", "ep": "EP"}

# Early-cycle (time-adjusted) models NHC itself uses, with plain names.
MODELS = [("OFCL", "NHC"), ("TVCN", "CONSENSUS"), ("AVNI", "GFS"), ("UKXI", "UKMET"),
          ("CMCI", "CANADIAN"), ("HFAI", "HAFS-A"), ("HFBI", "HAFS-B"), ("HWFI", "HWRF"),
          ("HMNI", "HMON"), ("NVGI", "NAVY"), ("AEMI", "GFS ENSEMBLE")]
NAMED = ("TS", "HU", "SS")
TRACKED = ("TD", "TS", "HU", "SS", "SD")
CLIMO = json.loads((HERE / "climo.json").read_text(encoding="utf-8"))


# ---------- http ----------

def fetch(url, binary=False):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=90) as r:
        data = r.read()
    if url.endswith(".gz"):
        data = gzip.decompress(data)
    return data if binary else data.decode("utf-8", errors="replace")


def last_modified(url):
    req = urllib.request.Request(url, headers=UA, method="HEAD")
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.headers.get("Last-Modified", "")
    except Exception:
        return ""


def listing(url):
    # a folder that doesn't exist yet (this year's archive) is empty; any
    # other error stops the run so the last feed stays up
    try:
        return fetch(url)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return ""
        raise


# ---------- ATCF ----------

def coord(t):
    v = int(t[:-1]) / 10.0
    return -v if t[-1] in "SW" else v


def rows(text):
    for line in text.splitlines():
        f = [x.strip() for x in line.split(",")]
        if len(f) > 11 and f[6] and f[7] and f[6][:-1].isdigit() and f[7][:-1].isdigit():
            yield f


def best_track(text):
    out = {}
    for f in rows(text):
        out[f[2]] = {"t": f[2], "lat": coord(f[6]), "lon": coord(f[7]), "kt": int(f[8] or 0),
                     "ty": f[10], "name": f[27] if len(f) > 27 else ""}
    return [out[k] for k in sorted(out)]


def forecasts(text, at):
    """{model: {cycle: [[tau, lat, lon, kt], ...]}} issued by `at`."""
    names = {m for m, _ in MODELS}
    out = {}
    for f in rows(text):
        m, cyc = f[4], f[2]
        if m not in names or cyc > at:
            continue
        tau = int(f[5] or 0)
        if tau > 120:
            continue
        out.setdefault(m, {}).setdefault(cyc, {})[tau] = [tau, coord(f[6]), coord(f[7]), int(f[8] or 0)]
    return {m: {c: [p[k] for k in sorted(p)] for c, p in cy.items()} for m, cy in out.items()}


def cycle_unix(c):
    return calendar.timegm((int(c[:4]), int(c[4:6]), int(c[6:8]), int(c[8:10]), 0, 0))


def cycle_of(unix):
    return time.strftime("%Y%m%d%H", time.gmtime(unix))


# ---------- land and towns (same tables as the app) ----------

def load_land():
    s = (HERE / "land01.star").read_text(encoding="utf-8")
    body = s[s.index("LAND = [") + 8:]
    return [[int(x) for x in r.split(",") if x.strip()] for r in re.findall(r"\[([0-9,\s]*)\]", body)]


LAND = load_land()
TOWNS = [(a, b, int(c) / 100.0, int(d) / 100.0) for a, b, c, d in
         re.findall(r'\("([^"]+)", "([^"]+)", (-?\d+), (-?\d+)\)', (HERE / "coast_towns.star").read_text(encoding="utf-8"))]


def is_land(lon, lat):
    row = int((60.0 - lat) / 0.1)
    col = int((lon + 180.0) / 0.1)
    if row < 0 or row >= len(LAND) or col < 0 or col >= 1700:
        return False
    r = LAND[row]
    for i in range(0, len(r), 2):
        if col < r[i]:
            return False
        if col <= r[i + 1]:
            return True
    return False


def miles(la1, lo1, la2, lo2):
    p1, p2 = math.radians(la1), math.radians(la2)
    d = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lo2 - lo1) / 2) ** 2
    return 3958.8 * 2 * math.asin(math.sqrt(d))


def nearest_town(lat, lon):
    k = math.cos(math.radians(lat))
    return min(TOWNS, key=lambda t: (t[2] - lat) ** 2 + ((t[3] - lon) * k) ** 2)


def landfall(pts):
    """First water-to-land crossing of a forecast track, or None."""
    if not pts or is_land(pts[0][2], pts[0][1]):
        return None
    for a, b in zip(pts, pts[1:]):
        n = max(2, int(max(abs(b[1] - a[1]), abs(b[2] - a[2])) / 0.05))
        for k in range(1, n + 1):
            f = k / n
            la, lo = a[1] + (b[1] - a[1]) * f, a[2] + (b[2] - a[2]) * f
            if is_land(lo, la):
                t = nearest_town(la, lo)
                return {"tau": round(a[0] + (b[0] - a[0]) * f, 1), "lat": round(la, 2), "lon": round(lo, 2),
                        "town": t[0], "st": t[1]}
    return None


# ---------- one storm ----------

def storm_block(adeck, bdeck, at):
    bt = [x for x in best_track(bdeck) if x["t"] <= at]
    fc = forecasts(adeck, at)
    cycles = list(fc.get("OFCL", {})) or [c for m in fc.values() for c in m]
    if not cycles:
        return None
    cyc = max(cycles)
    models = []
    for m, label in MODELS:
        # Each model's newest run within 12 hours (UKMET and Canadian come
        # out every 12).
        runs = [c for c in fc.get(m, {}) if 0 <= cycle_unix(cyc) - cycle_unix(c) <= 12 * 3600 and len(fc[m][c]) >= 3]
        if not runs:
            continue
        c = max(runs)
        tr = fc[m][c]
        row = {"id": label, "cycle": c, "pts": [[p[0], round(p[1], 1), round(p[2], 1), p[3]] for p in tr]}
        lf = landfall(tr)
        if lf:
            row["landfall"] = {k: lf[k] for k in ("lat", "lon", "town", "st")}
        models.append(row)
    hits = [m["landfall"] for m in models if "landfall" in m]
    spread = None
    if len(hits) >= 2:
        w = min(hits, key=lambda h: h["lon"])
        e = max(hits, key=lambda h: h["lon"])
        spread = {"west": w["town"] + " " + w["st"], "east": e["town"] + " " + e["st"],
                  "miles": round(miles(w["lat"], w["lon"], e["lat"], e["lon"])), "hits": len(hits), "of": len(models)}
    trend = []
    for c in sorted(fc.get("OFCL", {}))[-6:]:
        tr = fc["OFCL"][c]
        later = [p[3] for p in tr if p[0] > 0]
        row = {"cycle": c, "peak_kt": max(later) if later else tr[0][3]}
        lf = landfall(tr)
        if lf:
            lf["when"] = cycle_unix(c) + int(lf["tau"] * 3600)
            row["landfall"] = lf
        trend.append(row)
    ri = {"kt": None, "from_kt": None, "kt24": None}
    if bt:
        now = bt[-1]
        old = next((x for x in bt if x["t"] == cycle_of(cycle_unix(now["t"]) - 86400)), None)
        ri = {"kt": now["kt"], "from_kt": old["kt"] if old else None, "kt24": now["kt"] - old["kt"] if old else None}
    return {"cycle": cyc, "models": models, "spread": spread, "trend": trend, "ri": ri}


# ---------- season ----------

def ace(track, basin):
    # East Pacific energy stops at 140W, like the normal it's compared with.
    return sum(p["kt"] ** 2 / 1e4 for p in track
               if p["t"][8:10] in ("00", "06", "12", "18") and p["ty"] in NAMED and p["kt"] >= 35
               and not (basin == "EP" and p["lon"] < -140))


def storm_name(tr):
    for x in reversed(tr):
        n = x["name"]
        if n and not n.startswith("GENESIS") and n not in ("INVEST", "NONAME", "UNNAMED") and not n.isdigit():
            return n
    return ""


def season_block(basin, year, decks, at):
    """basin 'AL'/'EP'; decks = list of b-deck texts for that season."""
    total, tracks = 0.0, []
    for text in decks:
        tr = [x for x in best_track(text) if x["t"] <= at]
        if not any(x["ty"] in NAMED and x["kt"] >= 35 for x in tr):
            continue
        total += ace(tr, basin)
        keep = [x for x in tr if x["t"][8:10] in ("00", "06", "12", "18") and x["ty"] in TRACKED]
        if not keep:
            continue
        tracks.append({"name": storm_name(tr), "peak": max(x["kt"] for x in keep),
                       "start": keep[0]["t"][:8], "end": keep[-1]["t"][:8],
                       "pts": [[round(x["lat"], 1), round(x["lon"], 1), x["kt"]] for x in keep]})
    cl = CLIMO[basin]
    at_year = int(at[:4])
    if year < at_year:
        share = 1.0
    else:
        doy = time.gmtime(cycle_unix(at)).tm_yday
        share = cl["share"][min(doy, 366)]
    normal = cl["normal"] * share
    tracks.sort(key=lambda t: t["start"])
    return {"year": year, "ace": round(total, 1), "normal": cl["normal"], "normal_to_date": round(normal, 1),
            "pct": round(100 * total / normal) if normal >= 1 else None, "tracks": tracks}


def season_decks(b, year):
    """B-deck texts for basin b ('al'/'ep') and year: the live folder, else
    the archive. Numbered storms only (invests 90-99 left out)."""
    pat = re.compile(rf"b{b}([0-8]\d){year}\.dat(\.gz)?")
    live = sorted(set(m.group(0) for m in pat.finditer(listing(ATCF + "btk/"))))
    names = [(ATCF + "btk/" + n) for n in live if not n.endswith(".gz")]
    if not names:
        arch = sorted(set(m.group(0) for m in pat.finditer(listing(f"{ATCF}archive/{year}/"))))
        names = [f"{ATCF}archive/{year}/{n}" for n in arch]
    return [fetch(u) for u in names]


# ---------- gate ----------

def active_storms():
    j = json.loads(fetch(NHC))
    out = []
    for s in j.get("activeStorms", []):
        sid = str(s.get("id", "")).lower()
        if sid[:2] in BASINS and len(sid) == 8:
            out.append({"id": sid, "updated": s.get("lastUpdate", "")})
    return out


def eastern_day_hour():
    # GitHub runs with TZ=America/New_York (see the workflow).
    t = time.localtime()
    return time.strftime("%Y-%m-%d", t), t.tm_hour


def gate(force, storms):
    sig = {}
    for s in storms:
        sig[s["id"]] = [s["updated"], last_modified(f"{ATCF}aid_public/a{s['id']}.dat.gz"),
                        last_modified(f"{ATCF}btk/b{s['id']}.dat")]
    try:
        saved = json.loads((STATE / "gate.json").read_text(encoding="utf-8"))
    except Exception:
        saved = {}
    day, hour = eastern_day_hour()
    new = {"storms": sig, "last_full": saved.get("last_full", "")}
    if force:
        return True, "forced", new
    if sig != saved.get("storms", {}):
        return True, "storm data changed", new
    if saved.get("last_full") != day and hour >= MORNING_HOUR:
        return True, "morning build", new
    return False, "nothing new", new


def write_state(g):
    STATE.mkdir(parents=True, exist_ok=True)
    (STATE / "gate.json").write_text(json.dumps(g, indent=1), encoding="utf-8")


# ---------- build ----------

def build_live(storms):
    at = cycle_of(time.time() + 3600 * 6)
    out = {}
    for s in storms:
        # a storm whose files can't be fetched stops the run (softfail keeps
        # the last feed, which still has it) rather than dropping out
        a = fetch(f"{ATCF}aid_public/a{s['id']}.dat.gz")
        b = fetch(f"{ATCF}btk/b{s['id']}.dat")
        blk = storm_block(a, b, at)
        if blk:
            out[s["id"].upper()] = blk
    season = {}
    year = time.gmtime().tm_year
    for b, key in BASINS.items():
        decks = season_decks(b, year)
        y = year
        if not decks:
            # Before this year's first storm: last season.
            y = year - 1
            decks = season_decks(b, y)
        season[key] = season_block(key, y, decks, at)
    return out, season


def build_replay(raw, at):
    raw = Path(raw)
    out = {}
    for a in sorted(raw.glob("a*.dat")):
        sid = a.stem[1:]
        b = raw / f"b{sid}.dat"
        if b.exists():
            blk = storm_block(a.read_text(encoding="utf-8", errors="replace"), b.read_text(encoding="utf-8", errors="replace"), at)
            if blk and any(x["t"] <= at for x in best_track(b.read_text(encoding="utf-8", errors="replace"))):
                out[sid.upper()] = blk
    season = {}
    for b, key in BASINS.items():
        decks = [p.read_text(encoding="utf-8", errors="replace") for p in sorted(raw.glob(f"b{b}*.dat"))]
        season[key] = season_block(key, int(at[:4]), decks, at)
    return out, season


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--raw")
    ap.add_argument("--at")
    ap.add_argument("--out", default=str(FEED))
    args = ap.parse_args()
    t0 = time.time()
    g = None
    if args.raw:
        storms, season = build_replay(args.raw, args.at)
    else:
        active = active_storms()
        ok, why, g = gate(args.force, active)
        print("gate:", why, "-", len(active), "active")
        if not ok:
            write_state(g)
            print("BUILD=0")
            return
        storms, season = build_live(active)
    out = {"v": 1, "updated": time.strftime("%Y-%m-%dT%H:%M%z"), "storms": storms, "season": season}
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(out, separators=(",", ":")), encoding="utf-8")
    if g is not None:
        g["last_full"] = eastern_day_hour()[0]
        write_state(g)
    print(f"built {len(storms)} storm(s), {Path(args.out).stat().st_size} bytes in {time.time() - t0:.0f} s")
    print("BUILD=1")


if __name__ == "__main__":
    import softfail
    softfail.run(main, keep=[STATE], marker=STATE / "source_down.json")
