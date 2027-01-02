#!/usr/bin/env python3
"""
Full/new Gul Bil backfill using cached CLIP webcam-ref embeddings.

The bot posts an annotated webcam image but not the camera ID.  The 929
reference embeddings are cached in data/ref_clip_embeddings.json by
scripts/clip_refs_cache.py (workflow clip-refs-cache.yml).  This script:

  * fetches the bot's full post history with getAuthorFeed,
  * downloads the post images,
  * embeds them with CLIP,
  * uses the authoritative camera from data/log_known_105.json for the 105
    log-known posts (and log-time matches for the 5 log-only rows),
  * assigns every other post to its top CLIP camera,
  * merges with data/posts.json, rebuilds the scoreboard data, and writes
    data/backfill_report.json.

Modes:
  --chunk START END   process the feed posts sorted by time in [START, END)
                      and merge with the existing data/posts.json
  --full              process all 725 feed posts (one long job)
  --new               process only posts newer than the current data/posts.json

The workflow backfill-725.yml runs the chunked version; backfill-new.yml
runs --new on a schedule.
"""
import argparse
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import numpy as np
import torch

import backfill_match as bm
import clip_test as ct

HERE = Path(__file__).resolve().parent.parent
DATA = HERE / "data"
POSTS = DATA / "posts.json"
REPORT = DATA / "backfill_report.json"


def log(msg):
    print(msg, flush=True)


def download_posts(posts):
    def one(p):
        bm.download_image(p["fullsize"], bm.post_path_for(p["uri"]))
        return p["uri"]

    t0 = time.time()
    with ThreadPoolExecutor(max_workers=12) as ex:
        futures = {ex.submit(one, p): p for p in posts}
        for i, fu in enumerate(as_completed(futures), 1):
            fu.result()
            if i % 50 == 0:
                log(f"downloaded posts {i}/{len(posts)} elapsed {time.time()-t0:.1f}s")


def assign(posts, ref_vectors, ref_cams, known, known_time, model, processor):
    if not posts:
        return []
    paths = [bm.post_path_for(p["uri"]) for p in posts]
    download_posts(posts)
    log(f"embedding {len(posts)} post images...")
    vectors = ct.embed_paths(paths, model, processor)
    out = []
    for p, vec in zip(posts, vectors):
        uri = p["uri"]
        runner = runner_score = None
        if uri in known:
            cam, score, method = known[uri], 1.0, "log"
        else:
            best = None
            for k_at, k_cam in known_time:
                try:
                    delta = abs((bm._ts(k_at) - bm._ts(p["at"])) / np.timedelta64(1, "s"))
                except Exception:  # noqa: BLE001
                    delta = 10**9
                if best is None or delta < best[0]:
                    best = (delta, k_cam)
            if best and best[0] <= 600:
                cam, score, method = best[1], 1.0, "log-time"
            else:
                sims = vec @ ref_vectors.T
                k = min(5, len(ref_cams))
                vals, idx = torch.topk(sims, k=k)
                cam = ref_cams[idx[0].item()]
                score = float(vals[0])
                if k > 1:
                    runner = ref_cams[idx[1].item()]
                    runner_score = float(vals[1])
                method = "clip"
        out.append({
            "uri": uri,
            "rkey": p["rkey"],
            "camera": cam,
            "at": p["at"],
            "source": "github-log" if method.startswith("log") else "bluesky-clip",
            "method": method,
            "score": round(score, 6),
            "runner_up": runner,
            "runner_score": round(runner_score, 6) if runner_score is not None else None,
            "text": p.get("text", ""),
        })
    return out


def load_model():
    log("loading CLIP...")
    model = ct.CLIPModel.from_pretrained(ct.MODEL).to(ct.DEVICE).eval()
    processor = ct.CLIPProcessor.from_pretrained(ct.MODEL)
    return model, processor


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--chunk", nargs=2, type=int, metavar=("START", "END"))
    ap.add_argument("--full", action="store_true")
    ap.add_argument("--new", action="store_true")
    args = ap.parse_args(argv)

    feed = bm.fetch_feed()
    log(f"feed posts: {len(feed)}")
    markers = bm.load_markers()
    ref_vectors = ct.cached_ref_vectors(list(markers))
    if ref_vectors is None:
        log("CLIP ref cache is incomplete; run clip-refs-cache.yml chunks first")
        return 2
    ref_cams = list(markers.keys())
    known = bm.load_known()
    known_time = bm.known_by_time()
    model, processor = load_model()

    existing = json.loads(POSTS.read_text(encoding="utf-8")) if POSTS.exists() else []
    if args.full:
        selected = sorted(feed, key=lambda p: p.get("at") or "")
        mode = "full"
    elif args.chunk:
        start, end = args.chunk
        ordered = sorted(feed, key=lambda p: p.get("at") or "")
        selected = ordered[start:end]
        mode = f"chunk-{start}-{end}"
    elif args.new:
        cutoff = max((p.get("at") or "") for p in existing) if existing else ""
        selected = [p for p in feed if (p.get("at") or "") > cutoff]
        mode = "new"
        if not selected:
            log(f"no new posts since {cutoff}; nothing to do")
            return 0
    else:
        ap.print_help()
        return 2

    log(f"{mode}: processing {len(selected)} posts")
    new_posts = assign(selected, ref_vectors, ref_cams, known, known_time, model, processor)
    final = bm.merge_log_rows(new_posts, existing)
    counts = {}
    for p in final:
        if p.get("camera"):
            counts[p["camera"]] = counts.get(p["camera"], 0) + 1
    missing = [p["uri"] for p in final if not p.get("camera")]
    low = [p["uri"] for p in final
           if p.get("method") == "clip" and p.get("runner_up")
           and (p.get("score", 1) - p.get("runner_score", 1)) < 0.005]
    POSTS.write_text(json.dumps(final, ensure_ascii=False, separators=(",", ":")),
                    encoding="utf-8")
    bm.write_derived(final)
    report = {
        "mode": mode,
        "generatedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "posts": len(final),
        "uniqueCameras": len(counts),
        "logKnown": sum(1 for p in final if str(p.get("source", "")).startswith("github")),
        "matchedByClip": sum(1 for p in final if p.get("method") == "clip"),
        "withoutCamera": len(missing),
        "lowConfidenceMargin": len(low),
        "lowConfidenceUris": low[:50],
        "topCameras": [{"cameraId": c, "count": n} for c, n in
                       sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:20]],
        "postsWithoutCamera": missing[:50],
    }
    REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    log(f"WROTE posts={len(final)} cameras={len(counts)} "
        f"without_camera={len(missing)} low_confidence={len(low)}")
    log(f"report: {REPORT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())