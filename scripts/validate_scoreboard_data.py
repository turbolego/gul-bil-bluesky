#!/usr/bin/env python3
"""
Validate a map-scoreboard data contract.

Checks:
- posts.json: list of event records with camera/at/source; timestamps parse.
- yellow_cars.geojson: one Point feature per camera; counts match; first/last match.
- map_markers.geojson: unique IDs; optional region bounds; per-camera JSON files
  exist and match; meta.mapMarkers matches the marker count.
- meta.json: posts/uniqueCameras/dateRange/topCameras/mapMarkers match.

Usage:
    python3 scripts/validate_scoreboard_data.py \
        --data-dir path/to/data --webcams-dir path/to/webcams \
        [--min-lat 54 --max-lat 72 --min-lon 3 --max-lon 32]

Exit code 0 if OK, 1 if any error.
"""
import argparse
import json
import os
import sys
from collections import Counter
from datetime import datetime, timezone


def load(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def parse_time(value):
    if not isinstance(value, str):
        raise ValueError(f"not a string: {value!r}")
    text = value[:-1] + "+00:00" if value.endswith("Z") else value
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def iso_z(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", default="data")
    ap.add_argument("--webcams-dir", default="webcams",
                    help="directory of per-camera JSON files")
    ap.add_argument("--min-lat", type=float)
    ap.add_argument("--max-lat", type=float)
    ap.add_argument("--min-lon", type=float)
    ap.add_argument("--max-lon", type=float)
    args = ap.parse_args()

    errors = []
    warnings = []

    def in_bounds(lat, lon):
        if args.min_lat is not None and lat < args.min_lat:
            return False
        if args.max_lat is not None and lat > args.max_lat:
            return False
        if args.min_lon is not None and lon < args.min_lon:
            return False
        if args.max_lon is not None and lon > args.max_lon:
            return False
        return True

    paths = {
        "posts": os.path.join(args.data_dir, "posts.json"),
        "yellow_cars": os.path.join(args.data_dir, "yellow_cars.geojson"),
        "map_markers": os.path.join(args.data_dir, "map_markers.geojson"),
        "meta": os.path.join(args.data_dir, "meta.json"),
    }
    for label, path in paths.items():
        if not os.path.exists(path):
            errors.append(f"missing {label}: {path}")
    if errors:
        print("FAIL")
        for err in errors:
            print(" -", err)
        return 1

    posts = load(paths["posts"])
    if not isinstance(posts, list):
        errors.append("posts.json is not a list")
        posts = []

    counts = Counter()
    times = {}
    for i, post in enumerate(posts):
        if not isinstance(post, dict):
            errors.append(f"posts[{i}] is not an object")
            continue
        cam = post.get("camera")
        if not isinstance(cam, str) or not cam:
            errors.append(f"posts[{i}] has no camera")
            continue
        try:
            dt = parse_time(post.get("at"))
        except Exception as exc:
            errors.append(f"posts[{i}] ({cam}) has an invalid at: {exc}")
            continue
        if not post.get("source"):
            errors.append(f"posts[{i}] ({cam}) has no source")
        counts[cam] += 1
        times.setdefault(cam, []).append(dt)

    yc = load(paths["yellow_cars"])
    if yc.get("type") != "FeatureCollection":
        errors.append("yellow_cars.geojson is not a FeatureCollection")
    features = yc.get("features", []) if isinstance(yc, dict) else []
    seen = {}
    yellow_coords = {}
    for i, feat in enumerate(features):
        if feat.get("type") != "Feature":
            errors.append(f"yellow_cars feature {i} is not a Feature")
            continue
        props = feat.get("properties") or {}
        cam = props.get("cameraId") or feat.get("id")
        if not cam:
            errors.append(f"yellow_cars feature {i} has no cameraId")
            continue
        if cam in seen:
            errors.append(f"duplicate yellow_cars feature for {cam}")
        seen[cam] = i
        geom = feat.get("geometry") or {}
        if geom.get("type") != "Point":
            errors.append(f"{cam}: geometry is not Point")
            continue
        coords = geom.get("coordinates") or []
        if len(coords) != 2:
            errors.append(f"{cam}: geometry does not have [lon, lat]")
            continue
        lon, lat = coords
        yellow_coords[cam] = (lat, lon)
        if not in_bounds(lat, lon):
            errors.append(f"{cam}: ({lat:.6f}, {lon:.6f}) outside bounds")
        if props.get("count") != counts.get(cam, 0):
            errors.append(f"{cam}: count {props.get('count')} != event count {counts.get(cam, 0)}")
        cam_times = times.get(cam, [])
        if cam_times:
            if props.get("firstPost") and parse_time(props["firstPost"]) != min(cam_times):
                errors.append(f"{cam}: firstPost does not match events")
            if props.get("lastPost") and parse_time(props["lastPost"]) != max(cam_times):
                errors.append(f"{cam}: lastPost does not match events")
        if "lat" in props and abs(float(props["lat"]) - lat) > 1e-9:
            errors.append(f"{cam}: properties.lat != geometry latitude")
        if "lon" in props and abs(float(props["lon"]) - lon) > 1e-9:
            errors.append(f"{cam}: properties.lon != geometry longitude")

    missing = set(counts) - set(seen)
    extra = set(seen) - set(counts)
    if missing:
        errors.append(f"events without a yellow_cars feature: {sorted(missing)[:10]}")
    if extra:
        errors.append(f"yellow_cars features without events: {sorted(extra)[:10]}")

    markers_doc = load(paths["map_markers"])
    if markers_doc.get("type") != "FeatureCollection":
        errors.append("map_markers.geojson is not a FeatureCollection")
    marker_features = markers_doc.get("features", []) if isinstance(markers_doc, dict) else []
    marker_ids = set()
    for i, feat in enumerate(marker_features):
        if feat.get("type") != "Feature":
            errors.append(f"map_markers feature {i} is not a Feature")
            continue
        props = feat.get("properties") or {}
        cam = props.get("cameraId") or feat.get("id")
        if not cam:
            errors.append(f"map_markers feature {i} has no cameraId")
            continue
        if cam in marker_ids:
            errors.append(f"duplicate map_markers feature for {cam}")
        marker_ids.add(cam)
        geom = feat.get("geometry") or {}
        if geom.get("type") != "Point":
            errors.append(f"{cam}: map_markers geometry is not Point")
            continue
        coords = geom.get("coordinates") or []
        if len(coords) != 2:
            errors.append(f"{cam}: map_markers geometry does not have [lon, lat]")
            continue
        lon, lat = coords
        if not in_bounds(lat, lon):
            errors.append(f"{cam}: ({lat:.6f}, {lon:.6f}) outside bounds")

    if os.path.isdir(args.webcams_dir):
        files = {name[:-5] for name in os.listdir(args.webcams_dir) if name.endswith(".json")}
        if marker_ids != files:
            missing_files = sorted(marker_ids - files)[:10]
            extra_files = sorted(files - marker_ids)[:10]
            errors.append(
                "map_markers.geojson IDs != per-camera JSON files "
                f"(missing files: {missing_files}; extra files: {extra_files})"
            )
    else:
        warnings.append(f"per-camera directory not found: {args.webcams_dir}")

    for cam in seen:
        path = os.path.join(args.webcams_dir, f"{cam}.json")
        if not os.path.exists(path):
            errors.append(f"missing per-camera file for event camera: {path}")
            continue
        meta = load(path)
        if meta.get("cameraId") != cam:
            errors.append(f"{path}: cameraId != {cam}")
        lat, lon = yellow_coords.get(cam, (None, None))
        if lat is not None and "lat" in meta and abs(float(meta["lat"]) - lat) > 1e-6:
            errors.append(f"{path}: lat does not match yellow_cars geometry")
        if lon is not None and "lon" in meta and abs(float(meta["lon"]) - lon) > 1e-6:
            errors.append(f"{path}: lon does not match yellow_cars geometry")

    meta = load(paths["meta"])
    if not isinstance(meta, dict):
        errors.append("meta.json is not an object")
    else:
        if meta.get("posts") != len(posts):
            errors.append(f"meta.posts {meta.get('posts')} != {len(posts)}")
        if meta.get("uniqueCameras") != len(counts):
            errors.append(f"meta.uniqueCameras {meta.get('uniqueCameras')} != {len(counts)}")
        if meta.get("mapMarkers") != len(marker_features):
            errors.append(f"meta.mapMarkers {meta.get('mapMarkers')} != {len(marker_features)}")
        all_times = [dt for cam_times in times.values() for dt in cam_times]
        meta_range = meta.get("dateRange") or {}
        try:
            meta_start = parse_time(meta_range.get("start")) if meta_range.get("start") else None
            meta_end = parse_time(meta_range.get("end")) if meta_range.get("end") else None
        except Exception as exc:
            errors.append(f"meta.dateRange is not parseable: {exc}")
            meta_start = meta_end = None
        if all_times:
            if meta_start != min(all_times):
                errors.append(f"meta.dateRange.start {meta_range.get('start')} != {iso_z(min(all_times))}")
            if meta_end != max(all_times):
                errors.append(f"meta.dateRange.end {meta_range.get('end')} != {iso_z(max(all_times))}")
        elif meta_range != {"start": None, "end": None}:
            errors.append("meta.dateRange should be empty when there are no posts")
        expected_top = [{"cameraId": cam, "count": n} for cam, n in counts.most_common(20)]
        if meta.get("topCameras") != expected_top:
            errors.append("meta.topCameras does not match the top 20 counts")

    if errors:
        print("FAIL")
        for err in errors:
            print(" -", err)
        for warn in warnings:
            print(" !", warn)
        return 1

    print(f"OK: {len(posts)} posts, {len(counts)} cameras with events, "
          f"{len(marker_ids)} map markers")
    for warn in warnings:
        print(" !", warn)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())