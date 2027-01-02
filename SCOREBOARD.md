# Gul Bil scoreboard

Live map: **https://turbolego.github.io/gul-bil-bluesky/**

A map of Norway showing where the Yellow Car Bot (`@gulbilbot.bsky.social`) posted yellow cars, with a count per public road webcam, a leaderboard, and the full 929-camera network available as a toggle.

For the one-time 725-post OCR backfill, see [BACKFILL_OCR.md](BACKFILL_OCR.md).

## Data coverage — read this first

The scoreboard contains **105 posts mapped to 53 cameras**, from **4 October 2026 to 30 December 2026**:

- **100 posts** are the newest 100 Bluesky posts from the account (the `searchPosts` API returns a newest-first page of 100; cursor pagination is rejected with HTTP 403 in this environment).
- **5 posts** are from 4–6 October 2026 and come from GitHub Actions run logs only; they are older than the newest-100 Bluesky page but still inside the log/artifact retention window.
- The account reports **725 posts total**. The remaining ~620 posts predate 4 October 2026; their Bluesky records are behind the API's 100-result window and their Action logs/artifacts have expired, so they cannot be matched to cameras with the available data.

This is therefore **all posts that could be recovered and matched**, not the full 725-post history since 2025. The map and leaderboard counts are exact for the 105 included posts; they are not a full-account ranking.

To close the gap going forward, the bot should record the webcam ID with each post (for example, a JSONL/artifact written in the same workflow run). The current bot posts the image but not the camera ID, so older posts cannot be reverse-mapped reliably.

## Map markers vs. yellow counts

The map's base marker layer is all 929 Statens vegvesen cameras in `data/map_markers.geojson`. That file is committed to the repository and refreshed by `.github/workflows/update-map-markers.yml` (weekly/manual) from the OGC API. The site loads it as a static file and makes no Bluesky API calls.

Yellow counts are a separate overlay in `data/yellow_cars.geojson`, derived from the committed `data/posts.json`; the page still makes no runtime Bluesky calls. The 105-post coverage caveat applies to the yellow overlay, not to the 929-marker list.

## How the data was built

1. **Bluesky posts** — `app.bsky.feed.searchPosts?q="GUL BIL"&author=gulbilbot.bsky.social&since=2025-07-01&limit=100` returns the 100 newest posts (each with `createdAt` and an image embed).
2. **Bot runs** — GitHub Actions run logs/artifacts were parsed for "posted yellow car" events. Each event carries the timestamp and the downloaded webcam index. The index maps to a camera by 1-based line number in `valid_webcam_ids.txt` (`urls[i-1].split('/')[-1]`).
3. **Matching** — post times were joined to log events within a few seconds. 105 events were recovered, all with a camera; 100 of them match a Bluesky record, and 5 are log-only.
4. **Webcam locations** — Statens vegvesen's OGC API Features collection `datex_3_1:CctvSimple` exposes one point feature per camera with `cameraId`, coordinates, place/road/county, and the still-image URL. That POINT geometry is the physical location. The image endpoint (`kamera.atlas.vegvesen.no/api/images/<id>`) returns a JPEG but carries no GPS/EXIF location, so the OGC feature is the source of truth. The workflow writes the full marker set to `data/map_markers.geojson`.
5. **Per-webcam files** — every one of the 929 OGC cameras has a JSON file in `webcams/`. These are rewritten when core metadata changes, and removed if a camera disappears.

## Files

| Path | Purpose |
|---|---|
| `index.html` | Scoreboard: Leaflet map, dark mode, leaderboard, filters, all-camera toggle |
| `data/posts.json` | The 105 posts: URI, camera, timestamp, run ID, log index, source |
| `data/yellow_cars.geojson` | 53 cameras with post counts, first/last post, place/road/county, coordinates |
| `data/map_markers.geojson` | All 929 camera markers with metadata and POINT geometry; committed and refreshed by Actions from the OGC API (no Bluesky) |
| `data/meta.json` | Counts, date range, sources, coverage note |
| `webcams/<cameraId>.json` | One metadata file per webcam (929 files); rewritten when core metadata changes |
| `scripts/fetch_webcam_metadata.py` | Refreshes `data/map_markers.geojson` (and changed per-camera files) from the OGC API |
| `scripts/build_scoreboard_data.py` | Builds `data/yellow_cars.geojson` and `data/meta.json` from `data/posts.json` + `data/map_markers.geojson` |
| `scripts/validate_scoreboard_data.py` | Checks the data contract (counts, markers, per-camera files, meta) |
| `.github/workflows/update-map-markers.yml` | Weekly/manual workflow: fetch markers, rebuild, validate, commit/push |

## Top cameras (105 posts)

| Posts | Camera | Place | Road | County |
|---:|---|---|---|---|---
| 9 | `1229009_2` | Lagunen | R580 | 46 |
| 9 | `3000662_1` | Holsbru | F53 | 46 |
| 7 | `0629020_1` | Bjøberg bom | R52 | 33 |
| 7 | `3000881_1` | Vikeså døgnhvileplass | E39 | 11 |
| 6 | `3000805_1` | Storjord døgnhvileplass | E6 | 18 |
| 6 | `3000930_1` | Buktamoen døgnhvileplass | RV99425 | 55 |
| 4 | `3000759_1` | Dale døgnhvileplass | E16 | 46 |
| 4 | `3000626_1` | Fauske døgnhvileplass | E6 | 18 |
| 3 | `3000615_1` | Moskenes ferjekai | E10 | 18 |
| 2 | `3000622_1` | Røst ferjekai | F80 | 18 |

Several additional cameras have 2 posts; the leaderboard shows all 53.

The count is **posts** (one per yellow-car post published by the bot), not unique cars or unique days. A camera can appear multiple times across the window.

## Refresh

The map marker list is static repository data: `data/map_markers.geojson` is refreshed by `.github/workflows/update-map-markers.yml` (weekly Mondays 04:00 UTC or manual) from the Vegvesen OGC API. The workflow rebuilds the yellow counts/meta, validates the contract, and commits/pushes only when something changed. It does not call Bluesky for markers.

Local equivalent:

```bash
python3 scripts/fetch_webcam_metadata.py
python3 scripts/build_scoreboard_data.py
python3 scripts/validate_scoreboard_data.py \
  --data-dir data --webcams-dir webcams \
  --min-lat 54 --max-lat 72 --min-lon 3 --max-lon 32
```

`data/posts.json` is the curated post list. Refreshing it requires re-pulling the Bluesky window and the current Action logs; the API/log limits above mean a full historical refresh is not possible from the public data today. A bot change that logs the camera ID per post would make future refreshes complete.

## Basemap

The default base layer is Kartverket's topographic Norwegian map (`topo`) from its no-key WMTS: `https://cache.kartverket.no/v1/wmts/1.0.0/topo/default/webmercator/{z}/{y}/{x}.png` (Web Mercator, z4–18, PNG). It requires no API key. Kartverket's grey `topograatone`, OSM, and CARTO dark are available from the layer control. Kartverket data is © Kartverket, CC BY 4.0.

## Notes

- The map marker layer is `data/map_markers.geojson` (929 Vegvesen cameras), refreshed by Actions; the page makes no Bluesky API calls.
- The map uses Leaflet; camera data is attributed to Statens vegvesen.
- "All cameras" shows all 929 webcams; the colored circles are cameras with at least one post.
- The site is served from the repository root (`index.html` on `main`) via GitHub Pages.