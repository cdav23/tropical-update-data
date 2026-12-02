# tropical-update-data

Data feed for the **Tropical Update** app on the Glance Dev Network (192x32 LED panels).

Built from the National Hurricane Center's public ATCF files (no key):

- **Model tracks** for each active Atlantic and East Pacific storm: the newest early-cycle runs NHC uses (GFS, UKMET, Canadian, HAFS-A/B, HWRF, HMON, Navy, GFS ensemble, consensus, and NHC's own forecast), and where each one brings the center ashore.
- **Forecast trend**: the landfall spot and peak wind in NHC's last six forecasts.
- **24-hour wind change**, to flag rapid intensification.
- **Season energy (ACE)** per basin against the 1991-2020 normal to date (from HURDAT2, `tools/climo.py`), plus every storm's track.

`model/build_feed.py` runs on GitHub Actions, triggered every 15 minutes. Each run checks NHC's storm list and file dates, and builds only when something changed, plus once each morning. The feed is published to the `feed` branch:

- https://raw.githubusercontent.com/cdav23/tropical-update-data/feed/feed.json
- https://cdn.jsdelivr.net/gh/cdav23/tropical-update-data@feed/feed.json (mirror)

Land mask and coastal towns: Natural Earth (public domain).
