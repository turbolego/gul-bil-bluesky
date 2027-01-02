#!/usr/bin/env python3
"""
Match Gul Bil bot posts to Statens vegvesen webcam cameras.

The bot posts an annotated webcam image but not the camera ID.  This module
recovers the camera by image matching:

  1. Fetch the bot's full post history with app.bsky.feed.getAuthorFeed.
  2. Download each post's full-size image.
  3. Download the current still for every Vegvesen camera in
     data/map_markers.geojson (929 cameras).
  4. Coarse prefilter with 64x36 grayscale correlation, then SIFT/OpenCV
     feature matching on the best candidates.  SIFT is used because webcam
     scenes share static geometry while lighting/weather changes.
  5. Posts with a camera ID from archived Actions logs are trusted first
     (data/log_known_105.json); the rest are matched by image.

Modes:
  --test   Evaluate SIFT against the log-known posts (100 with a URI) and
           print top-1/top-3 accuracy.
  --full   Rebuild data/posts.json for the complete history (725 posts),
           rebuild data/yellow_cars.geojson + data/meta.json via
           build_scoreboard_data.py, and write data/backfill_report.json.
  --new    Append any posts newer than data/posts.json, match them, rebuild,
           and write a report.  Used by the scheduled/daily workflow.

The images themselves are not committed; only data/posts.json and the derived
GeoJSON/meta are.  data/map_markers.geojson is never fetched from Bluesky; it
is the committed OGC metadata refreshed by update-map-markers.yml.
"""
import argparse
import json
import os
import sys
import time
import urllib.parse
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import numpy as np
from PIL import Image

try:
    import cv2
except Exception as exc:  # pragma: no cover - surfaced in workflow logs
    cv2 = None
    CV2_ERROR = exc

HERE = Path(__file__).resolve().parent.parent
DATA = HERE / "data"
POSTS = DATA / "posts.json"
MARKERS = DATA / "map_markers.geojson"
KNOWN = DATA / "log_known_105.json"
REPORT = DATA / "backfill_report.json"
ACTOR = "gulbilbot.bsky.social"
PDS = "https://public.api.bsky.app/xrpc"
IMAGES = "https://kamera.atlas.vegvesen.no/api/images/"
UA = "gul-bil-backfill/1.0 (Hermes agent; local image matching)"
TEMP = Path(os.environ.get("RUNNER_TEMP") or "/tmp/gul-bil-backfill")


def log(msg):
    print(msg, flush=True)


def http_json(url, timeout=60, retries=3):
    last = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(
                url, headers={"User-Agent": UA, "Accept": "application/json"}
            )
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.load(r)
        except Exception as exc:  # noqa: BLE001
            last = exc
            time.sleep(1 + attempt)
    raise RuntimeError(f"GET {url} failed: {last}")


def http_bytes(url, timeout=60, retries=3):
    last = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except Exception as exc:  # noqa: BLE001
            last = exc
            time.sleep(1 + attempt)
    raise RuntimeError(f"GET {url} failed: {last}")


def fetch_feed(actor=ACTOR, max_posts=None):
    """Return the bot's posts newest-first with full-size image URLs."""
    posts = []
    cursor = None
    seen = set()
    while True:
        params = {"actor": actor, "limit": "100"}
        if cursor:
            params["cursor"] = cursor
        url = PDS + "/app.bsky.feed.getAuthorFeed?" + urllib.parse.urlencode(params)
        page = http_json(url)
        items = page.get("feed") or []
        for item in items:
            post = item.get("post") or {}
            uri = post.get("uri")
            if not uri or uri in seen:
                continue
            seen.add(uri)
            record = post.get("record") or {}
            embed = (post.get("embed") or {}).get("images") or []
            img = embed[0] if embed else {}
            posts.append({
                "uri": uri,
                "rkey": uri.rsplit("/", 1)[-1],
                "at": record.get("createdAt") or post.get("createdAt"),
                "fullsize": (img.get("fullsize") or img.get("thumb") or ""),
                "thumb": img.get("thumb") or "",
                "text": (record.get("text") or "")[:300],
            })
            if max_posts and len(posts) >= max_posts:
                return posts
        cursor = page.get("cursor")
        if not cursor:
            break
    return posts


