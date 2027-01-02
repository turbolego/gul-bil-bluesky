#!/usr/bin/env python3
"""
Fetch webcam metadata from Statens vegvesen's OGC API Features endpoint.

The DATEX CCTV "CctvSimple" collection exposes one point feature per camera,
including its coordinates, place/road description and still-image URL.  That is
how the physical location of each webcam is obtained; the image endpoint
(/api/images/<id>) returns a JPEG with no GPS metadata.

Usage:
    python3 scripts/fetch_webcam_metadata.py [--limit 1000]

Outputs:
    webcams/<cameraId>.json   one file per webcam
    data/webcams.geojson      FeatureCollection of all cameras
"""
import argparse
import json
import os
import sys
import urllib.request

OGC_URL = ("https://ogckart-sn1.atlas.vegvesen.no/ogc/features/v1/"
           "collections/datex_3_1:CctvSimple/items")
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEB_DIR = os.path.join(HERE, "webcams")
DATA_DIR = os.path.join(HERE, "data")


def fetch_features(limit: int):
    url = f"{OGC_URL}?limit={limit}"
    req = urllib.request.Request(url, headers={"User-Agent": "gul-bil-scoreboard"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)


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

    bot_ids = set()
    bot_file = os.path.join(HERE, "valid_webcam_ids.txt")
    if os.path.exists(bot_file):
        with open(bot_file, encoding="utf-8") as f:
            bot_ids = {line.strip().rstrip("/").split("/")[-1] for line in f if line.strip()}

    out = []
    for f in feats:
        p = f.get("properties", {})
        cam = p.get("cameraId")
        geom = f.get("geometry") or {}
        coords = geom.get("coordinates") or [None, None]
        lon, lat = (coords + [None, None])[:2]  # GeoJSON order: lon, lat

        meta = {
            "cameraId": cam,
            "lat": lat,
            "lon": lon,
            "place": p.get("description"),
            "orientation": p.get("orientationDescription"),
            "road": p.get("roadNumber"),
            "county": p.get("countyNumber"),
            "imageUrl": p.get("stillImageUrl"),
            "stillImageUrlDescription": p.get("stillImageUrlDescription"),
            "lastUpdate": p.get("lastUpdateTime"),
            "status": p.get("status.stillImageAvailability"),
            "inBotCameraList": cam in bot_ids,
            "source": OGC_URL,
            "retrievedAt": doc.get("timeStamp"),
        }
        with open(os.path.join(WEB_DIR, f"{cam}.json"), "w", encoding="utf-8") as fh:
            json.dump(meta, fh, ensure_ascii=False, indent=1)
            fh.write("\n")

        out.append({
            "type": "Feature",
            "id": cam,
            "geometry": {"type": "Point", "coordinates": [lon, lat]},
            "properties": meta,
        })

    with open(os.path.join(DATA_DIR, "webcams.geojson"), "w", encoding="utf-8") as fh:
        json.dump({"type": "FeatureCollection", "features": out}, fh,
                  ensure_ascii=False, separators=(",", ":"))

    print(f"wrote {len(out)} webcam metadata files")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())