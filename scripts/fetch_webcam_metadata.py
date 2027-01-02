#!/usr/bin/env python3
"""
Refresh the map marker metadata from Statens vegvesen's OGC API Features.

The DATEX CCTV "CctvSimple" collection exposes one point feature per camera,
including its coordinates, place/road description and still-image URL.  That is
how the physical location of each webcam is obtained; the image endpoint
(/api/images/<id>) returns a JPEG with no GPS metadata.

Outputs:
    data/map_markers.geojson   FeatureCollection of all cameras (map layer)
    webcams/<cameraId>.json   one file per webcam (rewritten when its core
                              metadata changes; removed if the camera disappears)

The GitHub Actions workflow .github/workflows/update-map-markers.yml runs this
on a schedule/manual dispatch.  It does not use the Bluesky API: the map markers
are Vegvesen metadata, committed to the repository so the site can show every
marker without a runtime API call.

Core metadata (cameraId, lat, lon, place, orientation, road, county, imageUrl,
inBotCameraList) determines whether per-camera files are rewritten.  The
geojson is refreshed with the latest response metadata/retrieval time on each
successful run.

Usage:
    python3 scripts/fetch_webcam_metadata.py [--limit 1000]
"""
import argparse
import json
import os
import sys
import urllib.request
from datetime import datetime, timezone

OGC_URL = ("https://ogckart-sn1.atlas.vegvesen.no/ogc/features/v1/"
           "collections/datex_3_1:CctvSimple/items")
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEB_DIR = os.path.join(HERE, "webcams")
DATA_DIR = os.path.join(HERE, "data")
MARKERS_FILE = os.path.join(DATA_DIR, "map_markers.geojson")

CORE_KEYS = (
    "cameraId",
    "lat",
    "lon",
    "place",
    "orientation",
    "road",
    "county",
    "imageUrl",
    "inBotCameraList",
)


def fetch_features(limit: int):
    url = f"{OGC_URL}?limit={limit}"
    req = urllib.request.Request(url, headers={"User-Agent": "gul-bil-scoreboard"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)


def load_existing_markers():
    if not os.path.exists(MARKERS_FILE):
        return {}
    try:
        with open(MARKERS_FILE, encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError):
        return {}
    out = {}
    for feat in doc.get("features", []):
        props = feat.get("properties") or {}
        cam = props.get("cameraId") or feat.get("id")
        if cam:
            out[cam] = props
    return out


def core_properties(p, cam, bot_ids, lat, lon):
    return {
        "cameraId": cam,
        "lat": lat,
        "lon": lon,
        "place": p.get("description"),
        "orientation": p.get("orientationDescription"),
        "road": p.get("roadNumber"),
        "county": p.get("countyNumber"),
        "imageUrl": p.get("stillImageUrl"),
        "inBotCameraList": cam in bot_ids,
    }


def full_properties(core, p, retrieved_at):
    meta = dict(core)
    meta.update({
        "stillImageUrlDescription": p.get("stillImageUrlDescription"),
        "lastUpdate": p.get("lastUpdateTime"),
        "status": p.get("status.stillImageAvailability"),
        "source": OGC_URL,
        "retrievedAt": retrieved_at,
    })
    return meta


def write_json(path, obj):
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=1)
        fh.write("\n")
    os.replace(tmp, path)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=1000)
    args = ap.parse_args()

    os.makedirs(WEB_DIR, exist_ok=True)
    os.makedirs(DATA_DIR, exist_ok=True)

    doc = fetch_features(args.limit)
    feats = doc.get("features", [])
    if not feats:
        print("No features returned", file=sys.stderr)
        return 1

    existing = load_existing_markers()
    if existing and len(feats) < 0.9 * len(existing):
        print(f"Refusing to write a partial dataset: got {len(feats)} features, "
              f"existing markers {len(existing)}", file=sys.stderr)
        return 1

    bot_ids = set()
    bot_file = os.path.join(HERE, "valid_webcam_ids.txt")
    if os.path.exists(bot_file):
        with open(bot_file, encoding="utf-8") as f:
            bot_ids = {line.strip().rstrip("/").split("/")[-1] for line in f if line.strip()}

    retrieved_at = doc.get("timeStamp") or datetime.now(timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ")

    new_core = {}
    new_full = {}
    skipped = 0
    for f in feats:
        p = f.get("properties") or {}
        cam = p.get("cameraId")
        geom = f.get("geometry") or {}
        coords = geom.get("coordinates") or [None, None]
        lon, lat = (coords + [None, None])[:2]  # GeoJSON order: lon, lat
        if not cam or lat is None or lon is None:
            skipped += 1
            print(f"Skipping feature without cameraId/coordinates: {cam!r}", file=sys.stderr)
            continue
        core = core_properties(p, cam, bot_ids, lat, lon)
        new_core[cam] = core
        new_full[cam] = full_properties(core, p, retrieved_at)

    if not new_core:
        print("No usable camera features returned", file=sys.stderr)
        return 1

    existing_core = {
        cam: {k: props.get(k) for k in CORE_KEYS}
        for cam, props in existing.items()
    }
    changed = [
        cam for cam in new_core
        if cam not in existing_core or new_core[cam] != existing_core[cam]
    ]
    removed = sorted(set(existing_core) - set(new_core))

    # Always refresh the geojson with the current response metadata.
    features = []
    for cam, core in new_core.items():
        features.append({
            "type": "Feature",
            "id": cam,
            "geometry": {"type": "Point", "coordinates": [core["lon"], core["lat"]]},
            "properties": new_full[cam],
        })
    features.sort(key=lambda f: f["id"])
    write_json(MARKERS_FILE, {"type": "FeatureCollection", "features": features})

    # Rewrite per-camera files only where core metadata changed/new/removed.
    for cam in changed:
        write_json(os.path.join(WEB_DIR, f"{cam}.json"), new_full[cam])
    for cam in removed:
        path = os.path.join(WEB_DIR, f"{cam}.json")
        if os.path.exists(path):
            os.remove(path)

    print(f"map markers: {len(features)} total, {len(changed)} core changes, "
          f"{len(removed)} removed, {skipped} skipped; wrote {MARKERS_FILE}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())