def download_image(url, path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and path.stat().st_size > 1000:
        return path
    body = http_bytes(url)
    if len(body) < 1000:
        raise RuntimeError(f"image too small ({len(body)} bytes): {url}")
    path.write_bytes(body)
    return path


def load_markers():
    doc = json.loads(MARKERS.read_text(encoding="utf-8"))
    return {f["properties"]["cameraId"]: f["properties"] for f in doc["features"]}


def download_refs(markers, outdir=TEMP / "refs", force=False):
    outdir.mkdir(parents=True, exist_ok=True)
    paths = {}
    todo = []
    for cam in markers:
        p = outdir / f"{cam}.jpg"
        if p.exists() and p.stat().st_size > 1000 and not force:
            paths[cam] = p
        else:
            todo.append(cam)
    log(f"refs: {len(paths)} cached, {len(todo)} to download")

    def fetch_one(cam):
        try:
            download_image(IMAGES + cam, outdir / f"{cam}.jpg")
            return cam, True, None
        except Exception as exc:  # noqa: BLE001
            return cam, False, str(exc)

    if todo:
        with ThreadPoolExecutor(max_workers=12) as ex:
            futures = {ex.submit(fetch_one, cam): cam for cam in todo}
            for i, fu in enumerate(as_completed(futures), 1):
                cam, ok, err = fu.result()
                if ok:
                    paths[cam] = outdir / f"{cam}.jpg"
                else:
                    log(f"REF DOWNLOAD FAIL {cam}: {err}")
                if i % 100 == 0:
                    log(f"refs downloaded {i}/{len(todo)}")
    missing = sorted(set(markers) - set(paths))
    if missing:
        raise RuntimeError(f"missing webcam images: {missing[:10]} ({len(missing)})")
    return paths


def gray64(path):
    return np.asarray(
        Image.open(path).convert("L").resize((64, 36), Image.BICUBIC), dtype=np.float32
    )


def coarse16(gray):
    return gray.reshape(9, 4, 16, 4).mean(axis=(1, 3))


def l2(v):
    n = np.linalg.norm(v)
    return v / n if n else v


class RefIndex:
    def __init__(self, paths, sift):
        self.paths = paths
        self.gray = {cam: gray64(p) for cam, p in paths.items()}
        self.coarse = np.stack([coarse16(g).ravel() for g in self.gray.values()])
        self.cams = list(self.gray)
        self.sift = sift

    def match(self, post_path, topn=50, ratio=0.75, use_h=True):
        post_gray = gray64(post_path)
        q = l2(coarse16(post_gray).ravel())
        scores = self.coarse @ q
        idx = np.argsort(scores)[::-1][:topn]
        candidates = [self.cams[i] for i in idx]

        img = cv2.imread(str(post_path))
        if img is None:
            raise RuntimeError(f"cannot read post image {post_path}")
        post_cv = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        sift = cv2.SIFT_create(nfeatures=1200, contrastThreshold=0.01, edgeThreshold=12)
        kp, des = sift.detectAndCompute(post_cv, None)
        if des is None:
            return []
        bf = cv2.BFMatcher(cv2.NORM_L2)
        results = []
        for cam in candidates:
            kp2, des2 = self.sift[cam]
            if des2 is None:
                continue
            matches = bf.knnMatch(des, des2, k=2)
            good = [m for m, n in matches if m.distance < ratio * n.distance]
            if not good:
                continue
            inliers = 0
            if use_h and len(good) >= 8:
                src = np.float32([kp[m.queryIdx].pt for m in good]).reshape(-1, 1, 2)
                dst = np.float32([kp2[m.trainIdx].pt for m in good]).reshape(-1, 1, 2)
                H, mask = cv2.findHomography(src, dst, cv2.RANSAC, 8.0)
                if mask is not None:
                    inliers = int(mask.sum())
            score = inliers if use_h else len(good)
            results.append((float(score), cam, len(good), inliers))
        results.sort(reverse=True)
        return results


def build_ref_index(ref_paths):
    if cv2 is None:
        raise RuntimeError(f"OpenCV unavailable: {CV2_ERROR}")
    log("building SIFT descriptors for refs...")
    sift = cv2.SIFT_create(nfeatures=1200, contrastThreshold=0.01, edgeThreshold=12)
    data = {}
    for cam, p in ref_paths.items():
        img = cv2.imread(str(p))
        if img is None:
            raise RuntimeError(f"cannot read ref image {cam}: {p}")
        kp, des = sift.detectAndCompute(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), None)
        if des is None or len(kp) < 8:
            raise RuntimeError(f"too few SIFT features for ref {cam}: {len(kp or [])}")
        data[cam] = (kp, des)
    log("SIFT refs built")
    return RefIndex(ref_paths, data)


