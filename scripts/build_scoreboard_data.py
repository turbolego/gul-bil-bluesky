#!/usr/bin/env python3
"""
Build the scoreboard data files from data/posts.json + data/map_markers.geojson.

data/posts.json is the curated list of posts:
    {"uri": "<at uri or null>", "camera": "<webcam id>", "at": "<ISO UTC>",
     "run": "<github run id>", "index": <log index>, "source": "bluesky|github-log"}

data/map_markers.geojson is the static, committed map layer (all 929 Vegvesen
cameras).  It is refreshed by .github/workflows/update-map-markers.yml from the
Vegvesen OGC API and does not require the Bluesky API at runtime.

Outputs:
    data/yellow_cars.geojson  cameras with >=1 post, with counts and dates
    data/meta.json            coverage/counts/sources
"""
import json
import os
import sys
from collections import Counter

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(HERE, "data")


def load(name):
    with open(os.path.join(DATA, name), encoding="utf-8") as f:
        return json.load(f)


def main():
    posts = load("posts.json")
    markers = load("map_markers.geojson")["features"]
    meta_by_id = {f["properties"]["cameraId"]: f["properties"] for f in markers}

    missing = sorted({p["camera"] for p in posts} - set(meta_by_id))
    if missing:
        print(f"Posts reference cameras missing from map_markers.geojson: {missing}",
              file=sys.stderr)
        return 1

    posts = sorted(posts, key=lambda p: p["at"])
    counts = Counter(p["camera"] for p in posts)
    first, last = {}, {}
    for p in posts:
        first[p["camera"]] = min(first.get(p["camera"], p["at"]), p["at"])
        last[p["camera"]] = max(last.get(p["camera"], p["at"]), p["at"])

    features = []
    for cam, n in counts.most_common():
        m = meta_by_id[cam]
        features.append({
            "type": "Feature",
            "id": cam,
            "geometry": {"type": "Point", "coordinates": [m.get("lon"), m.get("lat")]},
            "properties": {
                "cameraId": cam,
                "count": n,
                "firstPost": first.get(cam),
                "lastPost": last.get(cam),
                "place": m.get("place"),
                "orientation": m.get("orientation"),
                "road": m.get("road"),
                "county": m.get("county"),
                "lat": m.get("lat"),
                "lon": m.get("lon"),
                "imageUrl": m.get("imageUrl"),
                "inBotCameraList": m.get("inBotCameraList"),
            },
        })

    with open(os.path.join(DATA, "yellow_cars.geojson"), "w", encoding="utf-8") as fh:
        json.dump({"type": "FeatureCollection", "features": features}, fh,
                  ensure_ascii=False, separators=(",", ":"))

    with_posts_uri = sum(1 for p in posts if p.get("uri"))
    doc = {
        "title": "Gul Bil scoreboard",
        "generatedAt": posts[-1]["at"] if posts else None,
        "posts": len(posts),
        "uniqueCameras": len(counts),
        "mapMarkers": len(markers),
        "dateRange": {"start": posts[0]["at"] if posts else None,
                      "end": posts[-1]["at"] if posts else None},
        "postsWithBlueskyUri": with_posts_uri,
        "postsFromWorkflowLogOnly": len(posts) - with_posts_uri,
        "topCameras": [{"cameraId": c, "count": n} for c, n in counts.most_common(20)],
        "sources": {
            "posts": "Bluesky search API (newest 100 posts from @gulbilbot.bsky.social) + GitHub Actions run logs",
            "mapMarkers": "Statens vegvesen OGC API Features datex_3_1:CctvSimple; committed in data/map_markers.geojson and refreshed by .github/workflows/update-map-markers.yml",
            "cameraIndex": "valid_webcam_ids.txt line N == run log index N",
        },
        "coverageNote": ("The public Bluesky search endpoint returns only the newest 100 posts "
                         "(pagination is not available in this environment), and GitHub Action "
                         "logs/artifacts expire. This dataset covers the posts visible from "
                         "2026-10-04 to 2026-12-30; the account reports 725 posts total. "
                         "The 929 map markers are separate Vegvesen metadata and do not depend on Bluesky."),
    }
    with open(os.path.join(DATA, "meta.json"), "w", encoding="utf-8") as fh:
        json.dump(doc, fh, ensure_ascii=False, indent=1)

    print(f"posts={len(posts)} cameras={len(counts)} markers={len(markers)} with_uri={with_posts_uri}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())