def load_known():
    if not KNOWN.exists():
        return {}
    rows = json.loads(KNOWN.read_text(encoding="utf-8"))
    out = {}
    for row in rows:
        if row.get("uri") and row.get("camera"):
            out[row["uri"]] = row["camera"]
    return out


def known_by_time():
    """Log-only rows (null URI) -> [(timestamp, camera)] for time-based lookup."""
    if not KNOWN.exists():
        return []
    rows = json.loads(KNOWN.read_text(encoding="utf-8"))
    out = []
    for row in rows:
        if row.get("uri") or not row.get("camera"):
            continue
        at = row.get("time") or row.get("post_at") or row.get("at")
        if at:
            out.append((at, row["camera"]))
    return out


def _ts(value):
    return np.datetime64(str(value).replace("Z", ""))


def choose_camera(uri, at, known, known_time, ref_index):
    if uri in known:
        return known[uri], 1.0, "log", None, None
    best = None
    for k_at, cam in known_time:
        try:
            delta = abs((_ts(k_at) - _ts(at)) / np.timedelta64(1, "s"))
        except Exception:
            delta = 10**9
        if best is None or delta < best[0]:
            best = (delta, cam)
    if best and best[0] <= 600:
        return best[1], 1.0, "log-time", None, None
    res = ref_index.match(post_path_for(uri), topn=50)
    if not res:
        return None, 0.0, "no-match", None, None
    best = res[0]
    return best[1], float(best[0]), "sift", res[1][1] if len(res) > 1 else None, float(res[1][0])


def post_path_for(uri):
    return TEMP / "postimgs" / f"{uri.rsplit('/', 1)[-1]}.webp"


def build_posts(posts, known, known_time, ref_index, progress=True):
    out = []
    t0 = time.time()
    for i, p in enumerate(posts, 1):
        uri = p["uri"]
        img_path = post_path_for(uri)
        try:
            download_image(p["fullsize"], img_path)
        except Exception as exc:  # noqa: BLE001
            log(f"POST IMAGE FAIL {uri}: {exc}")
            out.append({**p, "camera": None, "source": "bluesky",
                        "method": "image-download-failed", "score": 0.0,
                        "runner_up": None, "runner_score": None})
            continue
        cam, score, method, runner, runner_score = choose_camera(
            uri, p["at"], known, known_time, ref_index
        )
        out.append({
            "uri": uri,
            "rkey": p["rkey"],
            "camera": cam,
            "at": p["at"],
            "source": "github-log" if method.startswith("log") else "bluesky-sift",
            "method": method,
            "score": round(score, 4),
            "runner_up": runner,
            "runner_score": round(runner_score, 4) if runner_score is not None else None,
            "text": p.get("text", ""),
        })
        if progress and (i % 25 == 0 or i == len(posts)):
            log(f"matched {i}/{len(posts)} elapsed {time.time()-t0:.1f}s")
    return out


def write_derived(posts):
    import build_scoreboard_data  # local module, reads data/posts.json

    build_scoreboard_data.main()


def merge_log_rows(new_posts, old_posts):
    """Combine the existing posts with newly matched posts.

    Log-known URIs from old rows are authoritative, but their run/index fields
    are preserved.  Log-only old rows (no URI) are replaced by the feed post
    that carries the same timestamp and a camera, so the final list has URIs.
    """
    out = {p["uri"]: p for p in old_posts if p.get("uri")}
    old_log = [p for p in old_posts if not p.get("uri")]
    covered_log = set()
    for old in old_log:
        at = old.get("at") or old.get("time")
        if not at:
            continue
        for p in new_posts:
            if not p.get("camera"):
                continue
            try:
                delta = abs((_ts(at) - _ts(p["at"])) / np.timedelta64(1, "s"))
            except Exception:
                delta = 10**9
            if delta <= 600:
                covered_log.add(id(old))
                break
    for p in new_posts:
        old = out.get(p["uri"])
        if old is None:
            out[p["uri"]] = p
        else:
            # Keep a log-authoritative row when the new match is SIFT; keep
            # run/index from the old row if present.
            if str(p.get("source", "")).startswith("github") or not old.get("camera"):
                merged = dict(p)
                for key in ("run", "index"):
                    if key in old:
                        merged[key] = old[key]
                out[p["uri"]] = merged
    for old in old_log:
        if id(old) not in covered_log:
            # No URI, but keep it rather than silently dropping history.
            key = f"__log__{old.get('run')}_{old.get('index')}"
            out[key] = old
    return sorted(out.values(), key=lambda x: x.get("at") or "")


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--test", action="store_true")
    ap.add_argument("--full", action="store_true")
    ap.add_argument("--new", action="store_true")
    ap.add_argument("--max-posts", type=int, default=None)
    ap.add_argument("--force-refs", action="store_true")
    args = ap.parse_args(argv)

    if cv2 is None:
        log(f"OpenCV is not installed: {CV2_ERROR}")
        return 2

    TEMP.mkdir(parents=True, exist_ok=True)
    markers = load_markers()
    ref_paths = download_refs(markers, force=args.force_refs)
    ref_index = build_ref_index(ref_paths)
    log(f"refs ready: {len(ref_paths)}")

    if args.test:
        posts = fetch_feed(max_posts=args.max_posts or None)
        log(f"feed posts: {len(posts)}")
        known = load_known()
        known_time = known_by_time()
        log(f"log-known URIs: {len(known)}; log-only times: {len(known_time)}")
        rows = []
        for p in posts:
            if p["uri"] not in known:
                continue
            img = post_path_for(p["uri"])
            download_image(p["fullsize"], img)
            res = ref_index.match(img, topn=50)
            pred = res[0][1] if res else None
            score = res[0][0] if res else 0.0
            top3 = [r[1] for r in res[:3]] if res else []
            rows.append((pred == known[p["uri"]], pred, known[p["uri"]], score, top3, p["uri"]))
        top1 = sum(1 for r in rows if r[0])
        top3 = sum(1 for r in rows if r[2] in r[4])
        log(f"TEST top1={top1}/{len(rows)} top3={top3}/{len(rows)}")
        for ok, pred, true, score, top3c, uri in rows:
            if not ok:
                log(f"MISPREDICT {uri} pred={pred} true={true} score={score:.2f} top3={top3c}")
        REPORT.write_text(json.dumps({
            "mode": "test", "posts": len(rows), "top1": top1, "top3": top3,
            "results": [{"uri": u, "pred": p, "true": t, "score": s, "top3": c}
                        for ok, p, t, s, c, u in rows]
        }, ensure_ascii=False, indent=1), encoding="utf-8")
        return 0

    if args.full or args.new:
        posts = fetch_feed()
        log(f"feed posts: {len(posts)}")
        if args.new and POSTS.exists():
            current = json.loads(POSTS.read_text(encoding="utf-8"))
            cutoff = max((p.get("at") or "") for p in current)
            posts = [p for p in posts if (p.get("at") or "") > cutoff]
            log(f"new posts since {cutoff}: {len(posts)}")
            if not posts:
                log("no new posts; nothing to do")
                return 0
        known = load_known()
        known_time = known_by_time()
        new_posts = build_posts(posts, known, known_time, ref_index)
        old_posts = json.loads(POSTS.read_text(encoding="utf-8")) if POSTS.exists() else []
        final_posts = merge_log_rows(new_posts, old_posts)
        missing = [p["uri"] for p in final_posts if not p.get("camera")]
        if missing:
            log(f"WARNING: {len(missing)} posts without a camera; first={missing[:5]}")
        POSTS.write_text(
            json.dumps(final_posts, ensure_ascii=False, separators=(",", ":")),
            encoding="utf-8",
        )
        write_derived(final_posts)
        counts = Counter(p["camera"] for p in final_posts if p.get("camera"))
        report = {
            "mode": "full" if args.full else "new",
            "generatedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "posts": len(final_posts),
            "uniqueCameras": len(counts),
            "logKnown": sum(1 for p in final_posts if str(p.get("source", "")).startswith("github")),
            "matchedBySift": sum(1 for p in final_posts if p.get("method") == "sift"),
            "withoutCamera": len(missing),
            "lowConfidence": sum(1 for p in final_posts
                                if p.get("score") is not None and p["score"] < 10),
            "topCameras": [{"cameraId": c, "count": n} for c, n in counts.most_common(20)],
            "postsWithoutCamera": missing[:50],
        }
        REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
        log(f"WROTE posts={len(final_posts)} cameras={len(counts)} without_camera={len(missing)}")
        log(f"report: {REPORT}")
        return 0

    ap.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())